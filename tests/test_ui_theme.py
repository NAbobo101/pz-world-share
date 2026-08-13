"""O tema e as peças que as telas montam.

Não testa aparência — testa o que quebra em silêncio. Um token escrito errado no
QSS não levanta erro nenhum: o Qt descarta a regra e o app abre com uma caixa sem
cor, na máquina de quem usa. Aqui isso vira uma falha na hora.

Repare no ``scheme=`` do ``apply_theme``: a plataforma ``offscreen`` reporta
``ColorScheme.Unknown``, então sem forçar o esquema o ramo escuro nunca rodaria
nos testes — e escuro é justamente o que a maioria do grupo usa.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from pzshare.adapters.registry import WorldRegistry
from pzshare.app import App
from pzshare.domain.sync_decision import SyncAction
from pzshare.ui import components, icons, theme
from pzshare.ui.main_window import MainWindow

from .conftest import build_save
from .test_ui import TokenStoreFalso


@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def tema_limpo(qt_app):
    """Solta o esquema fixado ao fim de cada teste.

    Sem isto, um teste que força o escuro deixa ``theme._override`` apontando
    para lá e o seguinte — que só quer saber do que o ambiente diz — lê o valor
    errado.
    """
    yield
    theme.apply_theme(qt_app)


# --------------------------------------------------------------------------- #
# Tema
# --------------------------------------------------------------------------- #


def test_todo_token_do_qss_existe():
    """`substitute` levanta na hora certa; este teste diz *qual* token faltou."""
    faltando = set(theme._QSS.get_identifiers()) - set(theme._qss_vars(theme.LIGHT))
    assert not faltando, f"tokens usados no QSS e não definidos: {sorted(faltando)}"


def test_os_dois_esquemas_definem_as_mesmas_cores():
    """Um token só no claro vira uma regra descartada no escuro, sem erro nenhum."""
    assert theme.LIGHT.__slots__ == theme.DARK.__slots__


def test_o_tema_monta_a_janela_nos_dois_esquemas(qt_app, tmp_path: Path):
    zomboid = tmp_path / "Zomboid"
    build_save(zomboid)

    for esquema in (Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
        theme.apply_theme(qt_app, scheme=esquema)
        assert "${" not in qt_app.styleSheet()
        assert theme.current_scheme() is esquema

        janela = MainWindow(
            App(
                zomboid_dir=zomboid,
                registry=WorldRegistry(tmp_path / f"worlds-{esquema}.json"),
                token_store=TokenStoreFalso(),
            )
        )
        qt_app.processEvents()
        janela.close()


def test_trocar_de_esquema_com_a_janela_aberta_repinta_tudo(qt_app, tmp_path: Path):
    """O caminho que o Windows dispara ao alternar claro/escuro.

    Quem escuta são componentes espalhados (banners, ícones, o rodapé das
    configurações). Se um deles ficar ligado a um objeto já morto, o estouro
    acontece no meio do uso, não na abertura — que é o pior momento possível.
    """
    zomboid = tmp_path / "Zomboid"
    build_save(zomboid)
    janela = MainWindow(
        App(
            zomboid_dir=zomboid,
            registry=WorldRegistry(tmp_path / "worlds.json"),
            token_store=TokenStoreFalso(),
        )
    )
    qt_app.processEvents()

    for esquema in (Qt.ColorScheme.Dark, Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
        theme.apply_theme(qt_app, scheme=esquema)
        theme.instance().changed.emit()
        qt_app.processEvents()

    assert "${" not in qt_app.styleSheet()
    janela.close()


def test_o_escuro_e_escuro_e_o_claro_e_claro(qt_app):
    theme.apply_theme(qt_app, scheme=Qt.ColorScheme.Dark)
    escuro = qt_app.palette().window().color()
    theme.apply_theme(qt_app, scheme=Qt.ColorScheme.Light)
    claro = qt_app.palette().window().color()
    assert escuro.lightness() < claro.lightness()


def test_a_variavel_de_ambiente_manda_no_esquema(monkeypatch):
    """`PZSHARE_THEME` é o único jeito de alguém reproduzir o que está vendo."""
    monkeypatch.setenv("PZSHARE_THEME", "dark")
    assert theme.current_scheme() is Qt.ColorScheme.Dark
    monkeypatch.setenv("PZSHARE_THEME", "light")
    assert theme.current_scheme() is Qt.ColorScheme.Light


def test_os_tokens_funcionam_sem_o_tema_aplicado():
    """Os testes de tela montam widget sem chamar `apply_theme`. É o contrato."""
    assert theme.tokens(Qt.ColorScheme.Dark).bg != theme.tokens(Qt.ColorScheme.Light).bg


# --------------------------------------------------------------------------- #
# Ícones
# --------------------------------------------------------------------------- #


def test_todo_icone_desenha(qt_app):
    """Se o plugin `qsvg` sumir do build, isto falha aqui — não no Discord."""
    for nome in icons._TRACOS:
        assert not icons.icon(nome).isNull(), nome


def test_o_icone_muda_de_cor_com_o_esquema(qt_app):
    theme.apply_theme(qt_app, scheme=Qt.ColorScheme.Light)
    icons.invalidate()
    claro = icons.pixmap("gear", theme.tokens().text, 16).toImage()
    theme.apply_theme(qt_app, scheme=Qt.ColorScheme.Dark)
    icons.invalidate()
    escuro = icons.pixmap("gear", theme.tokens().text, 16).toImage()
    assert claro != escuro


def test_todo_icone_pedido_pelas_telas_existe():
    """Um nome errado devolveria KeyError só quando a tela abrisse."""
    usados = set(components.ACTION_ICONS.values()) | set(components.AlertBanner._ICONES.values())
    assert usados <= set(icons._TRACOS), sorted(usados - set(icons._TRACOS))


# --------------------------------------------------------------------------- #
# Componentes
# --------------------------------------------------------------------------- #


def test_cada_acao_de_sync_tem_selo_e_tom():
    """Um `SyncAction` novo sem selo daria KeyError na tela de detalhe."""
    for acao in SyncAction:
        rotulo, tom = components.STATUS_TONES[acao]
        assert rotulo
        assert tom in theme.TONES


def test_o_selo_guarda_texto_puro(qt_app):
    """O selo antigo guardava HTML, e o teste passava por acidente da marcação."""
    chip = components.StatusChip()
    chip.set_action(SyncAction.PULL)
    assert chip.text() == "Desatualizado"
    assert chip.property("tone") == "warn"


def test_trocar_a_variante_repinta(qt_app):
    """Sem o unpolish/polish, o seletor casa e a tela não muda. É *a* armadilha."""
    theme.apply_theme(qt_app, scheme=Qt.ColorScheme.Light)
    botao = QPushButton("Sincronizar")
    components.set_variant(botao, "secondary")
    assert botao.property("variant") == "secondary"
    components.set_variant(botao, "primary")
    assert botao.property("variant") == "primary"


def test_o_botao_primario_realmente_pinta_de_acento(qt_app):
    """Que a propriedade esteja certa não prova que a tela mudou.

    Um bug real passou por baixo de todos os outros testes: ``restyle`` repolia o
    widget com o estilo Fusion cru em vez do ``QStyleSheetStyle`` que a folha
    instala. A propriedade virava ``primary``, o teste passava, e o botão
    continuava cinza. Aqui a pergunta é sobre pixel.
    """
    theme.apply_theme(qt_app, scheme=Qt.ColorScheme.Light)
    acento = theme.tokens().accent.lower()

    janela = QWidget()
    coluna = QVBoxLayout(janela)
    botao = QPushButton("Sincronizar", janela)
    coluna.addWidget(botao)
    janela.resize(240, 60)
    janela.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    janela.show()
    qt_app.processEvents()

    def pixels_de_acento() -> int:
        imagem = janela.grab().toImage()
        return sum(
            1
            for y in range(imagem.height())
            for x in range(imagem.width())
            if imagem.pixelColor(x, y).name().lower() == acento
        )

    assert pixels_de_acento() == 0

    components.set_variant(botao, "primary")
    qt_app.processEvents()
    assert pixels_de_acento() > 100, "a variante mudou mas o botão não repintou"

    janela.close()


def test_a_secao_recolhivel_esconde_o_conteudo(qt_app):
    secao = components.CollapsibleSection("Mods", count=3, expanded=False)
    assert not secao.is_expanded()
    assert secao.content.isHidden()
    secao.set_expanded(True)
    assert secao.is_expanded()
    assert not secao.content.isHidden()
    assert "(3)" in secao.count.text()


def test_a_grade_de_fatos_troca_o_conteudo_sem_acumular(qt_app):
    """`set_status` é chamado a cada refresh; sem limpar, a grade cresceria."""
    grade = components.FactGrid()
    grade.set_facts([("Versão", "7"), ("Host", "joao")])
    assert grade.grid.count() == 2
    grade.set_facts([("Versão", "8")])
    assert grade.grid.count() == 1


def test_o_banner_carrega_texto_e_botao(qt_app):
    banner = components.AlertBanner(tone="warn", text="oi", action_text="Resolver")
    assert banner.label.text() == "oi"
    assert banner.button is not None
    assert banner.button.property("variant") == "primary"
    banner.set_tone("danger")
    assert banner.property("tone") == "danger"


def test_o_estado_vazio_avisa_quem_clicou(qt_app):
    vistos = []
    vazio = components.EmptyState("globe", "Nada aqui", "explicação", cta_text="Adicionar")
    vazio.triggered.connect(lambda: vistos.append(True))
    vazio.cta.click()
    assert vistos == [True]
