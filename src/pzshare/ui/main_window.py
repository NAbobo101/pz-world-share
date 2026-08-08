"""A janela: lista de mundos, detalhe do mundo, sessão em andamento.

Três telas empilhadas. Toda operação de rede ou disco vai para um ``JobRunner``;
o que fica aqui é montar widget, ler o que o serviço devolveu e traduzir isso
para uma frase em português.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, layout
from ..app import App, WorldEntry
from ..domain.errors import AuthError, GameNotFound, LockHeldError, MissingMods
from ..domain.sync_decision import SyncAction
from .dialogs import (
    AddByLinkDialog,
    ConflictDialog,
    MissingModsDialog,
    SignInDialog,
    confirm_force_unlock,
)
from .settings_dialog import SettingsDialog
from .workers import JobRunner

BADGES = {
    SyncAction.IN_SYNC: ("Em dia", "#2e7d32"),
    SyncAction.PULL: ("Desatualizado", "#ef6c00"),
    SyncAction.PUSH: ("Falta enviar", "#1565c0"),
    SyncAction.INIT: ("Nunca publicado", "#6a1b9a"),
    SyncAction.CONFLICT: ("Conflito", "#c62828"),
    SyncAction.NOTHING: ("Vazio", "#616161"),
}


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
    """A coluna "Onde está", sem prometer o que não foi verificado.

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


def _tidy_table(table: QTableWidget, *, stretch_last: bool = False) -> None:
    """Ajustes que toda tabela do app quer: sem numeração à esquerda, sem edição,
    e colunas largas o bastante para o texto não quebrar em duas linhas."""
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setStretchLastSection(stretch_last)


# --------------------------------------------------------------------------- #
# Tela 1 — mundos
# --------------------------------------------------------------------------- #


class WorldListPage(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window

        layout = QVBoxLayout(self)
        titulo = QLabel("Seus mundos")
        fonte = titulo.font()
        fonte.setPointSize(fonte.pointSize() + 6)
        fonte.setBold(True)
        titulo.setFont(fonte)
        layout.addWidget(titulo)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Mundo", "Onde está", "Repositório"])
        _tidy_table(self.table, stretch_last=True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.itemDoubleClicked.connect(lambda _: self._open_selected())
        layout.addWidget(self.table)

        botoes = QHBoxLayout()
        self.open_button = QPushButton("Abrir")
        self.open_button.clicked.connect(self._open_selected)
        botoes.addWidget(self.open_button)

        adicionar = QPushButton("Adicionar por link do GitHub…")
        adicionar.clicked.connect(self.window.add_by_link)
        botoes.addWidget(adicionar)

        # Também está no menu Ferramentas, mas ninguém procura menu quando o
        # jogo não é detectado — e é exatamente essa a hora de achar isto aqui.
        self.settings_button = QPushButton("⚙ Configurações")
        self.settings_button.clicked.connect(self.window.open_settings)
        botoes.addWidget(self.settings_button)

        botoes.addStretch()
        atualizar = QPushButton("Atualizar lista")
        atualizar.clicked.connect(self.refresh)
        botoes.addWidget(atualizar)
        layout.addLayout(botoes)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        self._entries: list[WorldEntry] = []

    def refresh(self) -> None:
        self._entries = self.window.app.list_worlds()
        self.table.setRowCount(len(self._entries))
        for linha, entrada in enumerate(self._entries):
            onde = _onde_esta(entrada)
            for coluna, texto in enumerate(
                (entrada.name, onde, entrada.repo or "— não vinculado —")
            ):
                self.table.setItem(linha, coluna, QTableWidgetItem(texto))

        if not self._entries:
            self.hint.setText(
                f"Nenhum mundo encontrado em {self.window.app.folder.base}.\n"
                "Crie um mundo pelo botão Host do Project Zomboid, ou adicione o "
                "repositório de um amigo pelo link."
            )
        else:
            self.hint.setText(
                "A situação de cada mundo (em dia, desatualizado, conflito) é consultada "
                "ao abri-lo — assim a lista carrega sem esperar a rede."
            )

    def selected(self) -> WorldEntry | None:
        linha = self.table.currentRow()
        return self._entries[linha] if 0 <= linha < len(self._entries) else None

    def _open_selected(self) -> None:
        entrada = self.selected()
        if entrada is not None:
            self.window.open_world(entrada)


# --------------------------------------------------------------------------- #
# Tela 2 — detalhe
# --------------------------------------------------------------------------- #


class WorldDetailPage(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        self.entry: WorldEntry | None = None
        self.status = None
        self.interrupted = None

        layout = QVBoxLayout(self)

        topo = QHBoxLayout()
        voltar = QPushButton("< Mundos")
        voltar.clicked.connect(window.show_list)
        topo.addWidget(voltar)
        self.title = QLabel("")
        fonte = self.title.font()
        fonte.setPointSize(fonte.pointSize() + 6)
        fonte.setBold(True)
        self.title.setFont(fonte)
        topo.addWidget(self.title)
        topo.addStretch()
        layout.addLayout(topo)

        self.badge = QLabel("")
        self.badge.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.badge)

        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        # Banner de sessão interrompida: aparece quando o lock é nosso e há
        # progresso que nunca subiu — ou seja, quando o app morreu no meio.
        self.resume_box = QWidget()
        resume_layout = QHBoxLayout(self.resume_box)
        resume_layout.setContentsMargins(8, 8, 8, 8)
        self.resume_box.setStyleSheet(
            "background: #fff3e0; border: 1px solid #ef6c00; border-radius: 6px;"
        )
        self.resume_label = QLabel("")
        self.resume_label.setWordWrap(True)
        resume_layout.addWidget(self.resume_label, 1)
        self.resume_button = QPushButton("Publicar e liberar o mundo")
        self.resume_button.clicked.connect(self.window.resume_current)
        resume_layout.addWidget(self.resume_button)
        self.resume_box.setVisible(False)
        layout.addWidget(self.resume_box)

        layout.addWidget(QLabel("Mods da Workshop exigidos:"))
        self.mods = QListWidget()
        self.mods.setMaximumHeight(90)
        layout.addWidget(self.mods)

        layout.addWidget(QLabel("Histórico de sessões:"))
        self.sessions = QTableWidget(0, 5)
        self.sessions.setHorizontalHeaderLabels(
            ["Versão", "Host", "Início", "Duração", "Tamanho"]
        )
        _tidy_table(self.sessions, stretch_last=True)
        layout.addWidget(self.sessions)

        botoes = QHBoxLayout()
        self.sync_button = QPushButton("Sincronizar")
        self.sync_button.clicked.connect(self.window.sync_current)
        botoes.addWidget(self.sync_button)

        self.host_button = QPushButton("Hospedar sessão")
        self.host_button.clicked.connect(self.window.host_current)
        botoes.addWidget(self.host_button)
        botoes.addStretch()

        self.unlink_button = QPushButton("Desvincular do repositório")
        self.unlink_button.clicked.connect(self.window.unlink_current)
        botoes.addWidget(self.unlink_button)
        layout.addLayout(botoes)

    def show_status(self, status, sessions: list[dict], interrupted=None) -> None:
        self.status = status
        self.interrupted = interrupted
        self.title.setText(status.name)

        if interrupted is not None and interrupted.has_unpublished_progress:
            self.resume_label.setText(
                f"<b>Você tem uma sessão pendente neste mundo.</b><br>"
                f"O mundo está travado em seu nome desde "
                f"{interrupted.lock.since:%d/%m %H:%M UTC} e há progresso que nunca "
                f"chegou ao GitHub. Enquanto isso, ninguém do grupo consegue hospedar."
            )
            self.resume_label.setTextFormat(Qt.TextFormat.RichText)
        self.resume_box.setVisible(
            interrupted is not None and interrupted.has_unpublished_progress
        )

        rotulo, cor = BADGES[status.plan.action]
        self.badge.setText(
            f'<span style="background:{cor};color:white;padding:3px 10px;'
            f'border-radius:9px;">{rotulo}</span>'
        )

        linhas = [status.plan.reason, f"Repositório: {status.repo}"]
        if status.manifest:
            m = status.manifest
            linhas.append(
                f"Na nuvem: versão {m.world_version}, publicada por {m.created_by} "
                f"em {m.created_at:%d/%m/%Y %H:%M UTC} — "
                f"{_human(m.uncompressed_bytes)} em {m.file_count} arquivos."
            )
        if status.lock:
            linhas.append(
                f"⚠ {status.lock.holder} está hospedando desde "
                f"{status.lock.since:%d/%m %H:%M UTC}."
            )
        self.summary.setText("\n".join(linhas))

        self.mods.clear()
        exigidos = (
            status.manifest.workshop_items
            if status.manifest
            else (status.local.workshop_items if status.local else ())
        )
        for item in exigidos or ("(nenhum)",):
            self.mods.addItem(str(item))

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

        acao = status.plan.action
        self.sync_button.setEnabled(acao is not SyncAction.IN_SYNC)
        self.sync_button.setText(
            {
                SyncAction.PULL: "Baixar a versão do grupo",
                SyncAction.PUSH: "Enviar o meu progresso",
                SyncAction.INIT: "Publicar no GitHub",
                SyncAction.CONFLICT: "Resolver conflito…",
            }.get(acao, "Sincronizar")
        )
        self.host_button.setEnabled(
            acao is not SyncAction.NOTHING and not (status.lock and acao is SyncAction.CONFLICT)
        )


# --------------------------------------------------------------------------- #
# Tela 3 — sessão
# --------------------------------------------------------------------------- #


class SessionPage(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        self._started: datetime | None = None

        layout = QVBoxLayout(self)
        self.title = QLabel("Sessão em andamento")
        fonte = self.title.font()
        fonte.setPointSize(fonte.pointSize() + 6)
        fonte.setBold(True)
        self.title.setFont(fonte)
        layout.addWidget(self.title)

        self.elapsed = QLabel("")
        layout.addWidget(self.elapsed)

        self.step = QLabel("Preparando…")
        self.step.setWordWrap(True)
        layout.addWidget(self.step)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)  # indeterminado até haver fração
        layout.addWidget(self.bar)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        layout.addWidget(self.log)

        self.aviso = QLabel(
            "Não feche esta janela enquanto o mundo estiver subindo: o backup ainda "
            "não chegou ao GitHub e o mundo continua travado em seu nome."
        )
        self.aviso.setWordWrap(True)
        layout.addWidget(self.aviso)

        self.back_button = QPushButton("Voltar")
        self.back_button.setEnabled(False)
        self.back_button.clicked.connect(window.show_list)
        layout.addWidget(self.back_button)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    def begin(self, world_name: str) -> None:
        self.title.setText(f"Sessão em andamento — {world_name}")
        self.log.clear()
        self.step.setText("Preparando…")
        self.bar.setRange(0, 0)
        self.back_button.setEnabled(False)
        self._started = datetime.now(UTC)
        self._timer.start()

    def end(self) -> None:
        self._timer.stop()
        self.back_button.setEnabled(True)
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

    def _tick(self) -> None:
        if self._started is None:
            return
        segundos = int((datetime.now(UTC) - self._started).total_seconds())
        self.elapsed.setText(
            f"Tempo de sessão: {segundos // 3600:02d}:"
            f"{segundos // 60 % 60:02d}:{segundos % 60:02d}"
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

        self._build_menu()
        self.statusBar().showMessage("Pronto.")
        self.list_page.refresh()
        QTimer.singleShot(0, self._ensure_signed_in)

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
        ferramentas.addAction("Configurações…").triggered.connect(self.open_settings)
        ferramentas.addAction("Adicionar mundo por link…").triggered.connect(self.add_by_link)
        ferramentas.addAction("Abrir a pasta Zomboid").triggered.connect(self._open_zomboid_dir)

        ajuda = barra.addMenu("A&juda")
        ajuda.addAction("Sobre").triggered.connect(self._show_about)

        self._refresh_account_menu()

    def _refresh_account_menu(self, login: str | None = None) -> None:
        conectado = login or ("…" if self.app.is_signed_in else None)
        self.account_action.setText(
            f"Conectado como {conectado}" if conectado else "Não conectado"
        )
        self.sign_in_action.setEnabled(not self.app.is_signed_in)
        self.sign_out_action.setEnabled(self.app.is_signed_in)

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
        self.detail_page.summary.setText("Consultando o GitHub…")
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
    window = MainWindow(app)
    window.show()
    return qt.exec()
