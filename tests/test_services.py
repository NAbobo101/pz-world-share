"""O fluxo completo: publicar, baixar noutra máquina, revezar o host, resolver conflito.

Duas pastas ``Zomboid`` distintas ligadas ao mesmo GitHub falso simulam dois
computadores. É o teste que responde à pergunta que originou o app: "o meu amigo
consegue hospedar o meu mundo?".
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pzshare.adapters.archive import ZstdTarArchiver
from pzshare.adapters.fingerprint import iter_files
from pzshare.adapters.gh_client import GitHubClient
from pzshare.adapters.gh_index import GitHubIndex
from pzshare.adapters.gh_releases import GitHubReleases
from pzshare.adapters.zomboid_paths import ZomboidFolder
from pzshare.domain.errors import LockHeldError, MissingMods
from pzshare.domain.models import Lock
from pzshare.domain.sync_decision import ConflictKind, SyncAction
from pzshare.services.session_service import SessionService
from pzshare.services.sync_service import SyncService

from .conftest import build_save
from .fake_github import FakeGitHub

REPO = "joao/world-share-servertest"
WORLD = "servertest"


class FakeLauncher:
    """Um Project Zomboid de mentira: joga uma sessão inteira em milissegundos."""

    def __init__(self, save_dir: Path, who: str, workshop_ids: set[str] | None = None) -> None:
        self.save_dir = save_dir
        self.who = who
        self.workshop_ids = (
            workshop_ids if workshop_ids is not None else {"2392709985", "1299328280"}
        )
        self.runs = 0
        self.plays = True
        """Quando False, o jogo abre e fecha sem ninguém tocar no mundo."""

    def locate_game(self) -> Path | None:
        return Path("/fake/ProjectZomboid64")

    def installed_workshop_ids(self) -> set[str]:
        return self.workshop_ids

    def run_and_wait(self, *, on_started=None) -> int:
        self.runs += 1
        if on_started:
            on_started()
        if self.plays:
            # o jogo salva chunks novos, que é como o app percebe que houve sessão.
            # O nome carrega quem jogou: duas máquinas gravando o mesmo arquivo
            # com o mesmo conteúdo esconderiam justamente o que se quer observar.
            novo = self.save_dir / "region_0" / f"map_{self.who}_{self.runs}.bin"
            novo.write_bytes(f"progresso de {self.who} na sessao {self.runs}".encode() * 20)
        return 0


def make_stack(
    hub: FakeGitHub,
    zomboid: Path,
    tmp_path: Path,
    label: str,
    *,
    world: str = WORLD,
    repo: str = REPO,
):
    """Monta o app inteiro apontando para uma pasta Zomboid e para o GitHub falso."""
    folder = ZomboidFolder(zomboid)
    token = f"token-{label}"
    hub.logins_by_token[token] = label
    client = GitHubClient(token, client=hub.client())
    index = GitHubIndex(client, repo)
    releases = GitHubReleases(client, repo)
    sync = SyncService(
        folder,
        index,
        releases,
        ZstdTarArchiver(threads=0),
        work_dir=tmp_path / f"trabalho-{label}",
    )
    launcher = FakeLauncher(folder.save_dir_for(world), who=label)
    return folder, sync, SessionService(sync, folder, launcher), launcher


@pytest.fixture()
def hub() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture()
def joao(hub: FakeGitHub, tmp_path: Path):
    """A máquina de quem criou o mundo."""
    zomboid = tmp_path / "pc-joao" / "Zomboid"
    build_save(zomboid)
    return make_stack(hub, zomboid, tmp_path, "joao")


@pytest.fixture()
def amigo(hub: FakeGitHub, tmp_path: Path):
    """A máquina do amigo: Zomboid instalado, mundo nenhum."""
    zomboid = tmp_path / "pc-amigo" / "Zomboid"
    zomboid.mkdir(parents=True)
    return make_stack(hub, zomboid, tmp_path, "amigo")


def tree(root: Path) -> dict[str, str]:
    """Caminho -> sha256 do conteúdo.

    Comparar por tamanho deixaria passar dois arquivos diferentes do mesmo
    tamanho — que é exatamente o que dois saves divergentes produzem.
    """
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p, _ in iter_files(root)
    }


# --------------------------------------------------------------------------- #
# Publicar e baixar — o objetivo do app
# --------------------------------------------------------------------------- #


def test_publica_a_primeira_versao(joao):
    _, sync, _, _ = joao
    manifest = sync.init(WORLD)

    assert manifest.world_version == 1
    assert manifest.server_name == WORLD
    assert manifest.workshop_items == ("2392709985", "1299328280")
    assert sync.status(WORLD).plan.action is SyncAction.IN_SYNC


def test_o_amigo_baixa_e_fica_apto_a_hospedar(joao, amigo):
    _, sync_joao, _, _ = joao
    folder_amigo, sync_amigo, _, _ = amigo

    sync_joao.init(WORLD)

    assert sync_amigo.status(WORLD).plan.action is SyncAction.PULL
    sync_amigo.pull(WORLD)

    mundo = folder_amigo.find_world(WORLD)
    assert mundo is not None
    assert mundo.is_hostable  # save + .ini no lugar
    assert mundo.workshop_items == ("2392709985", "1299328280")
    assert sync_amigo.status(WORLD).plan.action is SyncAction.IN_SYNC


def test_o_mundo_chega_inteiro_do_outro_lado(joao, amigo):
    """Byte a byte: é este teste que diz que ninguém perde progresso na troca."""
    folder_joao, sync_joao, _, _ = joao
    folder_amigo, sync_amigo, _, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)

    assert tree(folder_amigo.save_dir_for(WORLD)) == tree(folder_joao.save_dir_for(WORLD))


def test_os_tres_lugares_do_mundo_atravessam_juntos(joao, amigo):
    """Save, config e o db de contas — o db é o que preserva os logins dos jogadores."""
    folder_joao, sync_joao, _, _ = joao
    folder_amigo, sync_amigo, _, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)

    assert (folder_amigo.config_dir() / f"{WORLD}.ini").is_file()
    assert (folder_amigo.config_dir() / f"{WORLD}_SandboxVars.lua").is_file()
    assert (folder_amigo.accounts_dir() / f"{WORLD}.db").read_bytes() == (
        folder_joao.accounts_dir() / f"{WORLD}.db"
    ).read_bytes()


def test_o_repositorio_fica_pequeno_e_legivel(joao, hub: FakeGitHub):
    """O mundo vai para a release; no Git ficam só log e configs."""
    _, sync, _, _ = joao
    sync.init(WORLD)

    arquivos = sorted(path for (repo, path) in hub.files if repo == REPO)
    assert "manifest.json" in arquivos
    assert "lock.json" in arquivos
    assert "README.md" in arquivos
    assert any(p.startswith("sessions/") for p in arquivos)
    assert f"config/{WORLD}.ini" in arquivos

    total = sum(len(c) for (repo, _), c in hub.files.items() if repo == REPO)
    assert total < 100_000  # o repositório inteiro cabe em 100 KB


def test_o_readme_lista_os_mods_necessarios(joao, hub: FakeGitHub):
    _, sync, _, _ = joao
    sync.init(WORLD)

    readme = hub.files[(REPO, "README.md")].decode()
    assert "2392709985" in readme
    assert "convite do Steam muda" in readme


# --------------------------------------------------------------------------- #
# Revezamento de host — o fluxo que o app existe para automatizar
# --------------------------------------------------------------------------- #


def test_revezamento_completo_entre_dois_computadores(joao, amigo):
    folder_joao, sync_joao, sessao_joao, _ = joao
    folder_amigo, sync_amigo, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)

    # o João hospeda uma sessão
    manifest = sessao_joao.host(WORLD)
    assert manifest is not None and manifest.world_version == 2

    # o amigo pega o mundo, hospeda, e devolve
    manifest = sessao_amigo.host(WORLD)
    assert manifest is not None and manifest.world_version == 3

    # e o João recebe de volta o que o amigo jogou
    assert sync_joao.status(WORLD).plan.action is SyncAction.PULL
    sync_joao.pull(WORLD)
    assert tree(folder_joao.save_dir_for(WORLD)) == tree(folder_amigo.save_dir_for(WORLD))


def test_o_log_registra_cada_sessao(joao, amigo, hub: FakeGitHub):
    _, sync_joao, sessao_joao, _ = joao
    _, _, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)
    sessao_joao.host(WORLD)
    sessao_amigo.host(WORLD)

    sessoes = sorted(p for (repo, p) in hub.files if repo == REPO and p.startswith("sessions/"))
    assert len(sessoes) == 3  # v1 (init) + duas sessões

    import json

    ultima = json.loads(hub.files[(REPO, sessoes[-1])])
    assert ultima["world_version"] == 3
    assert ultima["parent_version"] == 2
    assert ultima["file_count"] > 0
    assert ultima["archive_bytes"] > 0


def test_sair_do_jogo_sem_jogar_nao_gera_versao(joao):
    _, sync, sessao, launcher = joao
    sync.init(WORLD)
    launcher.plays = False

    assert sessao.host(WORLD) is None
    assert sync.read_manifest()[0].world_version == 1


def test_o_lock_e_liberado_ao_fim_da_sessao(joao):
    _, sync, sessao, _ = joao
    sync.init(WORLD)
    sessao.host(WORLD)

    lock, _ = sync.read_lock()
    assert lock is None


# --------------------------------------------------------------------------- #
# O lock — a peça que impede dois hosts
# --------------------------------------------------------------------------- #


def test_o_segundo_host_e_barrado(joao, amigo):
    _, sync_joao, sessao_joao, _ = joao
    _, sync_amigo, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)

    sessao_joao.acquire(WORLD)

    with pytest.raises(LockHeldError) as erro:
        sessao_amigo.acquire(WORLD)
    assert "joao" in str(erro.value)


def test_lock_antigo_pode_ser_forcado_mas_nao_por_acidente(joao, amigo, hub: FakeGitHub):
    _, sync_joao, _, _ = joao
    _, sync_amigo, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)

    ontem = datetime.now(UTC) - timedelta(hours=20)
    velho = Lock(holder="alguem", since=ontem, world_version=1, app_version="0.1.0")
    _, sha = sync_amigo.read_lock()
    sync_amigo.index.write_json("lock.json", velho.to_json(), sha=sha, message="lock velho")

    # sem `force`, mesmo abandonado, o app não passa por cima
    with pytest.raises(LockHeldError):
        sessao_amigo.acquire(WORLD)

    sessao = sessao_amigo.acquire(WORLD, force=True)
    assert sessao.holder == "amigo"


def test_lock_recente_nao_pode_ser_forcado(joao, amigo):
    """Alguém pode estar jogando agora: `force` não é uma chave mestra."""
    _, sync_joao, _, _ = joao
    _, sync_amigo, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)

    agora = datetime.now(UTC)
    recente = Lock(holder="alguem", since=agora, world_version=1, app_version="0.1.0")
    _, sha = sync_amigo.read_lock()
    sync_amigo.index.write_json("lock.json", recente.to_json(), sha=sha, message="lock recente")

    with pytest.raises(LockHeldError):
        sessao_amigo.acquire(WORLD, force=True)


def test_sessao_interrompida_e_retomada(joao):
    """O app morreu com o mundo travado e progresso não publicado."""
    _, sync, sessao, launcher = joao
    sync.init(WORLD)

    pendurada = sessao.acquire(WORLD)
    launcher.run_and_wait()  # jogou-se, mas nada foi publicado
    del pendurada

    interrompida = sessao.find_interrupted_session(WORLD)
    assert interrompida is not None
    assert interrompida.has_unpublished_progress

    manifest = sessao.resume_interrupted(WORLD, interrompida)
    assert manifest is not None and manifest.world_version == 2
    assert sync.read_lock()[0] is None


def test_lock_de_outra_pessoa_nao_e_confundido_com_sessao_nossa(joao, hub: FakeGitHub):
    _, sync, sessao, _ = joao
    sync.init(WORLD)

    _, sha = sync.read_lock()
    outro = Lock(
        holder="outra-pessoa",
        since=datetime.now(UTC),
        world_version=1,
        app_version="0.1.0",
    )
    sync.index.write_json("lock.json", outro.to_json(), sha=sha, message="outro host")

    assert sessao.find_interrupted_session(WORLD) is None


# --------------------------------------------------------------------------- #
# Mods
# --------------------------------------------------------------------------- #


def test_hospedar_sem_os_mods_e_barrado(joao, amigo):
    """Sem os mesmos itens da Workshop, abrir o mundo apaga construções."""
    _, sync_joao, _, _ = joao
    _, sync_amigo, sessao_amigo, launcher_amigo = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)
    launcher_amigo.workshop_ids = {"2392709985"}  # falta um

    with pytest.raises(MissingMods, match="1299328280"):
        sessao_amigo.host(WORLD)

    assert launcher_amigo.runs == 0  # o jogo nem chegou a abrir
    assert sync_amigo.read_lock()[0] is None  # e o mundo não ficou travado


def test_a_checagem_de_mods_aponta_os_links(joao):
    _, sync, sessao, launcher = joao
    sync.init(WORLD)
    launcher.workshop_ids = set()

    check = sessao.check_mods(WORLD)
    assert not check.ok
    assert len(check.missing) == 2
    assert all(url.startswith("https://steamcommunity.com/") for url in check.subscribe_urls())


# --------------------------------------------------------------------------- #
# Conflito
# --------------------------------------------------------------------------- #


def test_duas_sessoes_em_paralelo_viram_conflito(joao, amigo):
    folder_joao, sync_joao, _, launcher_joao = joao
    _, sync_amigo, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)

    # o amigo publica a v2 enquanto o João joga offline por cima da v1
    sessao_amigo.host(WORLD)
    launcher_joao.run_and_wait()

    plano = sync_joao.status(WORLD).plan
    assert plano.action is SyncAction.CONFLICT
    assert plano.conflict is ConflictKind.BOTH_ADVANCED


def test_resgate_guarda_o_save_perdido_antes_de_substituir(joao, amigo, hub: FakeGitHub):
    folder_joao, sync_joao, _, launcher_joao = joao
    _, sync_amigo, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)
    sessao_amigo.host(WORLD)
    launcher_joao.run_and_wait()

    perdido = tree(folder_joao.save_dir_for(WORLD))
    sync_joao.rescue_and_pull(WORLD)

    # o mundo do grupo entrou…
    assert sync_joao.status(WORLD).plan.action is SyncAction.IN_SYNC
    assert tree(folder_joao.save_dir_for(WORLD)) != perdido

    # …e o que ele jogou sozinho ficou guardado, fora do fluxo normal
    resgates = [tag for (repo, tag) in hub.releases if repo == REPO and tag.startswith("orphan-")]
    assert resgates == ["orphan-v1-joao"]
    assert sync_joao.read_manifest()[0].release_tag == "world-v2"


def test_descartar_e_baixar_traz_a_versao_do_grupo(joao, amigo):
    folder_joao, sync_joao, _, launcher_joao = joao
    folder_amigo, sync_amigo, sessao_amigo, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)
    sessao_amigo.host(WORLD)
    launcher_joao.run_and_wait()

    sync_joao.discard_and_pull(WORLD)
    assert tree(folder_joao.save_dir_for(WORLD)) == tree(folder_amigo.save_dir_for(WORLD))


def test_save_nao_rastreado_pode_ser_adotado(joao, amigo):
    """O usuário copiou a pasta na mão antes de conhecer o app."""
    folder_joao, sync_joao, _, _ = joao
    folder_amigo, sync_amigo, _, _ = amigo

    sync_joao.init(WORLD)

    # o amigo já tinha um save com o mesmo nome, sem vínculo nenhum
    build_save(folder_amigo.base)
    plano = sync_amigo.status(WORLD).plan
    assert plano.action is SyncAction.CONFLICT
    assert plano.conflict is ConflictKind.UNTRACKED_LOCAL

    sync_amigo.adopt_local(WORLD, version=1)
    assert sync_amigo.status(WORLD).plan.action is SyncAction.IN_SYNC


# --------------------------------------------------------------------------- #
# Segurança da troca
# --------------------------------------------------------------------------- #


def test_pacote_corrompido_nao_encosta_no_mundo_existente(joao, amigo, hub: FakeGitHub):
    """A garantia central do pull: o save bom só sai depois de o novo estar conferido."""
    _, sync_joao, _, _ = joao
    folder_amigo, sync_amigo, _, _ = amigo

    sync_joao.init(WORLD)
    sync_amigo.pull(WORLD)
    intacto = tree(folder_amigo.save_dir_for(WORLD))

    # o João publica a v2 e o asset dela chega corrompido
    sync_joao.folder.save_dir_for(WORLD).joinpath("region_0", "novo.bin").write_bytes(b"x" * 99)
    sync_joao.push(WORLD)
    asset_id = hub.releases[(REPO, "world-v2")]["assets"][0]["id"]
    hub.assets[asset_id] = bytearray(hub.assets[asset_id])
    hub.assets[asset_id][20] ^= 0xFF
    hub.assets[asset_id] = bytes(hub.assets[asset_id])

    with pytest.raises(Exception, match="corrompido"):
        sync_amigo.pull(WORLD)

    assert tree(folder_amigo.save_dir_for(WORLD)) == intacto
    assert sync_amigo.folder.read_state(folder_amigo.find_world(WORLD)).base_version == 1


def test_pastas_de_trabalho_nao_aparecem_como_mundos(joao):
    folder, sync, _, _ = joao
    sync.init(WORLD)
    (folder.saves_dir / ".pzshare-retired-servertest-20260807").mkdir()

    assert [w.name for w in folder.list_worlds()] == [WORLD]


# --------------------------------------------------------------------------- #
# Mundo cujo nome tem espaço — o caso que quebrava calado
# --------------------------------------------------------------------------- #

NOME_COM_ESPACO = "eu , miguel e caio"
PASTA_COM_ESPACO = "eu_,_miguel_e_caio"
REPO_COM_ESPACO = "joao/world-share-eu-miguel-e-caio"


@pytest.fixture()
def dois_pcs_nome_com_espaco(hub: FakeGitHub, tmp_path: Path):
    """Duas máquinas e um mundo cujo nome o jogo grafa de dois jeitos."""
    zomboid_joao = tmp_path / "pc-joao" / "Zomboid"
    build_save(zomboid_joao, name=NOME_COM_ESPACO, save_dir_name=PASTA_COM_ESPACO)

    zomboid_amigo = tmp_path / "pc-amigo" / "Zomboid"
    zomboid_amigo.mkdir(parents=True)

    return (
        make_stack(
            hub, zomboid_joao, tmp_path, "joao", world=NOME_COM_ESPACO, repo=REPO_COM_ESPACO
        ),
        make_stack(
            hub, zomboid_amigo, tmp_path, "amigo", world=NOME_COM_ESPACO, repo=REPO_COM_ESPACO
        ),
    )


def test_mundo_com_espaco_no_nome_viaja_inteiro(dois_pcs_nome_com_espaco):
    """O teste que teria evitado publicar um mundo sem config, sem mods e sem contas."""
    (folder_joao, sync_joao, _, _), (folder_amigo, sync_amigo, _, _) = dois_pcs_nome_com_espaco

    manifest = sync_joao.init(NOME_COM_ESPACO)

    # O manifesto leva as duas grafias: o nome que o usuário reconhece e a
    # pasta que o jogo criou. Sem a segunda, o outro lado tem que adivinhar.
    assert manifest.server_name == NOME_COM_ESPACO
    assert manifest.save_dir_name == PASTA_COM_ESPACO
    # E os mods param de vir vazios, que era o que desarmava a trava do
    # "não hospedar sem os mods" na máquina de quem baixasse.
    assert manifest.workshop_items == ("2392709985", "1299328280")

    sync_amigo.pull(NOME_COM_ESPACO)

    # O amigo recebe a mesma pasta, não uma grafia inventada por ele.
    assert (folder_amigo.saves_dir / PASTA_COM_ESPACO).is_dir()
    assert tree(folder_amigo.saves_dir / PASTA_COM_ESPACO) == tree(
        folder_joao.saves_dir / PASTA_COM_ESPACO
    )
    # E os três lugares do mundo chegaram, com o nome do servidor.
    assert (folder_amigo.config_dir() / f"{NOME_COM_ESPACO}.ini").is_file()
    assert (folder_amigo.accounts_dir() / f"{NOME_COM_ESPACO}.db").is_file()

    mundo = folder_amigo.find_world(NOME_COM_ESPACO)
    assert mundo is not None and mundo.is_hostable


def test_o_revezamento_funciona_com_nome_com_espaco(dois_pcs_nome_com_espaco):
    """João hospeda, o amigo hospeda, João hospeda de novo — sem duplicar pasta."""
    (folder_joao, sync_joao, sessao_joao, _), (
        folder_amigo,
        sync_amigo,
        sessao_amigo,
        _,
    ) = dois_pcs_nome_com_espaco

    sync_joao.init(NOME_COM_ESPACO)
    sessao_joao.host(NOME_COM_ESPACO)
    sessao_amigo.host(NOME_COM_ESPACO)  # baixa a v2, joga, publica a v3
    sessao_joao.host(NOME_COM_ESPACO)  # baixa a v3, joga, publica a v4

    assert sync_joao.read_manifest()[0].world_version == 4

    # Uma pasta de mundo em cada máquina, não duas — nem no disco, nem na lista.
    assert [w.name for w in folder_joao.list_worlds()] == [NOME_COM_ESPACO]
    assert [w.name for w in folder_amigo.list_worlds()] == [NOME_COM_ESPACO]
    assert [p.name for p in folder_joao.saves_dir.iterdir()] == [PASTA_COM_ESPACO]
    assert [p.name for p in folder_amigo.saves_dir.iterdir()] == [PASTA_COM_ESPACO]

    # E o mundo do amigo converge para o do João assim que ele busca a v4 —
    # o progresso das três sessões numa pasta só.
    sync_amigo.pull(NOME_COM_ESPACO)
    assert tree(folder_joao.saves_dir / PASTA_COM_ESPACO) == tree(
        folder_amigo.saves_dir / PASTA_COM_ESPACO
    )


def test_manifesto_antigo_sem_a_pasta_continua_sendo_lido(dois_pcs_nome_com_espaco, hub):
    """Quem publicou antes do campo existir não pode ficar sem baixar."""
    (_, sync_joao, _, _), (folder_amigo, sync_amigo, _, _) = dois_pcs_nome_com_espaco
    sync_joao.init(NOME_COM_ESPACO)

    raw, sha = sync_joao.index.read_json("manifest.json")
    del raw["save_dir_name"]
    sync_joao.index.write_json("manifest.json", raw, sha=sha, message="manifesto antigo")

    sync_amigo.pull(NOME_COM_ESPACO)
    # Sem o campo, cai na grafia conhecida — que é o mesmo resultado.
    assert (folder_amigo.saves_dir / PASTA_COM_ESPACO).is_dir()


# --------------------------------------------------------------------------- #
# Publicar pela metade
# --------------------------------------------------------------------------- #


def test_publicar_sem_config_e_recusado(joao):
    """Sem o .ini o pacote sai só com o mapa — e isso já foi parar no GitHub."""
    folder, sync, _, _ = joao
    (folder.config_dir() / f"{WORLD}.ini").unlink()

    with pytest.raises(Exception, match="sem as regras"):
        sync.init(WORLD)


def test_hospedar_sem_config_para_antes_de_abrir_o_jogo(joao):
    """A recusa tem que vir antes do lock e antes do jogo subir."""
    folder, _, sessao, launcher = joao
    (folder.config_dir() / f"{WORLD}.ini").unlink()

    with pytest.raises(Exception, match="sem as regras"):
        sessao.host(WORLD)

    assert launcher.runs == 0
