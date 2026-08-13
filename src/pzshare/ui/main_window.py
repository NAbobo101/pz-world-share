"""A janela: lista de mundos, detalhe do mundo, sessão em andamento.

Três telas empilhadas. Toda operação de rede ou disco vai para um ``JobRunner``;
o que fica aqui é montar widget, ler o que o serviço devolveu e traduzir isso
para uma frase em português.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import ClassVar

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, layout
from ..app import App, WorldEntry
from ..domain.errors import AuthError, GameNotFound, LockHeldError, MissingMods
from ..domain.sync_decision import SyncAction
from . import components, icons, theme
from .dialogs import (
    AddByLinkDialog,
    ConflictDialog,
    MissingModsDialog,
    SignInDialog,
    confirm_force_unlock,
)
from .settings_dialog import SettingsDialog
from .workers import JobRunner


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def _br_datetime(iso: str) -> str:
    """``2026-08-07T20:12:00Z`` -> ``07/08 20:12``. O ano fica de fora: o histórico
    é lido para saber quem jogou por último, não para arqueologia."""
    try:
        momento = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso[:16].replace("T", " ")
    return f"{momento:%d/%m %H:%M}"


def _onde_esta(entrada: WorldEntry) -> str:
    """"Onde está" o mundo, sem prometer o que não foi verificado.

    Dizia "Só na nuvem" para tudo que não tinha save no disco — mas a lista é
    montada sem tocar na rede, então isso era palpite. Um mundo cuja config
    existe e cujo save não aparecia como "na nuvem" e, ao ser aberto, como
    "Vazio": a tela contradizia a lista.

    Os três estados abaixo dizem só o que dá para saber lendo o disco.
    """
    if entrada.local and entrada.local.save_present:
        return "Neste computador"
    if entrada.is_linked:
        return "Vinculado, sem cópia aqui"
    return "Só a config, sem o mundo"


def _onde_esta_tom(entrada: WorldEntry) -> str:
    """A cor do selo de "onde está". Verde só para o que está mesmo aqui."""
    if entrada.local and entrada.local.save_present:
        return "ok"
    return "info" if entrada.is_linked else "neutral"


def _tidy_table(table: QTableWidget, *, stretch_last: bool = False) -> None:
    """Ajustes que toda tabela do app quer: sem numeração à esquerda, sem edição,
    e colunas largas o bastante para o texto não quebrar em duas linhas."""
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    # Linha zebrada fica ligada, mas a cor vem do token (`alternate-background-color`
    # na folha): a que o estilo escolhe sozinho some no escuro.
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setStretchLastSection(stretch_last)


# --------------------------------------------------------------------------- #
# Tela 1 — mundos
# --------------------------------------------------------------------------- #


class WorldListPage(QWidget):
    """Os mundos deste computador, um cartão cada.

    Era uma tabela de três colunas. Para o punhado de mundos que uma pessoa tem,
    a tabela gastava a altura com cabeçalho e grade, dava ao nome — a única coisa
    pela qual se procura — o mesmo peso do resto, e ainda exigia selecionar a
    linha antes de apertar *Abrir*. O cartão abre no clique.
    """

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        self.header = components.PageHeader("Seus mundos", parent=self)
        adicionar = QPushButton("Adicionar por link…", self)
        icons.decorate(adicionar, "link")
        adicionar.clicked.connect(self.window.add_by_link)
        self.header.trailing.addWidget(adicionar)

        # Também está no menu Ferramentas, mas ninguém procura menu quando o
        # jogo não é detectado — e é exatamente essa a hora de achar isto aqui.
        self.settings_button = QPushButton("Configurações", self)
        icons.decorate(self.settings_button, "gear")
        self.settings_button.clicked.connect(self.window.open_settings)
        self.header.trailing.addWidget(self.settings_button)

        self.refresh_button = QPushButton("", self)
        self.refresh_button.setToolTip("Atualizar a lista")
        icons.decorate(self.refresh_button, "refresh", only=True)
        self.refresh_button.clicked.connect(self.refresh)
        self.header.trailing.addWidget(self.refresh_button)
        layout.addWidget(self.header)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        interior = QWidget()
        self._cards_layout = QVBoxLayout(interior)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(10)
        self._cards_layout.addStretch()
        self.scroll.setWidget(interior)
        layout.addWidget(self.scroll, 1)

        self.empty_state = components.EmptyState(
            "globe",
            "Nenhum mundo por aqui",
            "",
            cta_text="Adicionar por link do GitHub…",
            parent=self,
        )
        self.empty_state.triggered.connect(self.window.add_by_link)
        # `hint` é o corpo do estado vazio: é lá que a explicação de "não achei
        # nada" mora agora, e é de lá que ela é lida.
        self.hint = self.empty_state.body
        layout.addWidget(self.empty_state, 1)

        self.note = components.muted("", parent=self)
        layout.addWidget(self.note)

        self.cards: list[components.WorldCard] = []
        self._entries: list[WorldEntry] = []

    def refresh(self) -> None:
        self._entries = self.window.app.list_worlds()

        for cartao in self.cards:
            self._cards_layout.removeWidget(cartao)
            # O cartão continua filho desta página até o `deleteLater` rodar.
            # Órfã-lo antes devolveria a posse ao Python, e aí o coletor e a fila
            # de eventos destroem o mesmo objeto cada um por sua conta.
            cartao.hide()
            cartao.deleteLater()
        self.cards = []

        for entrada in self._entries:
            cartao = components.WorldCard(entrada, self)
            cartao.set_where(_onde_esta(entrada), _onde_esta_tom(entrada))
            cartao.set_repo(entrada.repo or "— não vinculado —")
            cartao.activated.connect(self.window.open_world)
            self._cards_layout.insertWidget(len(self.cards), cartao)
            self.cards.append(cartao)

        vazio = not self._entries
        self.empty_state.setVisible(vazio)
        self.scroll.setVisible(not vazio)

        if vazio:
            self.hint.setText(
                f"Nenhum mundo encontrado em {self.window.app.folder.base}.\n"
                "Crie um mundo pelo botão Host do Project Zomboid, ou adicione o "
                "repositório de um amigo pelo link."
            )
            self.note.setText("")
        else:
            self.note.setText(
                "A situação de cada mundo (em dia, desatualizado, conflito) é consultada "
                "ao abri-lo — assim a lista carrega sem esperar a rede."
            )

    def row_texts(self, index: int) -> tuple[str, str, str]:
        """Os três textos de um cartão: nome, onde está e repositório.

        Existe para os testes não precisarem conhecer a árvore de widgets — o
        que mudaria de novo no próximo ajuste de layout.
        """
        cartao = self.cards[index]
        return cartao.name_label.text(), cartao.chip.text(), cartao.repo_label.text()

    def selected(self) -> WorldEntry | None:
        """O mundo do cartão em foco, se algum estiver."""
        for cartao in self.cards:
            if cartao.hasFocus():
                return cartao.entry
        return self._entries[0] if len(self._entries) == 1 else None

    def _open_selected(self) -> None:
        entrada = self.selected()
        if entrada is not None:
            self.window.open_world(entrada)


# --------------------------------------------------------------------------- #
# Tela 2 — detalhe
# --------------------------------------------------------------------------- #


class WorldDetailPage(QWidget):
    """O que está acontecendo com um mundo, e o que fazer a respeito.

    Isto era um parágrafo de quatro linhas num rótulo só: o motivo do plano, o
    repositório, o que há na nuvem e o aviso de lock, todos com o mesmo peso.
    Agora cada um tem a forma do que é — frase, link, grade de números e alerta —
    e os dois botões deixaram de disputar atenção: o que faz sentido no estado
    atual é o único preenchido.
    """

    SYNC_LABELS: ClassVar[dict[SyncAction, str]] = {
        SyncAction.PULL: "Baixar a versão do grupo",
        SyncAction.PUSH: "Enviar o meu progresso",
        SyncAction.INIT: "Publicar no GitHub",
        SyncAction.CONFLICT: "Resolver conflito…",
    }

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        self.entry: WorldEntry | None = None
        self.status = None
        self.interrupted = None

        fora = QVBoxLayout(self)
        fora.setContentsMargins(0, 0, 0, 0)
        fora.setSpacing(0)

        # A página rola: com a grade de fatos, dois alertas, a seção de mods e o
        # histórico, 700 px de janela acabam antes do conteúdo.
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        miolo = QWidget()
        layout = QVBoxLayout(miolo)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)
        self.scroll.setWidget(miolo)
        fora.addWidget(self.scroll)

        self.header = components.PageHeader("", back=True, parent=miolo)
        self.header.back_clicked.connect(window.show_list)
        self.title = self.header.title
        self.badge = self.header.chip
        layout.addWidget(self.header)

        self.reason = QLabel("", miolo)
        self.reason.setWordWrap(True)
        self.reason.setFont(theme.font_for("h2"))
        layout.addWidget(self.reason)

        # -- alertas: sessão pendente e mundo ocupado ---------------------- #
        self.resume_box = components.AlertBanner(
            tone="warn", action_text="Publicar e liberar o mundo", parent=miolo
        )
        self.resume_label = self.resume_box.label
        self.resume_button = self.resume_box.button
        self.resume_button.clicked.connect(self.window.resume_current)
        self.resume_box.setVisible(False)
        layout.addWidget(self.resume_box)

        self.lock_banner = components.AlertBanner(tone="warn", parent=miolo)
        self.lock_banner.setVisible(False)
        layout.addWidget(self.lock_banner)

        # -- o que há na nuvem --------------------------------------------- #
        self.facts_card = components.Card(miolo)
        self.facts_card.body.addWidget(components.SectionHeader("No GitHub"))
        self.facts = components.FactGrid(self.facts_card)
        self.facts_card.body.addWidget(self.facts)
        self.facts_empty = components.muted("", small=False, parent=self.facts_card)
        self.facts_card.body.addWidget(self.facts_empty)
        layout.addWidget(self.facts_card)

        # -- ações ---------------------------------------------------------- #
        acoes = QHBoxLayout()
        acoes.setSpacing(10)
        self.sync_button = QPushButton("Sincronizar", miolo)
        self.sync_button.clicked.connect(self.window.sync_current)
        acoes.addWidget(self.sync_button)

        self.host_button = QPushButton("Hospedar sessão", miolo)
        self.host_button.clicked.connect(self.window.host_current)
        acoes.addWidget(self.host_button)
        acoes.addStretch()
        layout.addLayout(acoes)

        # Os ícones destes dois dependem do peso (o do botão primário vai na cor
        # de cima do acento), então quem os recalcula é o `_show_actions`. Numa
        # troca de tema é ele que roda de novo — `icons.decorate` não serve aqui,
        # porque fixaria um papel só.
        theme.instance().changed.connect(self._repaint_actions)

        # -- mods: fechado, porque no caso normal não há o que fazer -------- #
        self.mods_section = components.CollapsibleSection(
            "Mods da Workshop exigidos", expanded=False, parent=miolo
        )
        self.mods = QListWidget(self.mods_section)
        self.mods.setMaximumHeight(140)
        self.mods_section.body.addWidget(self.mods)
        layout.addWidget(self.mods_section)

        # -- histórico ------------------------------------------------------ #
        historico = components.Card(miolo)
        historico.body.addWidget(components.SectionHeader("Histórico de sessões"))
        self.sessions = QTableWidget(0, 5, historico)
        self.sessions.setHorizontalHeaderLabels(
            ["Versão", "Host", "Início", "Duração", "Tamanho"]
        )
        _tidy_table(self.sessions, stretch_last=True)
        self.sessions.setMinimumHeight(180)
        historico.body.addWidget(self.sessions)
        layout.addWidget(historico)
        layout.addStretch()

        # Desvincular é destrutivo em aparência (não apaga nada, mas é o que a
        # pessoa teme) e raro. Ao lado de Hospedar, era um clique errado à
        # espera; aqui embaixo, discreto, continua a um clique de distância.
        rodape = QHBoxLayout()
        rodape.addStretch()
        self.unlink_button = QPushButton("Desvincular do repositório", miolo)
        components.set_variant(self.unlink_button, "ghost-danger")
        icons.decorate(self.unlink_button, "unlink", role="muted")
        self.unlink_button.clicked.connect(self.window.unlink_current)
        rodape.addWidget(self.unlink_button)
        layout.addLayout(rodape)

    # ---------------------------------------------------------------- #

    def set_loading(self) -> None:
        """Enquanto o GitHub não responde. Limpa o que era do mundo anterior."""
        self.reason.setText("Consultando o GitHub…")
        self.badge.setVisible(False)
        self.header.set_link("", "")
        self.facts.clear()
        self.facts_empty.setText("")
        self.resume_box.setVisible(False)
        self.lock_banner.setVisible(False)
        self.mods.clear()
        self.sessions.setRowCount(0)

    def show_status(self, status, sessions: list[dict], interrupted=None) -> None:
        self.status = status
        self.interrupted = interrupted
        self.title.setText(status.name)
        self.header.set_link(status.repo, f"https://github.com/{status.repo}")

        pendente = interrupted is not None and interrupted.has_unpublished_progress
        if pendente:
            self.resume_label.setText(
                f"<b>Você tem uma sessão pendente neste mundo.</b><br>"
                f"O mundo está travado em seu nome desde "
                f"{interrupted.lock.since:%d/%m %H:%M UTC} e há progresso que nunca "
                f"chegou ao GitHub. Enquanto isso, ninguém do grupo consegue hospedar."
            )
        self.resume_box.setVisible(pendente)

        self.badge.setVisible(True)
        self.badge.set_action(status.plan.action)
        self.reason.setText(status.plan.reason)

        if status.lock:
            self.lock_banner.set_text(
                f"<b>{status.lock.holder}</b> está hospedando desde "
                f"{status.lock.since:%d/%m %H:%M UTC}. Espere essa sessão terminar."
            )
        self.lock_banner.setVisible(bool(status.lock))

        self._show_facts(status)

        self.mods.clear()
        exigidos = (
            status.manifest.workshop_items
            if status.manifest
            else (status.local.workshop_items if status.local else ())
        )
        for item in exigidos or ("(nenhum)",):
            self.mods.addItem(str(item))
        self.mods_section.set_count(len(exigidos or ()))

        self.sessions.setRowCount(len(sessions))
        for linha, sessao in enumerate(sessions):
            minutos = int(sessao.get("duration_s", 0)) // 60
            valores = (
                str(sessao.get("world_version", "?")),
                str(sessao.get("host", "?")),
                _br_datetime(str(sessao.get("started_at", ""))),
                f"{minutos // 60}h{minutos % 60:02d}" if minutos >= 60 else f"{minutos} min",
                _human(int(sessao.get("save_bytes", 0))),
            )
            for coluna, texto in enumerate(valores):
                self.sessions.setItem(linha, coluna, QTableWidgetItem(texto))

        self._show_actions(status)

    def _show_facts(self, status) -> None:
        if not status.manifest:
            self.facts.clear()
            self.facts_empty.setText(
                "Nada publicado ainda. Ao enviar pela primeira vez, o mundo vira uma "
                "release neste repositório e o grupo passa a poder baixá-lo."
            )
            self.facts_empty.setVisible(True)
            return

        m = status.manifest
        self.facts_empty.setVisible(False)
        self.facts.set_facts(
            [
                ("Versão na nuvem", str(m.world_version)),
                ("Sua versão", str(status.plan.local_version or "—")),
                ("Publicada por", m.created_by),
                ("Quando", f"{m.created_at:%d/%m/%Y %H:%M UTC}"),
                ("Tamanho", _human(m.uncompressed_bytes)),
                ("Arquivos", f"{m.file_count:,}".replace(",", ".")),
            ]
        )

    def _repaint_actions(self) -> None:
        """O tema mudou; os ícones dos botões guardam a cor do esquema antigo."""
        if self.status is not None:
            self._show_actions(self.status)

    def _show_actions(self, status) -> None:
        """Qual botão é o principal depende do estado — e é a única coisa que
        separa "o que eu faço agora?" de dois botões idênticos lado a lado."""
        acao = status.plan.action

        self.sync_button.setEnabled(acao is not SyncAction.IN_SYNC)
        self.sync_button.setText(self.SYNC_LABELS.get(acao, "Sincronizar"))
        self.host_button.setEnabled(
            acao is not SyncAction.NOTHING and not (status.lock and acao is SyncAction.CONFLICT)
        )

        # Com o mundo em dia não há o que sincronizar: hospedar é o que resta.
        # Em qualquer outro estado, sincronizar vem antes de jogar.
        principal = self.host_button if acao is SyncAction.IN_SYNC else self.sync_button
        secundario = self.host_button if principal is self.sync_button else self.sync_button
        components.set_variant(principal, "primary")
        components.set_variant(secundario, "secondary")

        # A ordem dos botões nunca muda — só o peso. Trocá-los de lugar entre
        # dois refreshes moveria o botão de baixo do cursor de quem já ia clicar.
        nome = components.ACTION_ICONS.get(acao)
        if nome:
            self.sync_button.setIcon(icons.icon(nome, role="on_accent" if principal
                                                is self.sync_button else "text"))
        else:
            self.sync_button.setIcon(icons.icon("refresh", role="muted"))
        self.host_button.setIcon(
            icons.icon("play", role="on_accent" if principal is self.host_button else "text")
        )


# --------------------------------------------------------------------------- #
# Tela 3 — sessão
# --------------------------------------------------------------------------- #


class SessionPage(QWidget):
    """A tela de esperar.

    Enquanto o mundo sobe não há nada a fazer além de esperar, então a tela toda
    responde a uma pergunta só: *em que pé está?*. O cronômetro e a etapa atual
    ficam grandes e no meio; o log, que é ruído no caso normal e a única coisa
    que importa no caso ruim, fica atrás de *Detalhes* e se abre sozinho quando
    dá errado.
    """

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        self._started: datetime | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        self.title = components.heading("Sessão em andamento", "h1", self)
        layout.addWidget(self.title)

        # -- o miolo: cronômetro, etapa e barra ---------------------------- #
        painel = components.Card(self, padding=24, spacing=10)

        self.elapsed = QLabel("00:00:00", painel)
        self.elapsed.setFont(theme.mono_font(theme.TYPE_SCALE["fs_display"]))
        self.elapsed.setAlignment(Qt.AlignmentFlag.AlignCenter)
        painel.body.addWidget(self.elapsed)

        legenda = components.muted("tempo de sessão", parent=painel)
        legenda.setAlignment(Qt.AlignmentFlag.AlignCenter)
        painel.body.addWidget(legenda)

        self.step = QLabel("Preparando…", painel)
        self.step.setWordWrap(True)
        self.step.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.step.setFont(theme.font_for("h2"))
        painel.body.addSpacing(6)
        painel.body.addWidget(self.step)

        self.bar = QProgressBar(painel)
        self.bar.setRange(0, 0)  # indeterminado até haver fração
        painel.body.addWidget(self.bar)
        layout.addWidget(painel)

        self.aviso = components.AlertBanner(
            tone="warn",
            text=(
                "<b>Não feche esta janela enquanto o mundo estiver subindo.</b><br>"
                "O backup ainda não chegou ao GitHub e o mundo continua travado em "
                "seu nome — ninguém do grupo consegue hospedar até ele voltar."
            ),
            parent=self,
        )
        layout.addWidget(self.aviso)

        # O log só interessa quando algo deu errado. Fora isso, é uma caixa
        # grande de texto técnico entre a pessoa e o que ela quer saber.
        self.details = components.CollapsibleSection("Detalhes", expanded=False, parent=self)
        self.log = QTextEdit(self.details)
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(160)
        self.details.body.addWidget(self.log)
        layout.addWidget(self.details)
        layout.addStretch()

        rodape = QHBoxLayout()
        rodape.addStretch()
        self.back_button = QPushButton("Voltar")
        self.back_button.setEnabled(False)
        self.back_button.clicked.connect(window.show_list)
        components.set_variant(self.back_button, "secondary")
        rodape.addWidget(self.back_button)
        layout.addLayout(rodape)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    def begin(self, world_name: str) -> None:
        self.title.setText(f"Sessão em andamento — {world_name}")
        self.log.clear()
        self.step.setText("Preparando…")
        self.elapsed.setText("00:00:00")
        self.bar.setRange(0, 0)
        self.back_button.setEnabled(False)
        components.set_variant(self.back_button, "secondary")
        self.details.set_expanded(False)
        self.aviso.setVisible(True)
        self._started = datetime.now(UTC)
        self._timer.start()

    def end(self) -> None:
        self._timer.stop()
        self.back_button.setEnabled(True)
        # Acabou: o aviso de não fechar deixa de valer, e voltar passa a ser a
        # única coisa que resta fazer.
        self.aviso.setVisible(False)
        components.set_variant(self.back_button, "primary")
        self.bar.setRange(0, 100)
        self.bar.setValue(100)

    def report(self, label: str, fraction: float) -> None:
        self.step.setText(label)
        if fraction < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(fraction * 100))
        if fraction < 0 or fraction >= 1.0:
            self.log.append(label)

    def show_details(self) -> None:
        """Abre o log. Chamado quando a sessão termina mal — é a hora em que ele
        deixa de ser ruído e vira a única coisa que interessa."""
        self.details.set_expanded(True)

    def _tick(self) -> None:
        if self._started is None:
            return
        segundos = int((datetime.now(UTC) - self._started).total_seconds())
        self.elapsed.setText(
            f"{segundos // 3600:02d}:{segundos // 60 % 60:02d}:{segundos % 60:02d}"
        )


# --------------------------------------------------------------------------- #
# Janela
# --------------------------------------------------------------------------- #


class MainWindow(QMainWindow):
    def __init__(self, app: App) -> None:
        super().__init__()
        self.app = app
        self.runner = JobRunner()
        self.current: WorldEntry | None = None

        self.setWindowTitle(f"PZ World Share {__version__}")
        self.resize(940, 680)

        self.stack = QStackedWidget()
        self.list_page = WorldListPage(self)
        self.detail_page = WorldDetailPage(self)
        self.session_page = SessionPage(self)
        for page in (self.list_page, self.detail_page, self.session_page):
            self.stack.addWidget(page)

        self.setCentralWidget(self.stack)
        self._build_header()
        self._build_menu()
        self.statusBar().showMessage("Pronto.")
        self.list_page.refresh()
        QTimer.singleShot(0, self._ensure_signed_in)

    # -- cabeçalho ---------------------------------------------------------- #

    def _build_header(self) -> None:
        """A faixa de identidade da janela.

        O menu continua onde estava — quem já sabe onde as coisas ficam não
        perde o caminho. O que esta faixa resolve é o estado da conta: ele vivia
        dentro de *Conta*, desabilitado, e a pergunta "estou conectado?" só tinha
        resposta para quem pensasse em abrir um menu para descobrir.

        Vai numa ``QToolBar`` — a área de topo que o ``QMainWindow`` já tem — e
        não num widget embrulhando o ``QStackedWidget``. O embrulho custou caro:
        com uma camada a mais entre a janela e a pilha, destruir a janela passava
        a estourar violação de acesso dentro do coletor, porque cada página
        guarda uma referência de volta para a janela e o PySide6 libera esse
        ciclo duas vezes. Com a pilha de volta como widget central direto, o
        problema some — e a barra é onde uma faixa dessas mora em Qt, de todo
        jeito.
        """
        self.toolbar = QToolBar("Cabeçalho", self)
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)

        barra = QFrame(self.toolbar)
        barra.setObjectName("AppHeader")
        linha = QHBoxLayout(barra)
        linha.setContentsMargins(20, 10, 20, 10)
        linha.setSpacing(10)

        marca = QLabel(barra)
        marca.setPixmap(icons.pixmap("logo", theme.tokens().accent, 22))
        linha.addWidget(marca)

        nome = QLabel("PZ World Share", barra)
        nome.setFont(theme.font_for("h2"))
        linha.addWidget(nome)
        linha.addWidget(components.muted(f"v{__version__}", parent=barra))
        linha.addStretch()

        self.header_account = components.muted("", parent=barra)
        self.header_account.setWordWrap(False)
        linha.addWidget(self.header_account)

        pasta = QPushButton("", barra)
        pasta.setToolTip("Abrir a pasta Zomboid")
        components.set_variant(pasta, "ghost")
        icons.decorate(pasta, "folder-open", role="muted", only=True)
        pasta.clicked.connect(self._open_zomboid_dir)
        linha.addWidget(pasta)

        self.toolbar.addWidget(barra)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

    # -- menu -------------------------------------------------------------- #

    def _build_menu(self) -> None:
        barra = self.menuBar()

        conta = barra.addMenu("&Conta")
        self.account_action = conta.addAction("Não conectado")
        self.account_action.setEnabled(False)
        conta.addSeparator()
        self.sign_in_action = conta.addAction("Entrar…")
        self.sign_in_action.triggered.connect(self._require_sign_in)
        self.sign_out_action = conta.addAction("Sair da conta")
        self.sign_out_action.triggered.connect(self.sign_out)

        ferramentas = barra.addMenu("&Ferramentas")
        for rotulo, icone, acao in (
            ("Configurações…", "gear", self.open_settings),
            ("Adicionar mundo por link…", "link", self.add_by_link),
            ("Abrir a pasta Zomboid", "folder-open", self._open_zomboid_dir),
        ):
            item = ferramentas.addAction(rotulo)
            item.setIcon(icons.icon(icone, role="muted"))
            item.triggered.connect(acao)

        ajuda = barra.addMenu("A&juda")
        ajuda.addAction("Sobre").triggered.connect(self._show_about)

        self._refresh_account_menu()

    def _refresh_account_menu(self, login: str | None = None) -> None:
        conectado = login or ("…" if self.app.is_signed_in else None)
        texto = f"Conectado como {conectado}" if conectado else "Não conectado"
        self.account_action.setText(texto)
        self.sign_in_action.setEnabled(not self.app.is_signed_in)
        self.sign_out_action.setEnabled(self.app.is_signed_in)
        # A mesma informação, agora à vista: o menu continua sendo o lugar de
        # *fazer* (entrar, sair), e o cabeçalho o de *saber*.
        self.header_account.setText(texto)

    def sign_out(self) -> None:
        self.app.sign_out()
        self.current = None
        self._refresh_account_menu()
        self.statusBar().showMessage("Desconectado do GitHub.")
        self.show_list()

    def _open_zomboid_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.app.folder.base)))

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "Sobre o PZ World Share",
            f"<b>PZ World Share {__version__}</b><br><br>"
            "Revezamento de host para mundos multiplayer de Project Zomboid.<br><br>"
            f"Pasta Zomboid: <code>{self.app.folder.base}</code><br>"
            f"Configurações: <code>{self.app.settings_store.path}</code><br>"
            f"Mundos vinculados: <code>{self.app.registry.path}</code>",
        )

    def open_settings(self) -> None:
        """A tela de configurações, e o que fazer quando ela é salva."""
        dialogo = SettingsDialog(self.app, self)
        if dialogo.exec() != SettingsDialog.DialogCode.Accepted:
            return
        self.app.apply_settings(dialogo.collect())
        self.current = None
        self.show_list()
        self.statusBar().showMessage(f"Configurações salvas. Lendo {self.app.folder.base}.")

    # -- navegação --------------------------------------------------------- #

    def show_list(self) -> None:
        self.list_page.refresh()
        self.stack.setCurrentWidget(self.list_page)

    def open_world(self, entry: WorldEntry) -> None:
        if not self._require_sign_in():
            return
        self.current = entry
        self.stack.setCurrentWidget(self.detail_page)
        self.detail_page.title.setText(entry.name)
        self.detail_page.set_loading()
        self._load_status()

    # -- login ------------------------------------------------------------- #

    def _ensure_signed_in(self) -> None:
        if self.app.is_signed_in:
            self.statusBar().showMessage("Conectado ao GitHub.")
            return
        self._require_sign_in()

    def _require_sign_in(self) -> bool:
        if self.app.is_signed_in:
            return True
        dialogo = SignInDialog(self.app, self)
        dialogo.start()
        aceito = dialogo.exec() == SignInDialog.DialogCode.Accepted
        if aceito:
            self.statusBar().showMessage("Conectado ao GitHub.")
        return aceito

    # -- ações ------------------------------------------------------------- #

    def add_by_link(self) -> None:
        if not self._require_sign_in():
            return
        dialogo = AddByLinkDialog(self)
        if dialogo.exec() != AddByLinkDialog.DialogCode.Accepted:
            return
        link = dialogo.link()
        if not link:
            return

        self._run(
            lambda progress: self.app.add_by_link(link),
            on_done=lambda entrada: (
                self.show_list(),
                self.statusBar().showMessage(
                    f"Mundo '{entrada.name}' vinculado a {entrada.repo}."
                ),
            ),
        )

    def _load_status(self) -> None:
        entry = self.current
        if entry is None:
            return

        def trabalho(progress):
            session = self.app.session_for(entry.name, entry.repo)
            sync = session.sync
            status = sync.status(entry.name)
            sessions = []
            for nome in sync.index.list_dir(layout.SESSIONS_DIR)[-25:]:
                raw, _ = sync.index.read_json(f"{layout.SESSIONS_DIR}/{nome}")
                if raw:
                    sessions.append(raw)
            # Reaproveita o status que acabou de custar rede, em vez de o
            # serviço buscar tudo de novo só para responder a mesma pergunta.
            me = self.app.current_user()
            interrompida = session.find_interrupted_session(
                entry.name, status=status, me=me
            )
            # O login volta junto de propósito: perguntá-lo de novo no `on_done`
            # seria uma ida à rede na thread da interface, com a janela parada
            # esperando o GitHub.
            return status, sessions, interrompida, me

        self._run(
            trabalho,
            on_done=lambda dados: (
                self.detail_page.show_status(*dados[:3]),
                self._refresh_account_menu(dados[3]),
            ),
        )

    def unlink_current(self) -> None:
        entry = self.current
        if entry is None:
            return

        resposta = QMessageBox.question(
            self,
            "Desvincular mundo",
            f"<b>Desvincular '{entry.name}' de {entry.repo or 'nenhum repositório'}?</b>"
            "<br><br>"
            "<b>Nada é apagado:</b> o save, as configurações e o repositório no GitHub "
            "continuam exatamente onde estão. O app só esquece que os dois estavam "
            "ligados.<br><br>"
            "Para voltar atrás, adicione o link de novo — o app vai perguntar se este "
            "save já é a versão publicada, em vez de baixar por cima.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if resposta != QMessageBox.StandardButton.Yes:
            return

        self.app.unlink_world(entry.name)
        self.current = None
        self.show_list()
        self.statusBar().showMessage(f"'{entry.name}' desvinculado.")

    def resume_current(self) -> None:
        """Publica o que ficou pendente de uma sessão que morreu no meio."""
        entry = self.current
        interrompida = self.detail_page.interrupted
        if entry is None or interrompida is None:
            return

        session = self.app.session_for(entry.name, entry.repo)
        self._run_with_progress(
            entry.name,
            lambda progress: session.resume_interrupted(
                entry.name, interrompida, progress=progress
            ),
            on_done=lambda _: self._load_status(),
        )

    def sync_current(self) -> None:
        entry = self.current
        status = self.detail_page.status
        if entry is None or status is None:
            return

        acao = status.plan.action
        if acao is SyncAction.CONFLICT:
            self._resolve_conflict(entry, status)
            return

        sync = self.app.sync_for(entry.name, entry.repo)

        def publicar_pela_primeira_vez(progress):
            manifest = sync.init(entry.name, progress=progress)
            # O repositório criado pode não ser o sugerido (nome já em uso),
            # então o vínculo é gravado com o nome real.
            self.app.remember_after_publish(entry.name, sync)
            return manifest

        acoes = {
            SyncAction.PULL: lambda progress: sync.pull(entry.name, progress=progress),
            SyncAction.PUSH: lambda progress: sync.push(entry.name, progress=progress),
            SyncAction.INIT: publicar_pela_primeira_vez,
        }
        trabalho = acoes.get(acao)
        if trabalho is None:
            return

        self._run_with_progress(entry.name, trabalho, on_done=lambda _: self._load_status())

    def _resolve_conflict(self, entry: WorldEntry, status) -> None:
        dialogo = ConflictDialog(status.plan, self)
        if dialogo.exec() != ConflictDialog.DialogCode.Accepted:
            return

        escolha = dialogo.choice()
        sync = self.app.sync_for(entry.name, entry.repo)

        if escolha == ConflictDialog.ADOPT:
            versao = status.plan.remote_version or 1
            self._run(
                lambda progress: sync.adopt_local(entry.name, versao),
                on_done=lambda _: self._load_status(),
            )
            return

        resolver = (
            sync.rescue_and_pull if escolha == ConflictDialog.RESCUE else sync.discard_and_pull
        )
        self._run_with_progress(
            entry.name,
            lambda progress: resolver(entry.name, progress=progress),
            on_done=lambda _: self._load_status(),
        )

    def host_current(self) -> None:
        """Hospedar, em duas fases.

        A checagem prévia lê o disco e **fala com o GitHub**. Feita direto aqui,
        no clique, ela travava a janela até a rede responder — e numa conexão
        ruim isso é o Windows marcando o app como "não está respondendo". Então
        a fase 1 vai para um worker e a fase 2 (os diálogos, que só podem rodar
        na thread da interface) espera o resultado.
        """
        entry = self.current
        if entry is None:
            return
        session = self.app.session_for(entry.name, entry.repo)

        def preflight(progress):
            progress("Conferindo mods e disponibilidade do mundo…", -1.0)
            check = session.check_mods(entry.name)
            lock, _, stale = session.inspect_lock()
            return check, lock, stale, self.app.current_user()

        self.statusBar().showMessage("Conferindo antes de hospedar…")
        self._run(preflight, on_done=lambda dados: self._host_after_preflight(session, *dados))

    def _host_after_preflight(self, session, check, lock, stale, me) -> None:
        """Fase 2: os diálogos, já com tudo em mãos e sem esperar rede."""
        entry = self.current
        if entry is None:
            return
        self.statusBar().showMessage("Pronto.")

        if not check.ok:
            MissingModsDialog(check, self).exec()
            return

        forcar = False
        if lock is not None and lock.holder != me:
            if not stale:
                QMessageBox.information(
                    self,
                    "Mundo ocupado",
                    f"{lock.holder} está hospedando desde "
                    f"{lock.since:%d/%m %H:%M UTC}. Espere essa sessão terminar.",
                )
                return
            if not confirm_force_unlock(
                lock.holder, lock.since.strftime("%d/%m %H:%M UTC"), self
            ):
                return
            forcar = True

        self.session_page.begin(entry.name)
        self.stack.setCurrentWidget(self.session_page)
        self._run(
            lambda progress: session.host(entry.name, force=forcar, progress=progress),
            on_progress=self.session_page.report,
            on_done=self._session_done,
            on_error=self._session_failed,
        )

    def _session_done(self, manifest) -> None:
        self.session_page.end()
        if manifest is None:
            self.session_page.log.append("O jogo fechou sem mudanças. Nada foi publicado.")
        else:
            self.session_page.log.append(
                f"Mundo publicado na versão {manifest.world_version} e liberado para o grupo."
            )
        self.list_page.refresh()

    def _session_failed(self, mensagem: str, erro: Exception) -> None:
        self.session_page.end()
        self.session_page.log.append(f"⚠ {mensagem}")
        # Deu errado: o log deixa de ser detalhe e passa a ser o que a pessoa
        # precisa ler (e copiar, se for pedir ajuda).
        self.session_page.show_details()
        if isinstance(erro, MissingMods):
            MissingModsDialog(erro_check(erro), self).exec()
        else:
            QMessageBox.warning(self, "A sessão não terminou bem", mensagem)

    # -- execução ---------------------------------------------------------- #

    def _run(self, work, *, on_progress=None, on_done=None, on_error=None) -> None:
        if self.runner.busy:
            QMessageBox.information(
                self, "Um instante", "Já há uma operação em andamento. Espere ela terminar."
            )
            return
        self.runner.start(
            work,
            on_progress=on_progress or (lambda texto, _: self.statusBar().showMessage(texto)),
            on_done=on_done,
            on_error=on_error or self._show_error,
        )

    def _run_with_progress(self, world_name: str, work, *, on_done=None) -> None:
        self.session_page.begin(world_name)
        self.stack.setCurrentWidget(self.session_page)

        def concluido(resultado):
            self.session_page.end()
            if on_done:
                on_done(resultado)
            self.stack.setCurrentWidget(self.detail_page)

        def falhou(mensagem, erro):
            self.session_page.end()
            self._show_error(mensagem, erro)

        self._run(
            work, on_progress=self.session_page.report, on_done=concluido, on_error=falhou
        )

    def _show_error(self, mensagem: str, erro: Exception) -> None:
        if isinstance(erro, AuthError):
            self.app.sign_out()
            QMessageBox.warning(self, "Sessão do GitHub expirada", mensagem)
            self._refresh_account_menu()
            self._require_sign_in()
            return
        if isinstance(erro, LockHeldError):
            QMessageBox.information(self, "Mundo ocupado", mensagem)
            return
        if isinstance(erro, GameNotFound):
            # A mensagem manda "apontar a pasta do jogo nas configurações" —
            # então o botão que leva até lá tem que estar aqui, ou a instrução
            # é uma promessa vazia.
            caixa = QMessageBox(
                QMessageBox.Icon.Warning, "Jogo não encontrado", mensagem, parent=self
            )
            abrir = caixa.addButton("Abrir configurações", QMessageBox.ButtonRole.AcceptRole)
            caixa.addButton("Fechar", QMessageBox.ButtonRole.RejectRole)
            caixa.exec()
            if caixa.clickedButton() is abrir:
                self.open_settings()
            return
        QMessageBox.warning(self, "Não deu certo", mensagem)
        self.statusBar().showMessage("Falhou.")


def erro_check(erro: MissingMods):
    """Reconstrói um ``ModCheck`` a partir do erro, para reaproveitar o diálogo."""
    from ..services.mods_service import ModCheck

    return ModCheck(required=erro.missing, installed=(), missing=erro.missing)


def run(app: App) -> int:
    qt = QApplication.instance() or QApplication(sys.argv)
    # O tema é aplicado aqui e em nenhum outro lugar. Os testes montam a janela
    # com um QApplication cru, então nenhum widget pode depender disto para
    # existir — só para ficar bonito.
    qt.setApplicationName("PZ World Share")
    theme.apply_theme(qt)
    qt.setWindowIcon(icons.app_icon())
    window = MainWindow(app)
    window.show()
    return qt.exec()
