"""As peças que as três telas montam: cartão, selo, banner, seção, grade de fatos.

Uma regra atravessa o arquivo inteiro: **todo container herda de ``QFrame``**. Uma
subclasse de ``QWidget`` puro não pinta ``background`` nem ``border`` vindos da
folha de estilo — ela precisaria de ``WA_StyledBackground``. O banner de sessão
pendente que existia antes só funcionava porque era uma *instância* de
``QWidget``, não uma subclasse; repetir aquilo aqui daria um componente invisível
e uma tarde procurando por quê.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..domain.sync_decision import SyncAction
from . import icons, theme

#: O selo de cada situação do mundo: rótulo e tom. Veio do ``BADGES`` que morava
#: no ``main_window``, agora ao lado dos tons que o desenham.
STATUS_TONES: dict[SyncAction, tuple[str, str]] = {
    SyncAction.IN_SYNC: ("Em dia", "ok"),
    SyncAction.PULL: ("Desatualizado", "warn"),
    SyncAction.PUSH: ("Falta enviar", "info"),
    SyncAction.INIT: ("Nunca publicado", "new"),
    SyncAction.CONFLICT: ("Conflito", "danger"),
    SyncAction.NOTHING: ("Vazio", "neutral"),
}

#: O ícone que acompanha cada ação no botão principal do detalhe.
ACTION_ICONS: dict[SyncAction, str] = {
    SyncAction.PULL: "cloud-download",
    SyncAction.PUSH: "cloud-upload",
    SyncAction.INIT: "cloud-plus",
    SyncAction.CONFLICT: "alert-triangle",
}


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #


def restyle(widget: QWidget) -> None:
    """Faz o widget se redesenhar depois de uma propriedade dinâmica mudar.

    Esta é a armadilha número um de app Qt com folha de estilo: trocar uma
    propriedade depois que o widget já foi polido **não repinta nada**. O seletor
    passa a casar, a folha continua a mesma, e a tela não muda. Sem isto, o botão
    principal do detalhe nunca trocaria de peso.

    Tem que ser ``widget.style()``, e não um estilo guardado em algum lugar:
    com uma folha de estilo aplicada, o estilo efetivo de um widget é um
    ``QStyleSheetStyle`` que embrulha o Fusion, e é só ele que sabe reavaliar os
    seletores. Repolir com o Fusion cru não dá erro nenhum — simplesmente não
    muda nada, e o botão principal fica com cara de secundário para sempre.
    """
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def set_prop(widget: QWidget, name: str, value) -> None:
    """Troca uma propriedade dinâmica e repinta, se de fato mudou."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    restyle(widget)


def set_variant(widget: QWidget, variant: str) -> None:
    """O peso visual de um botão: ``primary``, ``secondary``, ``ghost``, ``ghost-danger``."""
    set_prop(widget, "variant", variant)


def heading(text: str, level: str = "h1", parent: QWidget | None = None) -> QLabel:
    """Um título de um degrau da escala — no lugar do ``pointSize() + 6`` na mão."""
    rotulo = QLabel(text, parent)
    rotulo.setProperty("level", level)
    rotulo.setFont(theme.font_for(level))
    return rotulo


def muted(text: str = "", *, small: bool = True, parent: QWidget | None = None) -> QLabel:
    """Texto secundário: dica, legenda, rodapé."""
    rotulo = QLabel(text, parent)
    rotulo.setProperty("muted", True)
    rotulo.setWordWrap(True)
    if small:
        rotulo.setProperty("level", "small")
        rotulo.setFont(theme.font_for("small"))
    return rotulo


def divider(parent: QWidget | None = None) -> QFrame:
    """Uma linha de um pixel, na cor da borda do tema."""
    linha = QFrame(parent)
    linha.setObjectName("Divider")
    linha.setFrameShape(QFrame.Shape.NoFrame)
    linha.setFixedHeight(1)
    return linha


# --------------------------------------------------------------------------- #
# Superfícies
# --------------------------------------------------------------------------- #


class Card(QFrame):
    """Uma superfície elevada. ``clickable`` liga o realce e o cursor de mão."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        clickable: bool = False,
        padding: int = 16,
        spacing: int = 8,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setProperty("clickable", clickable)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(padding, padding, padding, padding)
        self.body.setSpacing(spacing)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)


class StatusChip(QLabel):
    """A pílula colorida do estado.

    ``text()`` continua sendo texto puro. O selo antigo guardava HTML e o teste
    só passava porque a palavra aparecia por acaso dentro da marcação.
    """

    def __init__(
        self, text: str = "", tone: str = "neutral", parent: QWidget | None = None
    ) -> None:
        super().__init__(text, parent)
        self.setProperty("chip", True)
        self.setFont(theme.font_for("small"))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.set_tone(tone)

    def set_tone(self, tone: str, text: str | None = None) -> None:
        if text is not None:
            self.setText(text)
        set_prop(self, "tone", tone if tone in theme.TONES else "neutral")

    def set_action(self, action: SyncAction) -> None:
        rotulo, tom = STATUS_TONES[action]
        self.set_tone(tom, rotulo)


class AlertBanner(QFrame):
    """Aviso em linha: ícone, texto e, se for o caso, um botão de ação."""

    _ICONES: ClassVar[dict[str, str]] = {
        "ok": "check",
        "warn": "alert-triangle",
        "danger": "alert-triangle",
        "info": "info",
        "neutral": "info",
    }

    def __init__(
        self,
        *,
        tone: str = "warn",
        text: str = "",
        action_text: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("banner", True)

        linha = QHBoxLayout(self)
        linha.setContentsMargins(12, 10, 12, 10)
        linha.setSpacing(10)

        self._icon = QLabel(self)
        self._icon.setFixedSize(QSize(18, 18))
        self._icon.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        linha.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)

        self.label = QLabel(text, self)
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        linha.addWidget(self.label, 1)

        self.button: QPushButton | None = None
        if action_text:
            self.button = QPushButton(action_text, self)
            set_variant(self.button, "primary")
            linha.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)

        self._tone = ""
        self.set_tone(tone)
        theme.instance().changed.connect(self._repaint_icon)

    def set_tone(self, tone: str) -> None:
        self._tone = tone if tone in theme.TONES else "neutral"
        set_prop(self, "tone", self._tone)
        self._repaint_icon()

    def _repaint_icon(self) -> None:
        nome = self._ICONES.get(self._tone, "info")
        papel = self._tone if self._tone in ("ok", "warn", "info", "danger") else "muted"
        self._icon.setPixmap(icons.pixmap(nome, getattr(theme.tokens(), papel, "#888"), 18))

    def set_text(self, text: str) -> None:
        self.label.setText(text)


# --------------------------------------------------------------------------- #
# Seções
# --------------------------------------------------------------------------- #


class SectionHeader(QWidget):
    """Título de seção, com contagem opcional e um widget à direita."""

    def __init__(
        self,
        title: str,
        *,
        count: int | None = None,
        action: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        linha = QHBoxLayout(self)
        linha.setContentsMargins(0, 0, 0, 0)
        linha.setSpacing(8)

        self.title = heading(title, "h2", self)
        linha.addWidget(self.title)

        self.count = muted("", small=True, parent=self)
        self.count.setWordWrap(False)
        linha.addWidget(self.count)
        linha.addStretch()
        if action is not None:
            linha.addWidget(action)
        self.set_count(count)

    def set_count(self, n: int | None) -> None:
        self.count.setText("" if n is None else f"({n})")


class CollapsibleSection(QFrame):
    """Uma seção que começa fechada: cabeçalho clicável, chevron e conteúdo.

    Serve para o que é ruído no caso normal e essencial no caso ruim — a lista de
    mods e o log da sessão. Antes os dois ocupavam espaço fixo o tempo todo, e a
    lista de mods chegava a dizer "(nenhum)" em noventa pixels.
    """

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        *,
        count: int | None = None,
        expanded: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        fora = QVBoxLayout(self)
        fora.setContentsMargins(0, 0, 0, 0)
        fora.setSpacing(6)

        # QToolButton com ícone, e não `setArrowType`: a seta nativa é desenhada
        # pelo estilo, na cor dele, e não acompanharia o token.
        self.toggle = QToolButton(self)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.setFont(theme.font_for("h2"))
        self.toggle.clicked.connect(self._on_click)

        self.toggle.setText(title)
        self.count = muted("", parent=self)
        self.count.setWordWrap(False)

        cabecalho = QHBoxLayout()
        cabecalho.setContentsMargins(0, 0, 0, 0)
        cabecalho.setSpacing(8)
        cabecalho.addWidget(self.toggle)
        cabecalho.addWidget(self.count)
        cabecalho.addStretch()
        fora.addLayout(cabecalho)
        self.set_count(count)

        self.content = QWidget(self)
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(6)
        fora.addWidget(self.content)

        self._expanded = not expanded  # forçar a primeira aplicação
        self.set_expanded(expanded)

    def _on_click(self) -> None:
        self.set_expanded(not self._expanded)

    def set_expanded(self, on: bool) -> None:
        if on == self._expanded:
            return
        self._expanded = on
        self.content.setVisible(on)
        self.toggle.setIcon(icons.icon("chevron-down" if on else "chevron-right", role="muted"))
        self.toggled.emit(on)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_count(self, n: int | None) -> None:
        self.count.setText("" if n is None else f"({n})")


class FactGrid(QWidget):
    """Grade de rótulo e valor, duas colunas.

    Existe para acabar com o parágrafo de quatro linhas que era a tela de
    detalhe. "774.7 MB em 131.402 arquivos" no meio de uma frase é uma coisa que
    se lê; numa grade é uma coisa que se confere de relance.
    """

    def __init__(self, parent: QWidget | None = None, *, columns: int = 2) -> None:
        super().__init__(parent)
        self._columns = columns
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(28)
        self.grid.setVerticalSpacing(10)
        self._widgets: list[QWidget] = []

    def clear(self) -> None:
        for w in self._widgets:
            self.grid.removeWidget(w)
            # Sem `setParent(None)` aqui, de propósito. Órfão, o widget volta a
            # ser propriedade do Python; com um `deleteLater` já na fila, os dois
            # lados acabam destruindo o mesmo objeto — e o estouro só aparece
            # quando alguém gira o laço de eventos, longe daqui.
            w.hide()
            w.deleteLater()
        self._widgets = []

    def set_facts(self, facts: Sequence[tuple[str, str]]) -> None:
        self.clear()
        for indice, (rotulo, valor) in enumerate(facts):
            linha, coluna = divmod(indice, self._columns)
            caixa = QWidget(self)
            pilha = QVBoxLayout(caixa)
            pilha.setContentsMargins(0, 0, 0, 0)
            pilha.setSpacing(1)
            pilha.addWidget(muted(rotulo, parent=caixa))
            texto = QLabel(valor, caixa)
            texto.setWordWrap(True)
            pilha.addWidget(texto)
            self.grid.addWidget(caixa, linha, coluna)
            self._widgets.append(caixa)
        for coluna in range(self._columns):
            self.grid.setColumnStretch(coluna, 1)


class EmptyState(QWidget):
    """Nada para mostrar — e o que fazer a respeito.

    Um rótulo solto explicando a ausência é fácil de não ler. Glifo grande,
    manchete, explicação e um botão que resolve é o mesmo texto num formato que
    a pessoa percebe.
    """

    triggered = Signal()

    def __init__(
        self,
        icon_name: str,
        headline: str,
        body: str,
        *,
        cta_text: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name

        coluna = QVBoxLayout(self)
        # A margem lateral larga é o que segura o comprimento da linha. Usar
        # `setMaximumWidth` no rótulo não funciona: o layout calcula a altura
        # para a largura *disponível* (duas linhas), o máximo então estreita o
        # rótulo para menos da metade, e o texto que agora precisa de quatro
        # linhas é cortado na altura de duas.
        coluna.setContentsMargins(96, 48, 96, 48)
        coluna.setSpacing(12)
        coluna.addStretch()

        self.glyph = QLabel(self)
        self.glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        coluna.addWidget(self.glyph)

        self.headline = heading(headline, "h1", self)
        self.headline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        coluna.addWidget(self.headline)

        self.body = muted(body, small=False, parent=self)
        self.body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        politica = self.body.sizePolicy()
        politica.setVerticalPolicy(QSizePolicy.Policy.Minimum)
        self.body.setSizePolicy(politica)
        coluna.addWidget(self.body)

        self.cta: QPushButton | None = None
        if cta_text:
            self.cta = QPushButton(cta_text, self)
            set_variant(self.cta, "primary")
            self.cta.clicked.connect(self.triggered)
            coluna.addWidget(self.cta, 0, Qt.AlignmentFlag.AlignHCenter)

        coluna.addStretch()
        self._repaint_glyph()
        theme.instance().changed.connect(self._repaint_glyph)

    def _repaint_glyph(self) -> None:
        self.glyph.setPixmap(icons.pixmap(self._icon_name, theme.tokens().text_faint, 56))


# --------------------------------------------------------------------------- #
# Peças de tela
# --------------------------------------------------------------------------- #


class WorldCard(Card):
    """Um mundo na lista: nome, onde está e o repositório.

    Substituiu uma linha de tabela. Uma tabela de três colunas para um punhado de
    itens gasta o espaço com cabeçalho e grade e não dá destaque nenhum ao nome,
    que é a única coisa pela qual a pessoa procura.
    """

    activated = Signal(object)

    def __init__(self, entry, parent: QWidget | None = None) -> None:
        super().__init__(parent, clickable=True, padding=14, spacing=6)
        self.entry = entry

        topo = QHBoxLayout()
        topo.setContentsMargins(0, 0, 0, 0)
        topo.setSpacing(10)
        self.name_label = heading(entry.name, "h2", self)
        topo.addWidget(self.name_label)
        topo.addStretch()
        self.chip = StatusChip(parent=self)
        topo.addWidget(self.chip)
        self.body.addLayout(topo)

        self.repo_label = muted("", parent=self)
        self.body.addWidget(self.repo_label)

    def set_where(self, text: str, tone: str) -> None:
        self.chip.set_tone(tone, text)

    def set_repo(self, text: str) -> None:
        self.repo_label.setText(text)

    # -- interação --------------------------------------------------------- #

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.activated.emit(self.entry)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activated.emit(self.entry)
            return
        super().keyPressEvent(event)


class PageHeader(QWidget):
    """Voltar, título, selo e link — com espaço para botões à direita."""

    back_clicked = Signal()

    def __init__(
        self, title: str = "", *, back: bool = False, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        coluna = QVBoxLayout(self)
        coluna.setContentsMargins(0, 0, 0, 0)
        coluna.setSpacing(4)

        linha = QHBoxLayout()
        linha.setContentsMargins(0, 0, 0, 0)
        linha.setSpacing(10)

        self.back_button: QPushButton | None = None
        if back:
            self.back_button = QPushButton("Mundos", self)
            set_variant(self.back_button, "ghost")
            icons.decorate(self.back_button, "arrow-left", role="muted")
            self.back_button.clicked.connect(self.back_clicked)
            linha.addWidget(self.back_button)

        self.title = heading(title, "h1", self)
        linha.addWidget(self.title)

        self.chip = StatusChip(parent=self)
        self.chip.setVisible(False)
        linha.addWidget(self.chip)
        linha.addStretch()

        self.trailing = QHBoxLayout()
        self.trailing.setContentsMargins(0, 0, 0, 0)
        self.trailing.setSpacing(8)
        linha.addLayout(self.trailing)
        coluna.addLayout(linha)

        self.link = muted("", parent=self)
        self.link.setTextFormat(Qt.TextFormat.RichText)
        self.link.setOpenExternalLinks(False)
        self.link.linkActivated.connect(self._open)
        self.link.setVisible(False)
        coluna.addWidget(self.link)

    def set_title(self, text: str) -> None:
        self.title.setText(text)

    def set_link(self, text: str, url: str) -> None:
        if not text:
            self.link.setVisible(False)
            return
        self.link.setText(f'<a href="{url}" style="text-decoration:none">{text} ↗</a>')
        self.link.setVisible(True)

    def _open(self, url: str) -> None:
        QDesktopServices.openUrl(QUrl(url))
