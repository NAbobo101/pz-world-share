"""Diálogos: login, adicionar por link, conflito e mods faltando.

Os dois últimos existem porque o app se recusa a decidir sozinho nessas horas.
Conflito significa que duas pessoas jogaram em paralelo, e escolher por elas é
apagar o progresso de alguém sem perguntar.
"""

from __future__ import annotations

import webbrowser

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..adapters.gh_auth import CLIENT_ID, NEW_TOKEN_URL
from ..domain.sync_decision import ConflictKind, SyncPlan
from ..services.mods_service import ModCheck
from . import components, icons, theme


def _ok_cancel(dialog: QDialog, ok_text: str) -> QDialogButtonBox:
    """Ok/Cancelar em português, e com o botão de confirmar em destaque."""
    caixa = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
        dialog,
    )
    confirmar = caixa.button(QDialogButtonBox.StandardButton.Ok)
    confirmar.setText(ok_text)
    components.set_variant(confirmar, "primary")
    caixa.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
    caixa.accepted.connect(dialog.accept)
    caixa.rejected.connect(dialog.reject)
    return caixa


class SignInDialog(QDialog):
    """Entrar no GitHub, por qualquer das duas vias — as duas só de clicar.

    A via curta é o Device Flow: um código de oito caracteres e pronto. Ela
    depende de um OAuth App registrado, então quando o ``CLIENT_ID`` está vazio
    ela simplesmente **não aparece**, em vez de mostrar um erro sobre uma
    configuração que o usuário não fez e não tem como fazer.

    A via longa é o token pessoal. O que a torna viável para quem não programa é
    o botão que abre a página de criação **com a permissão já marcada** — sem
    isso, "cole um Personal Access Token" manda a pessoa caçar a opção certa
    numa lista de trinta caixinhas.
    """

    def __init__(self, app, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Entrar no GitHub")
        self.setMinimumWidth(500)
        self._app = app
        self._flow = None
        self._code = None
        self._runner = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        layout.addWidget(components.heading("Entrar no GitHub", "h1", self))
        layout.addWidget(
            components.muted(
                "O app precisa da sua conta para baixar e publicar o mundo. "
                "Nada além disso.",
                small=False,
                parent=self,
            )
        )

        # -- via curta: código de oito caracteres -------------------------- #
        self._device_box = QWidget(self)
        device_layout = QVBoxLayout(self._device_box)
        device_layout.setContentsMargins(0, 0, 0, 0)
        caixa_codigo = components.Card(self._device_box)
        device_layout.addWidget(caixa_codigo)

        caixa_codigo.body.addWidget(components.SectionHeader("Entrar com um código"))

        self._status = QLabel("Pedindo um código ao GitHub…", caixa_codigo)
        self._status.setWordWrap(True)
        caixa_codigo.body.addWidget(self._status)

        self._code_label = QLabel("", caixa_codigo)
        self._code_label.setFont(theme.mono_font(theme.TYPE_SCALE["fs_display"]))
        self._code_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        caixa_codigo.body.addWidget(self._code_label)

        self._open_button = QPushButton("Abrir a página do GitHub", caixa_codigo)
        components.set_variant(self._open_button, "primary")
        self._open_button.setEnabled(False)
        self._open_button.clicked.connect(self._open_page)
        caixa_codigo.body.addWidget(self._open_button)

        layout.addWidget(self._device_box)

        self._separator = QLabel("Ou entre com um token pessoal:", self)
        self._separator.setTextFormat(Qt.TextFormat.RichText)
        self._separator.setFont(theme.font_for("h2"))
        layout.addWidget(self._separator)

        # -- via longa: token pessoal -------------------------------------- #
        caixa_token = components.Card(self)
        layout.addWidget(caixa_token)

        # Três passos, três linhas. Antes era um bloco de rich text emendado com
        # `<br>`, e o que se lê num bloco assim é "muito texto", não "três passos".
        self._token_help = QLabel(
            "<b>1.</b> Clique no botão abaixo — a página do GitHub abre com a "
            "permissão certa já marcada.<br>"
            "<b>2.</b> Role até o fim e clique em <i>Generate token</i>.<br>"
            "<b>3.</b> Copie o token que aparecer e cole aqui embaixo.",
            caixa_token,
        )
        self._token_help.setVisible(False)  # fica para quem lê o texto pelo atributo
        for numero, passo in enumerate(
            (
                "Clique no botão abaixo — a página do GitHub abre com a permissão "
                "certa já marcada.",
                "Role até o fim e clique em <i>Generate token</i>.",
                "Copie o token que aparecer e cole aqui embaixo.",
            ),
            start=1,
        ):
            linha = QHBoxLayout()
            linha.setSpacing(10)
            selo = components.StatusChip(str(numero), "info", caixa_token)
            linha.addWidget(selo, 0, Qt.AlignmentFlag.AlignTop)
            texto = QLabel(passo, caixa_token)
            texto.setTextFormat(Qt.TextFormat.RichText)
            texto.setWordWrap(True)
            linha.addWidget(texto, 1)
            caixa_token.body.addLayout(linha)

        self.create_token_button = QPushButton("Criar token no GitHub", caixa_token)
        icons.decorate(self.create_token_button, "external-link", role="on_accent")
        components.set_variant(self.create_token_button, "primary")
        self.create_token_button.clicked.connect(lambda: webbrowser.open(NEW_TOKEN_URL))
        caixa_token.body.addWidget(self.create_token_button)

        token_row = QHBoxLayout()
        token_row.setSpacing(8)
        self._token_field = QLineEdit(caixa_token)
        self._token_field.setEchoMode(QLineEdit.EchoMode.Password)
        self._token_field.setPlaceholderText("cole o token aqui")
        self._token_field.returnPressed.connect(self._use_token)
        token_row.addWidget(self._token_field, 1)
        use_token = QPushButton("Entrar", caixa_token)
        components.set_variant(use_token, "secondary")
        use_token.clicked.connect(self._use_token)
        token_row.addWidget(use_token)
        caixa_token.body.addLayout(token_row)

        self._error_banner = components.AlertBanner(tone="danger", parent=self)
        self._error = self._error_banner.label
        self._error_banner.setVisible(False)
        layout.addWidget(self._error_banner)

        # Sem isto o layout distribui a sobra entre os rótulos e o diálogo vira
        # um acordeão de espaços em branco.
        layout.addStretch()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _show_error(self, mensagem: str) -> None:
        """O erro precisa aparecer, não só existir: antes o rótulo ficava sempre
        montado e vazio, e escrever nele era a única coisa que o revelava."""
        self._error.setText(mensagem)
        self._error_banner.setVisible(bool(mensagem))

    @property
    def device_flow_available(self) -> bool:
        """Só há via curta se este build tiver um OAuth App registrado."""
        return bool(CLIENT_ID)

    def _hide_device_flow(self, motivo: str = "") -> None:
        self._device_box.setVisible(False)
        # "token pessoal" continua na frase nos dois caminhos: é o que diz à
        # pessoa que a via longa não é um plano B esquisito, é a via.
        self._separator.setText("Entre com um token pessoal:")
        if motivo:
            self._show_error(motivo)

    def start(self) -> None:
        """Começa o Device Flow, se este build tiver como."""
        from .workers import JobRunner

        if not self.device_flow_available:
            self._hide_device_flow()
            return

        try:
            self._flow, self._code = self._app.sign_in_start()
        except Exception as erro:
            self._hide_device_flow(str(erro))
            return

        self._code_label.setText(self._code.user_code)
        self._status.setText(
            f"Abra {self._code.verification_uri} e digite o código acima. "
            "Esta janela fecha sozinha quando você autorizar."
        )
        self._open_button.setEnabled(True)
        self._open_page()

        self._runner = JobRunner()
        self._runner.start(
            lambda progress: self._app.sign_in_finish(self._flow, self._code),
            on_done=lambda _: self.accept(),
            on_error=lambda mensagem, _erro: self._show_error(mensagem),
        )

    def _open_page(self) -> None:
        if self._code is not None:
            webbrowser.open(self._code.verification_uri)

    def _use_token(self) -> None:
        token = self._token_field.text().strip()
        if not token:
            self._show_error("Cole o token no campo antes de entrar.")
            return
        try:
            self._app.sign_in_with_token(token)
        except Exception as erro:
            self._show_error(f"O token não funcionou: {erro}")
            return
        self.accept()



class AddByLinkDialog(QDialog):
    """Cola o endereço de um repositório e vincula o mundo."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Adicionar mundo por link")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(components.heading("Adicionar mundo por link", "h1", self))

        cartao = components.Card(self)
        layout.addWidget(cartao)
        cartao.body.addWidget(
            QLabel("Cole o endereço do repositório que seu amigo criou:", cartao)
        )
        self.field = QLineEdit(cartao)
        self.field.setPlaceholderText("https://github.com/usuario/world-share-…")
        cartao.body.addWidget(self.field)
        cartao.body.addWidget(
            components.muted(
                "Por exemplo: https://github.com/fulano/world-share-servertest",
                parent=cartao,
            )
        )

        layout.addStretch()
        layout.addWidget(_ok_cancel(self, "Adicionar"))

    def link(self) -> str:
        return self.field.text().strip()


class ConflictDialog(QDialog):
    """As duas pontas avançaram. Só o usuário pode dizer o que fazer."""

    RESCUE = "rescue"
    DISCARD = "discard"
    ADOPT = "adopt"

    def __init__(self, plan: SyncPlan, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Conflito entre a sua versão e a do grupo")
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(
            components.heading("Conflito entre a sua versão e a do grupo", "h1", self)
        )

        explicacao = QLabel(plan.reason, self)
        explicacao.setWordWrap(True)
        layout.addWidget(explicacao)

        cartao = components.Card(self, spacing=12)
        layout.addWidget(cartao)

        self._rescue = QRadioButton(
            "Guardar o meu save numa release paralela e baixar o do grupo (recomendado)",
            cartao,
        )
        self._rescue.setChecked(True)
        self._discard = QRadioButton("Jogar fora o meu save e baixar o do grupo", cartao)
        self._adopt = QRadioButton(
            f"O meu save já é a versão {plan.remote_version} — só vincular, sem baixar",
            cartao,
        )
        self._adopt.setVisible(plan.conflict is ConflictKind.UNTRACKED_LOCAL)

        # Cada opção diz o que acontece com o progresso de quem escolhe. Sem
        # isso, as três frases parecem variações do mesmo, e a diferença entre
        # elas é a única coisa em jogo aqui.
        consequencias = (
            "Você não perde nada: o seu save vira uma release à parte, e dá para "
            "recuperá-lo depois.",
            "O seu progresso desde a última publicação é descartado.",
            "Nada é baixado nem apagado: o app só passa a tratar este save como a "
            "versão publicada.",
        )
        for botao, consequencia in zip(
            (self._rescue, self._discard, self._adopt), consequencias, strict=True
        ):
            cartao.body.addWidget(botao)
            nota = components.muted(consequencia, parent=cartao)
            nota.setContentsMargins(24, 0, 0, 0)
            # `isHidden`, não `isVisible`: nada está visível antes de o diálogo
            # aparecer, e `isVisible` esconderia as três notas de uma vez.
            nota.setVisible(not botao.isHidden())
            cartao.body.addWidget(nota)

        layout.addWidget(
            components.AlertBanner(
                tone="info",
                text=(
                    "Nada é apagado antes de a versão nova estar baixada e conferida "
                    "no disco."
                ),
                parent=self,
            )
        )

        layout.addStretch()
        layout.addWidget(_ok_cancel(self, "Continuar"))

    def choice(self) -> str:
        if self._discard.isChecked():
            return self.DISCARD
        if self._adopt.isChecked():
            return self.ADOPT
        return self.RESCUE


class MissingModsDialog(QDialog):
    """Lista os itens da Workshop que faltam, com link para cada um."""

    def __init__(self, check: ModCheck, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Faltam mods para hospedar")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(components.heading("Faltam mods para hospedar", "h1", self))

        layout.addWidget(
            components.AlertBanner(
                tone="warn",
                text=(
                    "Este mundo usa mods da Steam Workshop que não estão neste "
                    "computador. Abrir o mundo sem eles <b>apaga construções, veículos "
                    "e itens dos jogadores</b> — por isso o app não deixa hospedar "
                    "antes de você se inscrever."
                ),
                parent=self,
            )
        )

        cartao = components.Card(self)
        layout.addWidget(cartao)
        cartao.body.addWidget(
            components.SectionHeader("Mods que faltam", count=len(check.missing))
        )

        lista = QListWidget(cartao)
        for item in check.missing:
            lista.addItem(item)
        lista.itemDoubleClicked.connect(
            lambda item: webbrowser.open(
                f"https://steamcommunity.com/sharedfiles/filedetails/?id={item.text()}"
            )
        )
        cartao.body.addWidget(lista)
        cartao.body.addWidget(
            components.muted(
                "Clique duas vezes num item para abrir a página dele.", parent=cartao
            )
        )

        abrir_todos = QPushButton("Abrir todos no navegador", cartao)
        icons.decorate(abrir_todos, "external-link", role="on_accent")
        components.set_variant(abrir_todos, "primary")
        abrir_todos.clicked.connect(lambda: [webbrowser.open(u) for u in check.subscribe_urls()])
        cartao.body.addWidget(abrir_todos)

        layout.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Fechar")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


def confirm_force_unlock(holder: str, since: str, parent=None) -> bool:
    """Confirmação explícita antes de tomar o mundo de outra pessoa."""
    resposta = QMessageBox.question(
        parent,
        "Assumir um lock abandonado",
        f"<b>{holder}</b> travou este mundo em {since} e não o devolveu.<br><br>"
        "Se essa pessoa ainda estiver jogando, o progresso dela vai se perder quando "
        "você publicar. Confirme só se tiver certeza de que ninguém está no mundo.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return resposta == QMessageBox.StandardButton.Yes
