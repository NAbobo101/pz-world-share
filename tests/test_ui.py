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


# --------------------------------------------------------------------------- #
# Login: as duas vias, as duas clicáveis
# --------------------------------------------------------------------------- #


def test_o_botao_de_criar_token_leva_a_pagina_com_a_permissao_marcada():
    """Sem o `scopes=repo` na URL, o usuário teria que achar a caixinha certa
    numa lista de trinta — que é onde a via do token deixava de ser clicável."""
    from pzshare.adapters.gh_auth import NEW_TOKEN_URL

    assert NEW_TOKEN_URL.startswith("https://github.com/settings/tokens/new")
    assert "scopes=repo" in NEW_TOKEN_URL


def test_sem_oauth_app_a_via_do_codigo_some_em_vez_de_dar_erro(janela):
    """Mostrar um erro sobre configuração que o usuário não fez não ajuda ninguém."""
    from pzshare.ui.dialogs import SignInDialog

    dialogo = SignInDialog(janela.app, janela)
    assert not dialogo.device_flow_available
    dialogo.start()

    assert dialogo._device_box.isHidden()
    assert dialogo.create_token_button.isEnabled()
    assert "token pessoal" in dialogo._separator.text()


def test_token_vazio_avisa_em_vez_de_nao_fazer_nada(janela):
    from pzshare.ui.dialogs import SignInDialog

    dialogo = SignInDialog(janela.app, janela)
    dialogo._use_token()
    assert "Cole o token" in dialogo._error.text()


# --------------------------------------------------------------------------- #
# Menu e configurações
# --------------------------------------------------------------------------- #


def test_o_menu_tem_conta_ferramentas_e_ajuda(janela):
    from PySide6.QtWidgets import QMenu

    titulos = [m.title() for m in janela.menuBar().findChildren(QMenu)]
    assert any("Conta" in t for t in titulos)
    assert any("Ferramentas" in t for t in titulos)
    assert any("juda" in t for t in titulos)


def test_o_menu_da_conta_reflete_a_sessao(janela):
    janela._refresh_account_menu("joao")
    assert "joao" in janela.account_action.text()
    assert not janela.sign_in_action.isEnabled()
    assert janela.sign_out_action.isEnabled()

    janela.app.token_store.clear_token()
    janela._refresh_account_menu()
    assert "Não conectado" in janela.account_action.text()
    assert janela.sign_in_action.isEnabled()
    assert not janela.sign_out_action.isEnabled()


def test_configuracoes_tem_botao_visivel_na_tela_de_mundos(janela):
    """Ninguém procura menu quando o jogo não é detectado."""
    assert janela.list_page.settings_button.isEnabled()
    assert "Configura" in janela.list_page.settings_button.text()


def test_a_tela_de_configuracoes_valida_a_pasta_apontada(janela, tmp_path: Path):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    dialogo.rows["zomboid_dir"].set_value(janela.app.folder.base)
    assert "servertest" in dialogo.rows["zomboid_dir"].badge.text()

    dialogo.rows["zomboid_dir"].set_value(tmp_path / "pasta-qualquer")
    assert "não parece uma pasta Zomboid" in dialogo.rows["zomboid_dir"].badge.text()


def test_a_tela_de_configuracoes_denuncia_o_jogo_ausente(janela):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    assert "não encontrado" in dialogo.rows["game_dir"].badge.text()


def test_a_tela_mostra_de_onde_vem_cada_valor(janela):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    texto = dialogo.origins.text()
    assert "Pasta Zomboid" in texto
    assert "detectado automaticamente" in texto


def test_a_tela_avisa_quando_uma_variavel_de_ambiente_manda_mais(janela, monkeypatch):
    """Salvar e não ver efeito é enlouquecedor; o aviso encerra o mistério."""
    from pzshare.ui.settings_dialog import SettingsDialog

    monkeypatch.setenv("PZSHARE_GAME_DIR", "/opt/pz")
    dialogo = SettingsDialog(janela.app, janela)
    assert "variável de ambiente" in dialogo.origins.text()
    assert "vence até ser removida" in dialogo.origins.text()


def test_o_que_a_tela_coleta_vira_configuracao(janela, tmp_path: Path):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    dialogo.rows["work_dir"].set_value(tmp_path / "disco-grande")
    coletado = dialogo.collect()

    assert coletado.work_dir == tmp_path / "disco-grande"
    assert coletado.game_dir is None  # campo vazio = detectar


def test_detectar_limpa_a_escolha(janela, tmp_path: Path):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    dialogo.rows["game_dir"].set_value(tmp_path / "algum-lugar")
    dialogo.rows["game_dir"].detect_button.click()

    assert dialogo.collect().game_dir is None


# --------------------------------------------------------------------------- #
# Sessão interrompida e desvincular
# --------------------------------------------------------------------------- #


def _status(acao, lock=None, lock_sha=None):
    from pzshare.services.sync_service import WorldStatus

    return WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(acao, "…", 1, 1),
        manifest=None,
        lock=lock,
        local=None,
        lock_sha=lock_sha,
    )


def test_o_banner_de_sessao_pendente_aparece_com_progresso_nao_publicado(janela):
    from datetime import UTC, datetime

    from pzshare.domain.models import Lock
    from pzshare.services.session_service import InterruptedSession

    lock = Lock("joao", datetime.now(UTC), 3, "0.1.0")
    interrompida = InterruptedSession(lock=lock, lock_sha="abc", local_is_dirty=True)

    janela.detail_page.show_status(_status(SyncAction.PUSH), [], interrompida)

    # `isHidden` e não `isVisible`: a janela do teste nunca é exibida, e
    # `isVisible` seria falso mesmo para um banner corretamente ligado — o que
    # faria os testes negativos passarem à toa.
    assert not janela.detail_page.resume_box.isHidden()
    assert "pendente" in janela.detail_page.resume_label.text()
    assert "ninguém do grupo consegue hospedar" in janela.detail_page.resume_label.text()


def test_sem_progresso_pendente_o_banner_nao_aparece(janela):
    from datetime import UTC, datetime

    from pzshare.domain.models import Lock
    from pzshare.services.session_service import InterruptedSession

    lock = Lock("joao", datetime.now(UTC), 3, "0.1.0")
    limpa = InterruptedSession(lock=lock, lock_sha="abc", local_is_dirty=False)

    janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [], limpa)
    assert janela.detail_page.resume_box.isHidden()


def test_sem_sessao_interrompida_o_banner_fica_escondido(janela):
    janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [], None)
    assert janela.detail_page.resume_box.isHidden()


def test_o_botao_de_desvincular_existe_na_tela_de_detalhe(janela):
    assert "Desvincular" in janela.detail_page.unlink_button.text()
