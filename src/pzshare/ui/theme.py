"""O tema: cores, fonte e folha de estilo, seguindo o claro/escuro do Windows.

Por que existe uma paleta **e** uma folha de estilo, em vez de só uma delas:
a paleta é o único caminho para o que o Qt desenha por dentro (seleção nas
tabelas, ícones do ``QMessageBox``, texto desabilitado, tooltip, o menu); a folha
é o único caminho para o que a paleta não sabe nomear (superfície de cartão, raio
de canto, selo, banner, botão primário). Uma sozinha deixa metade do app fora.

Por que ``Fusion``: no Windows 10 o estilo padrão (``windowsvista``) **ignora** o
modo escuro. Medido nesta máquina — o sistema em escuro, ``colorScheme()``
dizendo ``Dark``, e a janela pintando ``#f0f0f0``. Trocar o estilo não é gosto,
é o que faz "seguir o Windows" acontecer.

Nada aqui é obrigatório para a janela montar: ``tokens()`` lê o esquema na hora e
cai no claro se ninguém chamou ``apply_theme``. É esse o contrato que deixa a
suíte de testes rodar sem tema.
"""

from __future__ import annotations

import os
import string
from dataclasses import asdict, dataclass

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette

# --------------------------------------------------------------------------- #
# Tokens
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Tokens:
    """As cores do app, num esquema.

    Os tons semânticos vêm em trio — ``warn``, ``warn_bg``, ``warn_fg`` — porque
    um selo precisa ser legível nos dois fundos. Reaproveitar o mesmo hex forte
    como fundo é o que faz um banner laranja de tema claro virar uma mancha
    ofuscante no escuro.
    """

    bg: str
    surface: str
    surface_hover: str
    border: str
    border_strong: str

    text: str
    text_muted: str
    text_faint: str

    accent: str
    accent_hover: str
    accent_pressed: str
    on_accent: str

    ok: str
    ok_bg: str
    ok_fg: str
    warn: str
    warn_bg: str
    warn_fg: str
    info: str
    info_bg: str
    info_fg: str
    new: str
    new_bg: str
    new_fg: str
    danger: str
    danger_bg: str
    danger_fg: str
    neutral: str
    neutral_bg: str
    neutral_fg: str

    alt_row: str
    selection: str
    selection_text: str


LIGHT = Tokens(
    bg="#f4f5f7",
    surface="#ffffff",
    surface_hover="#f7f9fc",
    border="#dfe3e8",
    border_strong="#c2c8d0",
    text="#1b1d21",
    text_muted="#5c636e",
    text_faint="#9aa1ac",
    accent="#2f6feb",
    accent_hover="#3a7bf5",
    accent_pressed="#2559c4",
    on_accent="#ffffff",
    ok="#1f7a3d",
    ok_bg="#e6f4ea",
    ok_fg="#186131",
    warn="#b35400",
    warn_bg="#fff3e0",
    warn_fg="#8a4b00",
    info="#1565c0",
    info_bg="#e6f0fb",
    info_fg="#134f97",
    new="#6a3fa0",
    new_bg="#f1ebfa",
    new_fg="#54307f",
    danger="#c0392b",
    danger_bg="#fdecea",
    danger_fg="#9b2c20",
    neutral="#5c636e",
    neutral_bg="#eceef1",
    neutral_fg="#4a515b",
    alt_row="#f7f8fa",
    selection="#2f6feb",
    selection_text="#ffffff",
)

DARK = Tokens(
    bg="#15171b",
    surface="#1e2126",
    surface_hover="#262a31",
    border="#2e333b",
    border_strong="#434a55",
    text="#e6e9ee",
    text_muted="#98a1ae",
    text_faint="#697180",
    accent="#4d8bff",
    accent_hover="#639aff",
    accent_pressed="#3c74e0",
    on_accent="#0d1117",
    ok="#4cc776",
    ok_bg="#16301f",
    ok_fg="#79dc9a",
    warn="#e08b3a",
    warn_bg="#33230f",
    warn_fg="#ffbd6b",
    info="#5aa0f0",
    info_bg="#132539",
    info_fg="#8cc2ff",
    new="#a980e8",
    new_bg="#241a36",
    new_fg="#c3a4f5",
    danger="#e2685c",
    danger_bg="#331816",
    danger_fg="#ff9a90",
    neutral="#98a1ae",
    neutral_bg="#272b32",
    neutral_fg="#b3bbc7",
    alt_row="#22262c",
    selection="#4d8bff",
    selection_text="#0d1117",
)

#: Os tons que ``StatusChip`` e ``AlertBanner`` aceitam.
TONES = ("ok", "warn", "info", "new", "danger", "neutral")

#: A escala tipográfica. Substitui o ``font.pointSize() + 6`` espalhado pelas
#: telas — um lugar só, e o QSS lê daqui também, então os dois não divergem.
TYPE_SCALE = {
    "fs_display": 28,
    "fs_h1": 18,
    "fs_h2": 13,
    "fs_body": 10,
    "fs_small": 9,
}

#: Espaçamento e raio, em px lógicos (o Qt 6 escala por DPI sozinho).
METRICS = {
    "radius": 8,
    "radius_sm": 4,
    "radius_pill": 999,
    "space": 8,
    "space_lg": 16,
}


# --------------------------------------------------------------------------- #
# Esquema
# --------------------------------------------------------------------------- #


#: O esquema que o último ``apply_theme`` fixou, se ele fixou algum.
#:
#: Precisa existir porque a paleta e a folha são uma coisa, e os tokens que os
#: componentes leem são outra: sem isto, ``apply_theme(app, scheme=Dark)``
#: pintaria a janela de escuro e cada selo, ícone e banner continuaria pedindo
#: cor de tema claro — metade da tela num esquema, metade no outro.
_override: Qt.ColorScheme | None = None

_hints = None
_hints_owner = None
_style = None


def _style_hints():
    """O ``QStyleHints`` da aplicação, guardado numa global — e é preciso guardar.

    ``QGuiApplication.styleHints()`` devolve um objeto que pertence à aplicação,
    mas o PySide6 cria um invólucro Python novo a cada chamada e o coletor, ao
    recolher esse invólucro, leva o objeto C++ junto. A chamada seguinte cai num
    ponteiro morto: violação de acesso, sem traceback, no meio de um
    ``gc``. Manter uma referência viva resolve — é o mesmo tipo de armadilha que
    o ``workers.py`` documenta para os sinais.
    """
    global _hints, _hints_owner

    app = QGuiApplication.instance()
    if app is None:
        return None
    if _hints is None or _hints_owner is not app:
        _hints = app.styleHints()
        _hints_owner = app
    return _hints


def current_scheme() -> Qt.ColorScheme:
    """O esquema em vigor: o que foi fixado, senão o ambiente, senão o Windows.

    ``PZSHARE_THEME`` existe para o suporte: é o único jeito de alguém conseguir
    reproduzir o que está vendo sem mexer na configuração do próprio sistema.

    A plataforma ``offscreen`` (a dos testes) devolve ``Unknown``. Mapear isso
    para claro explicitamente evita que a CI exercite um ramo por acidente.
    """
    if _override is not None:
        return _override

    forcado = os.environ.get("PZSHARE_THEME", "").strip().lower()
    if forcado == "dark":
        return Qt.ColorScheme.Dark
    if forcado == "light":
        return Qt.ColorScheme.Light

    dicas = _style_hints()
    ler = getattr(dicas, "colorScheme", None) if dicas is not None else None
    if ler is None:  # PySide6 < 6.5; o pyproject pede >= 6.6, isto é cinto e suspensório
        return Qt.ColorScheme.Light
    return Qt.ColorScheme.Dark if ler() is Qt.ColorScheme.Dark else Qt.ColorScheme.Light


def tokens(scheme: Qt.ColorScheme | None = None) -> Tokens:
    """As cores do esquema pedido, ou do que estiver valendo agora.

    Funciona sem ``apply_theme`` ter sido chamado — os componentes leem daqui na
    hora de montar, e os testes montam janela sem tema nenhum.
    """
    if scheme is None:
        scheme = current_scheme()
    return DARK if scheme is Qt.ColorScheme.Dark else LIGHT


def is_dark(scheme: Qt.ColorScheme | None = None) -> bool:
    return (scheme or current_scheme()) is Qt.ColorScheme.Dark


def icons_invalidate() -> None:
    """Joga fora os ícones já desenhados — eles carregam a cor do esquema antigo.

    Import preguiçoso de propósito: ``icons`` importa este módulo no topo, e
    fechar o círculo aqui em cima quebraria os dois.
    """
    from . import icons

    icons.invalidate()


# --------------------------------------------------------------------------- #
# Fontes
# --------------------------------------------------------------------------- #


def _base_font() -> QFont:
    fonte = QFont()
    # `setFamilies` dá uma cadeia de queda de verdade: a família variável só
    # existe no Windows 11 e cai para a do 10 sem precisar de `if platform`.
    fonte.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "Sans Serif"])
    fonte.setPointSizeF(float(TYPE_SCALE["fs_body"]))
    return fonte


def mono_font(points: float) -> QFont:
    """Monoespaçada, para o cronômetro da sessão e o código do device flow.

    Dígito proporcional faz o relógio tremer a cada segundo, porque o `1` é mais
    estreito que o `8` e a linha inteira se redesenha um pouco diferente.
    """
    fonte = QFont()
    fonte.setFamilies(["Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Monospace"])
    fonte.setStyleHint(QFont.StyleHint.Monospace)
    fonte.setPointSizeF(float(points))
    return fonte


def font_for(level: str = "body") -> QFont:
    """A fonte de um degrau da escala: ``display``, ``h1``, ``h2``, ``body``, ``small``."""
    fonte = _base_font()
    fonte.setPointSizeF(float(TYPE_SCALE[f"fs_{level}"]))
    if level in ("display", "h1") or level == "h2":
        fonte.setWeight(QFont.Weight.DemiBold)
    return fonte


# --------------------------------------------------------------------------- #
# Paleta
# --------------------------------------------------------------------------- #


def _palette(t: Tokens) -> QPalette:
    """O que o Qt desenha sem passar pela folha de estilo.

    Menu, tooltip, seleção em tabela, texto desabilitado e os ícones padrão do
    ``QMessageBox`` saem daqui — e é de propósito que o menu **não** esteja na
    folha: uma regra de QSS em ``QMenuBar`` substitui o desenho nativo inteiro no
    Windows, e aí você herda item, separador, seta de submenu e estado
    desabilitado. A paleta já resolve.
    """
    p = QPalette()
    c = QColor

    p.setColor(QPalette.ColorRole.Window, c(t.bg))
    p.setColor(QPalette.ColorRole.WindowText, c(t.text))
    p.setColor(QPalette.ColorRole.Base, c(t.surface))
    p.setColor(QPalette.ColorRole.AlternateBase, c(t.alt_row))
    p.setColor(QPalette.ColorRole.Text, c(t.text))
    p.setColor(QPalette.ColorRole.PlaceholderText, c(t.text_faint))
    p.setColor(QPalette.ColorRole.Button, c(t.surface))
    p.setColor(QPalette.ColorRole.ButtonText, c(t.text))
    p.setColor(QPalette.ColorRole.BrightText, c(t.danger))
    p.setColor(QPalette.ColorRole.Link, c(t.accent))
    p.setColor(QPalette.ColorRole.LinkVisited, c(t.new))
    p.setColor(QPalette.ColorRole.Highlight, c(t.selection))
    p.setColor(QPalette.ColorRole.HighlightedText, c(t.selection_text))
    p.setColor(QPalette.ColorRole.ToolTipBase, c(t.surface))
    p.setColor(QPalette.ColorRole.ToolTipText, c(t.text))
    p.setColor(QPalette.ColorRole.Light, c(t.surface_hover))
    p.setColor(QPalette.ColorRole.Midlight, c(t.border))
    p.setColor(QPalette.ColorRole.Mid, c(t.border_strong))
    p.setColor(QPalette.ColorRole.Dark, c(t.border_strong))
    p.setColor(QPalette.ColorRole.Shadow, c(t.bg))

    for papel in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.Highlight,
    ):
        p.setColor(QPalette.ColorGroup.Disabled, papel, c(t.text_faint))
    p.setColor(
        QPalette.ColorGroup.Disabled, QPalette.ColorRole.HighlightedText, c(t.text_faint)
    )

    return p


# --------------------------------------------------------------------------- #
# Folha de estilo
# --------------------------------------------------------------------------- #

# `string.Template` e não `str.format`: QSS é feito de chaves, e `format`
# obrigaria a dobrar cada uma delas em trezentas linhas. `${nome}` não colide
# com nada da sintaxe do QSS.
_QSS = string.Template(
    """
/* -- base ------------------------------------------------------------- */

QWidget {
    color: ${text};
}
QMainWindow, QDialog {
    background: ${bg};
}
QToolTip {
    background: ${surface};
    color: ${text};
    border: 1px solid ${border};
    border-radius: ${radius_sm}px;
    padding: 4px 8px;
}

/* -- superfícies ------------------------------------------------------- */

QFrame#Card {
    background: ${surface};
    border: 1px solid ${border};
    border-radius: ${radius}px;
}
QFrame#Card[clickable="true"]:hover {
    background: ${surface_hover};
    border-color: ${accent};
}
QFrame#Card[clickable="true"]:focus {
    border-color: ${accent};
}
QFrame#AppHeader {
    background: ${surface};
    border-bottom: 1px solid ${border};
}
QFrame#Divider {
    background: ${border};
    border: none;
    max-height: 1px;
    min-height: 1px;
}

/* -- tipografia -------------------------------------------------------- */

QLabel[level="display"] { font-size: ${fs_display}pt; font-weight: 600; }
QLabel[level="h1"]      { font-size: ${fs_h1}pt;      font-weight: 600; }
QLabel[level="h2"]      { font-size: ${fs_h2}pt;      font-weight: 600; }
QLabel[level="small"]   { font-size: ${fs_small}pt; }
QLabel[muted="true"]    { color: ${text_muted}; }
QLabel[faint="true"]    { color: ${text_faint}; }

/* O selo de validação das configurações: texto colorido, sem fundo — ele fica
   sob o campo e um bloco de cor ali competiria com o próprio campo. */
QLabel[badge="true"][tone="ok"]      { color: ${ok_fg}; }
QLabel[badge="true"][tone="warn"]    { color: ${warn_fg}; }
QLabel[badge="true"][tone="danger"]  { color: ${danger_fg}; }
QLabel[badge="true"][tone="neutral"] { color: ${text_muted}; }

/* -- selos ------------------------------------------------------------- */

QLabel[chip="true"] {
    padding: 3px 10px;
    border-radius: ${radius_pill}px;
    font-size: ${fs_small}pt;
    font-weight: 600;
}
QLabel[chip="true"][tone="ok"]      { background: ${ok_bg};      color: ${ok_fg}; }
QLabel[chip="true"][tone="warn"]    { background: ${warn_bg};    color: ${warn_fg}; }
QLabel[chip="true"][tone="info"]    { background: ${info_bg};    color: ${info_fg}; }
QLabel[chip="true"][tone="new"]     { background: ${new_bg};     color: ${new_fg}; }
QLabel[chip="true"][tone="danger"]  { background: ${danger_bg};  color: ${danger_fg}; }
QLabel[chip="true"][tone="neutral"] { background: ${neutral_bg}; color: ${neutral_fg}; }

/* -- banners ----------------------------------------------------------- */

QFrame[banner="true"] {
    border-radius: ${radius}px;
    border: 1px solid transparent;
}
QFrame[banner="true"][tone="ok"]      { background: ${ok_bg};      border-color: ${ok}; }
QFrame[banner="true"][tone="warn"]    { background: ${warn_bg};    border-color: ${warn}; }
QFrame[banner="true"][tone="info"]    { background: ${info_bg};    border-color: ${info}; }
QFrame[banner="true"][tone="danger"]  { background: ${danger_bg};  border-color: ${danger}; }
QFrame[banner="true"][tone="neutral"] { background: ${neutral_bg}; border-color: ${border_strong}; }

QFrame[banner="true"][tone="ok"]      QLabel { color: ${ok_fg}; }
QFrame[banner="true"][tone="warn"]    QLabel { color: ${warn_fg}; }
QFrame[banner="true"][tone="info"]    QLabel { color: ${info_fg}; }
QFrame[banner="true"][tone="danger"]  QLabel { color: ${danger_fg}; }
QFrame[banner="true"][tone="neutral"] QLabel { color: ${neutral_fg}; }

/* -- botões ------------------------------------------------------------ */
/*
 * Estilizar uma classe aqui desliga o desenho nativo dela: daqui para a frente
 * hover, pressed, disabled e focus são responsabilidade nossa. Por isso todos
 * os estados aparecem — sem o `:disabled`, o botão Sincronizar (que passa a
 * vida desabilitado, com o mundo em dia) ficaria com cara de clicável.
 *
 * A métrica generosa fica só nas variantes: `QPushButton` puro também é o botão
 * de todo `QMessageBox`, que herda esta folha.
 */

QPushButton {
    background: ${surface};
    color: ${text};
    border: 1px solid ${border_strong};
    border-radius: ${radius_sm}px;
    padding: 5px 12px;
}
QPushButton:hover    { background: ${surface_hover}; border-color: ${accent}; }
QPushButton:pressed  { background: ${border}; }
QPushButton:disabled { color: ${text_faint}; border-color: ${border}; background: ${surface}; }
QPushButton:focus    { border-color: ${accent}; }

QPushButton[variant="primary"] {
    background: ${accent};
    color: ${on_accent};
    border: 1px solid ${accent};
    border-radius: ${radius_sm}px;
    padding: 7px 18px;
    font-weight: 600;
}
QPushButton[variant="primary"]:hover {
    background: ${accent_hover};
    border-color: ${accent_hover};
}
QPushButton[variant="primary"]:pressed {
    background: ${accent_pressed};
    border-color: ${accent_pressed};
}
QPushButton[variant="primary"]:disabled {
    background: ${border};
    color: ${text_faint};
    border-color: ${border};
}

QPushButton[variant="secondary"] {
    background: ${surface};
    color: ${text};
    border: 1px solid ${border_strong};
    border-radius: ${radius_sm}px;
    padding: 7px 18px;
}
QPushButton[variant="secondary"]:hover    { background: ${surface_hover}; border-color: ${accent}; }
QPushButton[variant="secondary"]:pressed  { background: ${border}; }
QPushButton[variant="secondary"]:disabled { color: ${text_faint}; border-color: ${border}; }

QPushButton[variant="ghost"] {
    background: transparent;
    color: ${text_muted};
    border: 1px solid transparent;
    padding: 5px 10px;
}
QPushButton[variant="ghost"]:hover    { background: ${surface_hover}; color: ${text}; }
QPushButton[variant="ghost"]:pressed  { background: ${border}; }
QPushButton[variant="ghost"]:disabled { color: ${text_faint}; background: transparent; }

QPushButton[variant="ghost-danger"] {
    background: transparent;
    color: ${text_muted};
    border: 1px solid transparent;
    padding: 5px 10px;
}
QPushButton[variant="ghost-danger"]:hover   { background: ${danger_bg}; color: ${danger_fg}; }
QPushButton[variant="ghost-danger"]:pressed { background: ${danger_bg}; }

QToolButton {
    background: transparent;
    border: none;
    border-radius: ${radius_sm}px;
    padding: 4px 6px;
    color: ${text};
}
QToolButton:hover   { background: ${surface_hover}; }
QToolButton:pressed { background: ${border}; }

/* -- campos ------------------------------------------------------------ */

QLineEdit, QTextEdit, QPlainTextEdit {
    background: ${surface};
    color: ${text};
    border: 1px solid ${border_strong};
    border-radius: ${radius_sm}px;
    padding: 5px 8px;
    selection-background-color: ${selection};
    selection-color: ${selection_text};
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus { border-color: ${accent}; }
QLineEdit:disabled, QTextEdit:disabled { color: ${text_faint}; background: ${bg}; }

QRadioButton, QCheckBox { color: ${text}; spacing: 8px; }
QRadioButton:disabled, QCheckBox:disabled { color: ${text_faint}; }

/* -- listas e tabelas -------------------------------------------------- */

QTableWidget, QTableView, QListWidget, QListView {
    background: ${surface};
    alternate-background-color: ${alt_row};
    color: ${text};
    border: 1px solid ${border};
    border-radius: ${radius_sm}px;
    gridline-color: ${border};
    outline: none;
}
QTableWidget::item, QListWidget::item { padding: 5px 6px; border: none; }
QTableWidget::item:selected, QListWidget::item:selected {
    background: ${selection};
    color: ${selection_text};
}
QHeaderView { background: transparent; }
QHeaderView::section {
    background: ${bg};
    color: ${text_muted};
    border: none;
    border-bottom: 1px solid ${border};
    padding: 6px 8px;
    font-weight: 600;
}
QTableCornerButton::section { background: ${bg}; border: none; }

/* -- progresso --------------------------------------------------------- */
/*
 * Sem `margin` no chunk de propósito: em modo indeterminado (`setRange(0, 0)`,
 * onde a sessão passa a maior parte do tempo) uma margem pode fazer o pedaço
 * que anda não desenhar nada.
 */

QProgressBar {
    background: ${bg};
    border: 1px solid ${border};
    border-radius: ${radius_sm}px;
    height: 10px;
    text-align: center;
    color: ${text_muted};
    font-size: ${fs_small}pt;
}
QProgressBar::chunk {
    background: ${accent};
    border-radius: ${radius_sm}px;
}

/* -- rolagem ----------------------------------------------------------- */
/*
 * Barra de rolagem é tudo ou nada: mexeu numa parte, tem que cobrir handle,
 * as duas linhas e as duas páginas, ou sobram setas tortas e um puxador que
 * não arrasta.
 */

QScrollArea { background: transparent; border: none; }
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0;
    border: none;
}
QScrollBar::handle:vertical {
    background: ${border_strong};
    border-radius: 5px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: ${text_faint}; }
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 0;
    border: none;
}
QScrollBar::handle:horizontal {
    background: ${border_strong};
    border-radius: 5px;
    min-width: 28px;
}
QScrollBar::handle:horizontal:hover { background: ${text_faint}; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

/* -- rodapé ------------------------------------------------------------ */

QStatusBar { background: ${bg}; color: ${text_muted}; border-top: 1px solid ${border}; }
QStatusBar::item { border: none; }
"""
)


def _qss_vars(t: Tokens) -> dict[str, object]:
    return asdict(t) | TYPE_SCALE | METRICS


def build_qss(t: Tokens) -> str:
    """A folha com os tokens dentro.

    ``substitute`` e não ``safe_substitute``: um token escrito errado tem que
    estourar aqui, não virar um ``${accent}`` literal solto numa folha que o Qt
    ignora em silêncio.
    """
    return _QSS.substitute(_qss_vars(t))


# --------------------------------------------------------------------------- #
# Aplicar, e reagir à troca de esquema
# --------------------------------------------------------------------------- #


class _Watcher(QObject):
    """Avisa quem precisa redesenhar quando o Windows troca de esquema.

    Precisa ser um ``QObject`` com um slot de verdade, guardado numa global. Uma
    lambda ligada ao ``colorSchemeChanged`` é coletada e o app simplesmente para
    de seguir o sistema, sem erro nenhum — é a mesma armadilha que o
    ``workers.py`` documenta para os sinais do ``Job``.
    """

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._pendente = False

    @Slot()
    def on_scheme_changed(self) -> None:
        # O Windows dispara a notificação mais de uma vez por toggle; sem o
        # amortecedor a folha inteira é reaplicada três ou quatro vezes seguidas.
        if self._pendente:
            return
        self._pendente = True
        QTimer.singleShot(50, self._reaplicar)

    @Slot()
    def _reaplicar(self) -> None:
        self._pendente = False
        app = QGuiApplication.instance()
        if app is None:
            return
        # `scheme=None` solta qualquer esquema fixado: a partir daqui vale de
        # novo o que o Windows está dizendo, que é o que acabou de mudar.
        apply_theme(app)
        self.changed.emit()


_watcher: _Watcher | None = None
_ligado = False


def instance() -> _Watcher:
    """O watcher do tema. Ligue-se a ``.changed`` para redesenhar o que for seu."""
    global _watcher
    if _watcher is None:
        _watcher = _Watcher()
    return _watcher


def apply_theme(app, *, scheme: Qt.ColorScheme | None = None) -> None:
    """Estilo, fonte, paleta e folha — nesta ordem, e idempotente.

    A ordem importa: ``setStyle`` devolve a paleta padrão do estilo, então uma
    paleta definida antes dele desaparece sem avisar.

    ``scheme`` força um esquema. É o que torna o tema testável: a plataforma
    ``offscreen`` reporta ``Unknown``, e sem o parâmetro o ramo escuro nunca
    rodaria na CI — apareceria só na máquina de quem usa o app.
    """
    global _ligado, _override

    # Fixar antes de ler os tokens: é o que mantém paleta, folha, ícones e
    # componentes falando do mesmo esquema. `scheme=None` solta de novo, e o app
    # volta a seguir o Windows.
    _override = scheme
    icons_invalidate()

    global _style

    # Uma vez só: `setStyle` destrói o estilo anterior, e trocá-lo a cada troca
    # de esquema seria puxar o tapete de todo widget já polido. A referência
    # guardada é só para não repetir.
    if _style is None:
        app.setStyle("Fusion")
        _style = True

    t = tokens()
    app.setFont(_base_font())
    app.setPalette(_palette(t))
    app.setStyleSheet(build_qss(t))

    if not _ligado:
        dicas = _style_hints()
        sinal = getattr(dicas, "colorSchemeChanged", None) if dicas is not None else None
        if sinal is not None:
            sinal.connect(instance().on_scheme_changed)
            _ligado = True
