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

        # -- via curta: código de oito caracteres -------------------------- #
        self._device_box = QWidget()
        device_layout = QVBoxLayout(self._device_box)
        device_layout.setContentsMargins(0, 0, 0, 0)

        self._status = QLabel("Pedindo um código ao GitHub…")
        self._status.setWordWrap(True)
        device_layout.addWidget(self._status)

        self._code_label = QLabel("")
        font = self._code_label.font()
        font.setPointSize(font.pointSize() + 10)
        font.setBold(True)
        self._code_label.setFont(font)
        self._code_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        device_layout.addWidget(self._code_label)

        self._open_button = QPushButton("Abrir a página do GitHub")
        self._open_button.setEnabled(False)
        self._open_button.clicked.connect(self._open_page)
        device_layout.addWidget(self._open_button)

        layout.addWidget(self._device_box)

        self._separator = QLabel("<hr>Ou entre com um token pessoal:")
        self._separator.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self._separator)

        # -- via longa: token pessoal -------------------------------------- #
        self._token_help = QLabel(
            "<b>1.</b> Clique no botão abaixo — a página do GitHub abre com a "
            "permissão certa já marcada.<br>"
            "<b>2.</b> Role até o fim e clique em <i>Generate token</i>.<br>"
            "<b>3.</b> Copie o token que aparecer e cole aqui embaixo."
        )
        self._token_help.setTextFormat(Qt.TextFormat.RichText)
        self._token_help.setWordWrap(True)
        layout.addWidget(self._token_help)

        self.create_token_button = QPushButton("Criar token no GitHub")
        self.create_token_button.clicked.connect(lambda: webbrowser.open(NEW_TOKEN_URL))
        layout.addWidget(self.create_token_button)

        token_row = QHBoxLayout()
        self._token_field = QLineEdit()
        self._token_field.setEchoMode(QLineEdit.EchoMode.Password)
        self._token_field.setPlaceholderText("cole o token aqui")
        self._token_field.returnPressed.connect(self._use_token)
        token_row.addWidget(self._token_field)
        use_token = QPushButton("Entrar")
        use_token.clicked.connect(self._use_token)
        token_row.addWidget(use_token)
        layout.addLayout(token_row)

        self._error = QLabel("")
        self._error.setWordWrap(True)
        self._error.setStyleSheet("color: #c62828;")
        layout.addWidget(self._error)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def device_flow_available(self) -> bool:
        """Só há via curta se este build tiver um OAuth App registrado."""
        return bool(CLIENT_ID)

    def _hide_device_flow(self, motivo: str = "") -> None:
        self._device_box.setVisible(False)
        self._separator.setText("Entre com um token pessoal:")
        if motivo:
            self._error.setText(motivo)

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
            on_error=lambda mensagem, _erro: self._error.setText(mensagem),
        )

    def _open_page(self) -> None:
        if self._code is not None:
            webbrowser.open(self._code.verification_uri)

    def _use_token(self) -> None:
        token = self._token_field.text().strip()
        if not token:
            self._error.setText("Cole o token no campo antes de entrar.")
            return
        try:
            self._app.sign_in_with_token(token)
        except Exception as erro:
            self._error.setText(f"O token não funcionou: {erro}")
            return
        self.accept()



class AddByLinkDialog(QDialog):
    """Cola o endereço de um repositório e vincula o mundo."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Adicionar mundo por link")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                "Cole o endereço do repositório que seu amigo criou:\n"
                "por exemplo, https://github.com/fulano/world-share-servertest"
            )
        )
        self.field = QLineEdit()
        self.field.setPlaceholderText("https://github.com/usuario/world-share-…")
        layout.addWidget(self.field)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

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
        explicacao = QLabel(plan.reason)
        explicacao.setWordWrap(True)
        layout.addWidget(explicacao)

        self._rescue = QRadioButton(
            "Guardar o meu save numa release paralela e baixar o do grupo (recomendado)"
        )
        self._rescue.setChecked(True)
        self._discard = QRadioButton("Jogar fora o meu save e baixar o do grupo")
        self._adopt = QRadioButton(
            f"O meu save já é a versão {plan.remote_version} — só vincular, sem baixar"
        )
        self._adopt.setVisible(plan.conflict is ConflictKind.UNTRACKED_LOCAL)

        for botao in (self._rescue, self._discard, self._adopt):
            layout.addWidget(botao)

        aviso = QLabel(
            "Nada é apagado antes de a versão nova estar baixada e conferida no disco."
        )
        aviso.setWordWrap(True)
        layout.addWidget(aviso)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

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
        aviso = QLabel(
            "Este mundo usa mods da Steam Workshop que não estão neste computador.\n"
            "Abrir o mundo sem eles apaga construções, veículos e itens dos jogadores — "
            "por isso o app não deixa hospedar antes de você se inscrever."
        )
        aviso.setWordWrap(True)
        layout.addWidget(aviso)

        lista = QListWidget()
        for item in check.missing:
            lista.addItem(item)
        lista.itemDoubleClicked.connect(
            lambda item: webbrowser.open(
                f"https://steamcommunity.com/sharedfiles/filedetails/?id={item.text()}"
            )
        )
        layout.addWidget(lista)
        layout.addWidget(QLabel("Clique duas vezes num item para abrir a página dele."))

        abrir_todos = QPushButton("Abrir todos no navegador")
        abrir_todos.clicked.connect(lambda: [webbrowser.open(u) for u in check.subscribe_urls()])
        layout.addWidget(abrir_todos)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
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
