"""Teste de fumaça da janela, rodando sem tela (``offscreen``).

Não testa aparência — testa que as três telas montam, que a lista carrega e que
os botões refletem o estado do mundo. É o suficiente para pegar o erro que mais
dói numa UI Qt: quebrar na hora de abrir, na máquina do usuário.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from pzshare.adapters.registry import WorldRegistry, parse_repo
from pzshare.app import App
from pzshare.domain.errors import PzShareError
from pzshare.domain.sync_decision import SyncAction, SyncPlan
from pzshare.ui.main_window import MainWindow

from .conftest import build_save


class TokenStoreFalso:
    def __init__(self, token: str | None = "token") -> None:
        self._token = token

    def get_token(self):
        return self._token

    def set_token(self, token):
        self._token = token

    def clear_token(self):
        self._token = None


@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def janela(qt_app, tmp_path: Path):
    zomboid = tmp_path / "Zomboid"
    build_save(zomboid)
    app = App(
        zomboid_dir=zomboid,
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
    )
    window = MainWindow(app)
    yield window
    window.close()


def test_a_janela_abre_e_lista_o_mundo_local(janela):
    pagina = janela.list_page
    assert pagina.table.rowCount() == 1
    assert pagina.table.item(0, 0).text() == "servertest"
    assert pagina.table.item(0, 1).text() == "Neste computador"
    assert "não vinculado" in pagina.table.item(0, 2).text()


def test_lista_vazia_explica_o_que_fazer(qt_app, tmp_path: Path):
    app = App(
        zomboid_dir=tmp_path / "vazio",
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
    )
    window = MainWindow(app)
    assert window.list_page.table.rowCount() == 0
    assert "botão Host" in window.list_page.hint.text()
    window.close()


def test_o_detalhe_mostra_o_selo_e_habilita_o_botao_certo(janela):
    from pzshare.services.sync_service import WorldStatus

    status = WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(SyncAction.PULL, "Outra pessoa hospedou.", 1, 2),
        manifest=None,
        lock=None,
        local=janela.app.folder.find_world("servertest"),
    )
    janela.detail_page.show_status(status, [])

    assert "Desatualizado" in janela.detail_page.badge.text()
    assert janela.detail_page.sync_button.text() == "Baixar a versão do grupo"
    assert janela.detail_page.sync_button.isEnabled()


def test_mundo_em_dia_desabilita_o_sincronizar(janela):
    from pzshare.services.sync_service import WorldStatus

    status = WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(SyncAction.IN_SYNC, "Tudo em dia na versão 3.", 3, 3),
        manifest=None,
        lock=None,
        local=janela.app.folder.find_world("servertest"),
    )
    janela.detail_page.show_status(status, [])

    assert not janela.detail_page.sync_button.isEnabled()
    assert janela.detail_page.host_button.isEnabled()


def test_o_historico_de_sessoes_vira_tabela(janela):
    from pzshare.services.sync_service import WorldStatus

    status = WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(SyncAction.IN_SYNC, "Tudo em dia.", 2, 2),
        manifest=None,
        lock=None,
        local=None,
    )
    sessoes = [
        {
            "world_version": 2,
            "host": "amigo",
            "started_at": "2026-08-07T20:12:00Z",
            "duration_s": 7200,
            "save_bytes": 812_345_678,
        }
    ]
    janela.detail_page.show_status(status, sessoes)

    assert janela.detail_page.sessions.rowCount() == 1
    assert janela.detail_page.sessions.item(0, 1).text() == "amigo"
    assert janela.detail_page.sessions.item(0, 3).text() == "2h00"
    assert "MB" in janela.detail_page.sessions.item(0, 4).text()


def test_a_tela_de_sessao_mostra_progresso(janela):
    pagina = janela.session_page
    pagina.begin("servertest")
    assert not pagina.back_button.isEnabled()

    pagina.report("Empacotando o mundo…", 0.5)
    assert pagina.bar.value() == 50

    pagina.report("Medindo…", -1.0)
    assert pagina.bar.maximum() == 0  # barra indeterminada

    pagina.end()
    assert pagina.back_button.isEnabled()


# --------------------------------------------------------------------------- #
# Registro e links
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "link",
    [
        "https://github.com/joao/world-share-servertest",
        "https://github.com/joao/world-share-servertest/",
        "https://github.com/joao/world-share-servertest.git",
        "git@github.com:joao/world-share-servertest.git",
        "joao/world-share-servertest",
    ],
)
def test_qualquer_jeito_de_colar_o_link_funciona(link):
    """As pessoas colam o endereço da barra do navegador, não o `owner/nome`."""
    assert parse_repo(link) == "joao/world-share-servertest"


def test_link_sem_sentido_da_mensagem_util():
    with pytest.raises(PzShareError, match=r"github\.com"):
        parse_repo("meu mundo do zomboid")


def test_o_registro_sobrevive_ao_fechar_o_app(tmp_path: Path):
    caminho = tmp_path / "worlds.json"
    WorldRegistry(caminho).link("servertest", "joao/world-share-servertest")

    de_novo = WorldRegistry(caminho)
    assert de_novo.repo_for("servertest") == "joao/world-share-servertest"
    assert [k.world_name for k in de_novo.all()] == ["servertest"]


def test_registro_corrompido_nao_derruba_o_app(tmp_path: Path):
    caminho = tmp_path / "worlds.json"
    caminho.write_text("{ isto nao e json")
    assert WorldRegistry(caminho).all() == []
