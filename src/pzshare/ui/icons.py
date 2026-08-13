"""Ícones: SVG escrito aqui dentro, colorido pelo tema.

Sem pasta de assets de propósito. O ``pzshare.spec`` constrói um ``.exe`` único
que circula a mão, e um arquivo de dado significa ``sys._MEIPASS`` — o tipo de
coisa que funciona em desenvolvimento e falha na máquina de quem recebeu o
arquivo. São quatro quilobytes de texto; eles cabem no código.

Cada desenho traz ``@@`` no lugar da cor, e é o token do tema que entra ali. Foi
por isso que os glifos unicode (``⚙``, ``⚠``, ``✓``) saíram: eles herdam a cor do
texto e não têm como acompanhar um selo colorido nem um botão primário.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QSize, Qt, Slot
from PySide6.QtGui import QGuiApplication, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from . import theme

_ABRE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="@@" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
)

_TRACOS: dict[str, str] = {
    "arrow-left": '<path d="M19 12H5M12 19l-7-7 7-7"/>',
    "gear": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 '
        "1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 "
        "19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 "
        ".33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 "
        "0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 "
        "0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 "
        "2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 "
        '0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "link": (
        '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>'
        '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'
    ),
    "refresh": (
        '<path d="M23 4v6h-6M1 20v-6h6"/>'
        '<path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>'
    ),
    "cloud-download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
    "cloud-upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
    "cloud-plus": (
        '<path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"/><path d="M12 11v6M9 14h6"/>'
    ),
    "alert-triangle": (
        '<path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 '
        '0 0-3.42 0z"/><path d="M12 9v4M12 17h.01"/>'
    ),
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "x-circle": '<circle cx="12" cy="12" r="10"/><path d="M15 9l-6 6M9 9l6 6"/>',
    "play": '<path d="M6 3.5 20 12 6 20.5z"/>',
    "chevron-right": '<path d="M9 18l6-6-6-6"/>',
    "chevron-down": '<path d="M6 9l6 6 6-6"/>',
    "external-link": (
        '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'
        '<path d="M15 3h6v6M10 14 21 3"/>'
    ),
    "folder-open": (
        '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
    ),
    "unlink": (
        '<path d="M8 17H6a5 5 0 0 1 0-10h2"/><path d="M16 7h2a5 5 0 0 1 3.54 8.54"/>'
        '<path d="M9 12h4"/><path d="M3 3l18 18"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/>'
        '<path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 '
        '15.3 15.3 0 0 1 4-10z"/>'
    ),
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    # O logo: um mundo que passa de mão em mão.
    "logo": (
        '<circle cx="12" cy="12" r="3.5"/>'
        '<path d="M12 2.5a9.5 9.5 0 0 1 9.2 7.1"/><path d="M12 21.5a9.5 9.5 0 0 1-9.2-7.1"/>'
        '<path d="M18.4 8.4l2.8 1.2 1.2-2.8"/><path d="M5.6 15.6l-2.8-1.2-1.2 2.8"/>'
    ),
}

#: Cada papel é um token do tema — assim o ícone acompanha claro/escuro sozinho.
_PAPEIS = {
    "text": "text",
    "muted": "text_muted",
    "faint": "text_faint",
    "accent": "accent",
    "on_accent": "on_accent",
    "ok": "ok",
    "warn": "warn",
    "info": "info",
    "danger": "danger",
}

_cache: dict[tuple, QIcon] = {}

_tela = None
_tela_dona = None


def _dpr() -> float:
    """A razão de pixels da tela, com a ``QScreen`` guardada numa global.

    ``QGuiApplication.primaryScreen()`` devolve um objeto que pertence à
    aplicação, e o PySide6 cria um invólucro Python novo a cada chamada — quando
    o coletor recolhe esse invólucro, leva junto o objeto C++ que a aplicação
    ainda usa. Como isto é chamado a cada ícone desenhado, são centenas de
    chances por sessão de derrubar a tela primária por baixo do Qt.

    É a terceira vez que este mesmo padrão aparece aqui (as outras duas estão no
    ``theme.py``): acessor de singleton da aplicação chamado em laço, sem manter
    referência.
    """
    global _tela, _tela_dona

    app = QGuiApplication.instance()
    if app is None:
        return 1.0
    if _tela is None or _tela_dona is not app:
        _tela = app.primaryScreen()
        _tela_dona = app
    return float(_tela.devicePixelRatio()) if _tela is not None else 1.0


def _cor(role: str) -> str:
    return getattr(theme.tokens(), _PAPEIS.get(role, "text"))


def pixmap(name: str, color: str, size: int) -> QPixmap:
    """Rasteriza o desenho na resolução real da tela.

    ``QPixmap.loadFromData`` desenharia no tamanho intrínseco do SVG — 16 px de
    verdade — e a 150 % de escala isso sai borrado. Aqui o alvo é
    ``size * devicePixelRatio`` e o pixmap carrega a razão, então o Qt o exibe no
    tamanho lógico certo, nítido.
    """
    dpr = _dpr()
    lado = max(1, round(size * dpr))
    imagem = QImage(lado, lado, QImage.Format.Format_ARGB32_Premultiplied)
    imagem.fill(Qt.GlobalColor.transparent)

    svg = (_ABRE + _TRACOS[name] + "</svg>").replace("@@", color)
    pintor = QPainter(imagem)
    try:
        QSvgRenderer(svg.encode("utf-8")).render(pintor)
    finally:
        pintor.end()

    pm = QPixmap.fromImage(imagem)
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, *, role: str = "text", size: int = 16) -> QIcon:
    """O ícone, já na cor do tema atual.

    Devolve um ``QIcon`` vazio se algo der errado. Se o plugin ``qsvg`` sumir de
    um build, o app tem que perder os ícones — não deixar de abrir na máquina de
    quem só queria jogar.
    """
    chave = (name, role, size, theme.current_scheme())
    pronto = _cache.get(chave)
    if pronto is not None:
        return pronto

    try:
        ico = QIcon(pixmap(name, _cor(role), size))
        # O botão Sincronizar passa a vida desabilitado (mundo em dia); sem esta
        # variante o ícone continuaria em contraste cheio ao lado do texto apagado.
        ico.addPixmap(
            pixmap(name, theme.tokens().text_faint, size),
            QIcon.Mode.Disabled,
            QIcon.State.Off,
        )
    except Exception:
        ico = QIcon()

    _cache[chave] = ico
    return ico


def app_icon() -> QIcon:
    """O ícone da janela, em vários tamanhos (barra de título, Alt-Tab, taskbar)."""
    ico = QIcon()
    try:
        cor = theme.tokens().accent
        for lado in (16, 24, 32, 48, 64, 128, 256):
            ico.addPixmap(pixmap("logo", cor, lado))
    except Exception:
        return QIcon()
    return ico


def invalidate() -> None:
    """Esquece os ícones desenhados. Chamado quando o esquema de cores muda."""
    _cache.clear()


class _Vinculo(QObject):
    """Mantém o ícone de um widget na cor do tema.

    Existe como ``QObject`` **filho do widget** por causa do tempo de vida: uma
    closure ligada a ``changed`` sobrevive ao botão e, na próxima troca de tema,
    chama ``setIcon`` num objeto C++ que já morreu. Sendo filho, o Qt destrói
    este vínculo junto com o widget e desliga o sinal sozinho.
    """

    def __init__(self, widget, name: str, role: str, size: int) -> None:
        super().__init__(widget)
        self._widget = widget
        self._name = name
        self._role = role
        self._size = size
        self.apply()
        theme.instance().changed.connect(self.apply)

    @Slot()
    def apply(self) -> None:
        self._widget.setIcon(icon(self._name, role=self._role, size=self._size))


def decorate(
    widget, name: str, *, role: str = "text", size: int = 16, only: bool = False
) -> _Vinculo:
    """Põe um ícone num botão e o mantém acompanhando o tema.

    ``only=True`` tira o texto e o transforma em dica — para os botões de barra,
    onde o rótulo escrito não caberia.
    """
    if only:
        widget.setToolTip(widget.toolTip() or widget.text())
        widget.setText("")
    widget.setIconSize(QSize(size, size))
    return _Vinculo(widget, name, role, size)
