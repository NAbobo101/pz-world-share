"""A raiz de composição: configurações aplicadas, login memoizado, desvincular.

O teste mais importante daqui é o do desvincular, porque o vínculo mora em
**dois** lugares e limpar só um deixa o app num estado que o usuário não
consegue explicar nem desfazer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pzshare.adapters.gh_client import GitHubClient
from pzshare.adapters.registry import WorldRegistry
from pzshare.adapters.settings import Settings, SettingsStore, Source
from pzshare.app import App

from .conftest import build_save
from .fake_github import FakeGitHub

WORLD = "servertest"


class TokenStoreFalso:
    def __init__(self, token: str | None = "token-joao") -> None:
        self._token = token

    def get_token(self):
        return self._token

    def set_token(self, token):
        self._token = token

    def clear_token(self):
        self._token = None


@pytest.fixture()
def hub(monkeypatch) -> FakeGitHub:
    fake = FakeGitHub()
    fake.logins_by_token["token-joao"] = "joao"
    original = GitHubClient.__init__

    def com_transporte_falso(self, token, *, client=None):
        original(self, token, client=client or fake.client())

    monkeypatch.setattr(GitHubClient, "__init__", com_transporte_falso)
    return fake


@pytest.fixture()
def app(tmp_path: Path) -> App:
    build_save(tmp_path / "Zomboid")
    return App(
        zomboid_dir=tmp_path / "Zomboid",
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
        settings_store=SettingsStore(tmp_path / "settings.json"),
    )


# --------------------------------------------------------------------------- #
# Configurações
# --------------------------------------------------------------------------- #


def test_o_argumento_explicito_aparece_na_tabela_de_origens(app: App, tmp_path: Path):
    assert app.folder.base == tmp_path / "Zomboid"
    assert app.overrides["zomboid_dir"].source is Source.EXPLICIT


def test_salvar_configuracoes_troca_a_pasta_na_hora(tmp_path: Path):
    """Sem isto o usuário teria que reabrir o app para a escolha valer."""
    outra = tmp_path / "outro-disco" / "Zomboid"
    build_save(outra)
    app = App(
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
        settings_store=SettingsStore(tmp_path / "settings.json"),
    )
    assert app.list_worlds() == []

    app.apply_settings(Settings(zomboid_dir=outra))

    assert app.folder.base == outra
    assert [e.name for e in app.list_worlds()] == [WORLD]
    assert app.overrides["zomboid_dir"].source is Source.SAVED


def test_registro_com_a_grafia_antiga_nao_duplica_o_mundo(tmp_path: Path):
    """O registro guardou ``eu_,_x`` e o mundo se chama ``eu , x``. É um só.

    Assim gravavam as versões anteriores, que usavam o nome da pasta do save
    como se fosse o do servidor. Sem reconciliar, o mundo aparecia duas vezes —
    uma delas como "só na nuvem", sem nunca ter ido para nuvem nenhuma.
    """
    nome, pasta = "eu , miguel e caio", "eu_,_miguel_e_caio"
    zomboid = tmp_path / "Zomboid"
    build_save(zomboid, name=nome, save_dir_name=pasta)

    registry = WorldRegistry(tmp_path / "worlds.json")
    registry.link(pasta, "joao/world-share-antigo")

    app = App(
        zomboid_dir=zomboid,
        registry=registry,
        token_store=TokenStoreFalso(),
        settings_store=SettingsStore(tmp_path / "settings.json"),
    )

    entradas = app.list_worlds()
    assert [e.name for e in entradas] == [nome]
    assert entradas[0].local is not None and entradas[0].local.save_present
    assert entradas[0].repo == "joao/world-share-antigo"


def test_mundo_vinculado_sem_copia_local_continua_na_lista(tmp_path: Path):
    """O contrário: um vínculo que não corresponde a nada no disco tem que aparecer."""
    zomboid = tmp_path / "Zomboid"
    build_save(zomboid)

    registry = WorldRegistry(tmp_path / "worlds.json")
    registry.link("mundo-do-amigo", "amigo/world-share-mundo-do-amigo")

    app = App(
        zomboid_dir=zomboid,
        registry=registry,
        token_store=TokenStoreFalso(),
        settings_store=SettingsStore(tmp_path / "settings.json"),
    )

    entradas = {e.name: e for e in app.list_worlds()}
    assert set(entradas) == {WORLD, "mundo-do-amigo"}
    assert entradas["mundo-do-amigo"].local is None


def test_a_escolha_sobrevive_a_fechar_o_app(tmp_path: Path):
    outra = tmp_path / "outro-disco" / "Zomboid"
    build_save(outra)
    caminho = tmp_path / "settings.json"

    primeira = App(
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
        settings_store=SettingsStore(caminho),
    )
    primeira.apply_settings(Settings(zomboid_dir=outra))

    segunda = App(
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
        settings_store=SettingsStore(caminho),
    )
    assert segunda.folder.base == outra


def test_work_dir_configurado_chega_ao_empacotador(app: App, hub, tmp_path: Path):
    """`SyncService` já aceitava `work_dir`; ninguém preenchia."""
    trabalho = tmp_path / "disco-grande"
    app.apply_settings(Settings(zomboid_dir=app.folder.base, work_dir=trabalho))

    assert app.work_dir == trabalho
    assert app.sync_for(WORLD).work_dir == trabalho


def test_sem_work_dir_o_empacotador_decide_sozinho(app: App, hub):
    """`None` faz o pacote nascer ao lado do save — renomear em vez de copiar."""
    assert app.work_dir is None
    assert app.sync_for(WORLD).work_dir is None


def test_steam_root_configurado_chega_ao_launcher(app: App, tmp_path: Path):
    steam = tmp_path / "steam"
    (steam / "steamapps").mkdir(parents=True)
    app.apply_settings(Settings(zomboid_dir=app.folder.base, steam_root=steam))

    assert app.launcher.steam_root() == steam


# --------------------------------------------------------------------------- #
# Login memoizado
# --------------------------------------------------------------------------- #


def test_o_login_e_consultado_uma_vez_so(app: App, hub: FakeGitHub):
    """A janela pergunta isto em cliques de botão; cada pergunta era uma pausa."""
    chamadas = []
    original = hub.handle

    def contando(request):
        if request.url.path == "/user":
            chamadas.append(1)
        return original(request)

    hub.handle = contando
    app._client = None

    assert app.current_user() == "joao"
    for _ in range(5):
        app.current_user()

    assert len(chamadas) == 1


def test_sair_da_conta_esquece_o_login(app: App, hub: FakeGitHub):
    assert app.current_user() == "joao"
    app.sign_out()

    assert not app.is_signed_in
    assert app.current_user() is None


# --------------------------------------------------------------------------- #
# Desvincular
# --------------------------------------------------------------------------- #


def test_desvincular_limpa_os_dois_lugares(app: App, hub: FakeGitHub):
    """O vínculo mora no registro E dentro do save — limpar um só não resolve."""
    sync = app.sync_for(WORLD)
    sync.init(WORLD)
    app.remember_after_publish(WORLD, sync)

    mundo = app.folder.find_world(WORLD)
    assert app.registry.repo_for(WORLD) is not None
    assert app.folder.read_state(mundo) is not None

    app.unlink_world(WORLD)

    assert app.registry.repo_for(WORLD) is None
    assert app.folder.read_state(mundo) is None
    assert app._repo_for(WORLD) is None


def test_desvincular_nao_apaga_o_save_nem_as_configuracoes(app: App, hub: FakeGitHub):
    sync = app.sync_for(WORLD)
    sync.init(WORLD)
    app.remember_after_publish(WORLD, sync)

    antes = len(list(app.folder.save_dir_for(WORLD).rglob("*")))
    app.unlink_world(WORLD)

    mundo = app.folder.find_world(WORLD)
    assert mundo is not None and mundo.save_present
    assert mundo.ini_path is not None
    # o `.pzshare/` some inteiro; o resto do save fica intacto
    assert len(list(app.folder.save_dir_for(WORLD).rglob("*"))) == antes - 2


def test_desvincular_nao_apaga_o_repositorio(app: App, hub: FakeGitHub):
    sync = app.sync_for(WORLD)
    sync.init(WORLD)
    repo = sync.index.repo
    app.remember_after_publish(WORLD, sync)

    app.unlink_world(WORLD)

    assert (repo, "manifest.json") in hub.files
    assert (repo, "world-v1") in list(hub.releases)


def test_desvincular_mundo_que_so_existe_na_nuvem_nao_quebra(app: App):
    app.registry.link("fazenda-do-ze", "amigo/world-share-fazenda")
    app.unlink_world("fazenda-do-ze")
    assert app.registry.repo_for("fazenda-do-ze") is None


def test_o_vinculo_dentro_do_save_vence_o_registro(app: App, hub: FakeGitHub):
    """Ele viaja junto com o mundo; o registro é só deste computador."""
    sync = app.sync_for(WORLD)
    sync.init(WORLD)
    app.registry.link(WORLD, "outro/repositorio-errado")

    assert app._repo_for(WORLD) == sync.index.repo
