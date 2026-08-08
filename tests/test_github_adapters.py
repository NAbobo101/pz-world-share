"""Índice e releases contra um GitHub falso.

O teste que mais importa aqui é o do compare-and-swap: é ele que garante que
dois amigos apertando "Hospedar" no mesmo minuto não acabam com dois mundos
divergentes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pzshare.adapters.gh_client import GitHubClient, GitHubError
from pzshare.adapters.gh_index import GitHubIndex
from pzshare.adapters.gh_releases import GitHubReleases
from pzshare.domain.errors import AuthError, RemoteConflict

from .fake_github import FakeGitHub

REPO = "joao/world-share-servertest"


@pytest.fixture()
def hub() -> FakeGitHub:
    fake = FakeGitHub()
    fake.repos[REPO] = {"full_name": REPO, "private": True, "default_branch": "main"}
    return fake


@pytest.fixture()
def index(hub: FakeGitHub) -> GitHubIndex:
    return GitHubIndex(GitHubClient("token-de-teste", client=hub.client()), REPO)


@pytest.fixture()
def releases(hub: FakeGitHub) -> GitHubReleases:
    return GitHubReleases(GitHubClient("token-de-teste", client=hub.client()), REPO)


# --------------------------------------------------------------------------- #
# Índice
# --------------------------------------------------------------------------- #


def test_arquivo_ausente_devolve_none(index: GitHubIndex):
    conteudo, sha = index.read_json("manifest.json")
    assert conteudo is None and sha is None


def test_grava_e_le_de_volta(index: GitHubIndex):
    sha = index.write_json("manifest.json", {"world_version": 1}, sha=None, message="primeiro")
    conteudo, lido = index.read_json("manifest.json")

    assert conteudo == {"world_version": 1}
    assert lido == sha


def test_atualizacao_com_o_sha_certo_passa(index: GitHubIndex):
    sha = index.write_json("manifest.json", {"world_version": 1}, sha=None, message="v1")
    index.write_json("manifest.json", {"world_version": 2}, sha=sha, message="v2")

    conteudo, _ = index.read_json("manifest.json")
    assert conteudo == {"world_version": 2}


def test_atualizacao_com_sha_velho_e_recusada(index: GitHubIndex):
    """O caso central: alguém escreveu entre a sua leitura e a sua escrita."""
    sha_antigo = index.write_json("manifest.json", {"v": 1}, sha=None, message="v1")
    index.write_json("manifest.json", {"v": 2}, sha=sha_antigo, message="v2")

    with pytest.raises(RemoteConflict):
        index.write_json("manifest.json", {"v": 99}, sha=sha_antigo, message="atrasado")

    conteudo, _ = index.read_json("manifest.json")
    assert conteudo == {"v": 2}  # a escrita atrasada não passou por cima


def test_dois_hosts_disputando_o_lock_so_um_ganha(hub: FakeGitHub):
    """Duas instâncias leem o lock livre ao mesmo tempo e as duas tentam pegá-lo."""
    joao = GitHubIndex(GitHubClient("t", client=hub.client()), REPO)
    amigo = GitHubIndex(GitHubClient("t", client=hub.client()), REPO)

    joao.write_json("lock.json", {"holder": None}, sha=None, message="lock livre")

    _, sha_do_joao = joao.read_json("lock.json")
    _, sha_do_amigo = amigo.read_json("lock.json")
    assert sha_do_joao == sha_do_amigo  # leram o mesmo estado

    joao.claim("lock.json", {"holder": "joao"}, sha=sha_do_joao, message="joao hospeda")

    with pytest.raises(RemoteConflict, match="mesmo instante"):
        amigo.claim("lock.json", {"holder": "amigo"}, sha=sha_do_amigo, message="amigo hospeda")

    conteudo, _ = joao.read_json("lock.json")
    assert conteudo == {"holder": "joao"}


def test_criar_arquivo_que_ja_existe_e_recusado(index: GitHubIndex):
    index.write_json("lock.json", {"holder": None}, sha=None, message="cria")
    with pytest.raises(RemoteConflict):
        index.write_json("lock.json", {"holder": "outro"}, sha=None, message="cria de novo")


def test_lista_o_diretorio_de_sessoes(index: GitHubIndex):
    for nome in ("0002-b.json", "0001-a.json"):
        index.write_json(f"sessions/{nome}", {}, sha=None, message="log")

    assert index.list_dir("sessions") == ["0001-a.json", "0002-b.json"]


def test_diretorio_vazio_devolve_lista_vazia(index: GitHubIndex):
    assert index.list_dir("sessions") == []


def test_json_invalido_no_repositorio_nao_derruba_o_app(index: GitHubIndex):
    index.write_bytes("manifest.json", b"{isto nao e json", sha=None, message="lixo")
    conteudo, sha = index.read_json("manifest.json")
    assert conteudo is None
    assert sha is not None  # dá para sobrescrever


def test_cria_o_repositorio_quando_nao_existe(hub: FakeGitHub):
    index = GitHubIndex(GitHubClient("t", client=hub.client()), "joao/world-share-novo")
    assert not index.repo_exists()

    assert index.ensure_repo("world-share-novo", private=True) == "joao/world-share-novo"
    assert index.repo_exists()


def test_repositorio_existente_nao_e_recriado(index: GitHubIndex, hub: FakeGitHub):
    assert index.ensure_repo("world-share-servertest", private=True) == REPO
    assert len(hub.repos) == 1


def test_descobre_o_usuario_logado(index: GitHubIndex):
    assert index.current_user() == "joao"


def test_token_vazio_e_recusado_na_hora(hub: FakeGitHub):
    with pytest.raises(AuthError):
        GitHubClient("", client=hub.client())


def test_arquivo_grande_demais_no_indice_e_denunciado(index: GitHubIndex, hub: FakeGitHub):
    """Acima de 1 MB a Contents API devolve `content` vazio com `size` real.

    Silenciosamente lido como "arquivo vazio", isso viraria um manifesto perdido.
    Melhor falhar alto.
    """
    hub.oversized_files.add((REPO, "manifest.json"))
    hub.put_file(REPO, "manifest.json", b'{"world_version": 3}')

    with pytest.raises(GitHubError, match="1 MB"):
        index.read_json("manifest.json")


# --------------------------------------------------------------------------- #
# Releases
# --------------------------------------------------------------------------- #


def test_cria_a_release_e_e_idempotente(releases: GitHubReleases):
    primeiro = releases.create_release("world-v1", "Mundo v1", "primeira publicação")
    segundo = releases.create_release("world-v1", "Mundo v1", "de novo")
    assert primeiro == segundo


def test_sobe_e_baixa_um_volume(releases: GitHubReleases, tmp_path: Path):
    releases.create_release("world-v1", "Mundo v1", "")
    origem = tmp_path / "world-v1.tar.zst.part00"
    origem.write_bytes(b"conteudo do mundo" * 1000)

    releases.upload_part("world-v1", origem)
    assert releases.uploaded_parts("world-v1") == {"world-v1.tar.zst.part00": origem.stat().st_size}

    destino = tmp_path / "baixado" / origem.name
    releases.download_part("world-v1", origem.name, destino)
    assert destino.read_bytes() == origem.read_bytes()


def test_volume_ja_enviado_e_pulado(releases: GitHubReleases, hub: FakeGitHub, tmp_path: Path):
    """Retomar uma publicação não pode reenviar gigabytes que já subiram."""
    releases.create_release("world-v1", "Mundo v1", "")
    origem = tmp_path / "world-v1.tar.zst.part00"
    origem.write_bytes(b"x" * 5000)

    releases.upload_part("world-v1", origem)
    chamadas = hub.upload_calls
    releases.upload_part("world-v1", origem)

    assert hub.upload_calls == chamadas  # nem tentou


def test_volume_truncado_no_servidor_e_reenviado(
    releases: GitHubReleases, hub: FakeGitHub, tmp_path: Path
):
    """Upload que morreu no meio deixa um asset menor; ele tem que ser refeito."""
    releases.create_release("world-v1", "Mundo v1", "")
    origem = tmp_path / "world-v1.tar.zst.part00"
    origem.write_bytes(b"x" * 5000)

    release = hub.releases[(REPO, "world-v1")]
    asset_id = 999
    hub.assets[asset_id] = b"x" * 100
    release["assets"].append({"id": asset_id, "name": origem.name, "size": 100})

    releases.upload_part("world-v1", origem)
    assert releases.uploaded_parts("world-v1") == {origem.name: 5000}


def test_upload_sobrevive_a_um_502(releases: GitHubReleases, hub: FakeGitHub, tmp_path: Path):
    """Uma queda no meio do upload não pode virar um asset vazio na retentativa."""
    releases.create_release("world-v1", "Mundo v1", "")
    origem = tmp_path / "world-v1.tar.zst.part00"
    dados = b"pedaco" * 10_000
    origem.write_bytes(dados)

    hub.fail_next_uploads = 1
    releases.upload_part("world-v1", origem)

    assert hub.upload_calls == 2  # tentou de novo, não desistiu
    assert releases.uploaded_parts("world-v1") == {origem.name: len(dados)}
    destino = tmp_path / "de-volta"
    releases.download_part("world-v1", origem.name, destino / origem.name)
    assert (destino / origem.name).read_bytes() == dados


def test_download_incompleto_nao_deixa_arquivo_pela_metade(
    releases: GitHubReleases, hub: FakeGitHub, tmp_path: Path
):
    releases.create_release("world-v1", "Mundo v1", "")
    origem = tmp_path / "world-v1.tar.zst.part00"
    origem.write_bytes(b"y" * 4000)
    releases.upload_part("world-v1", origem)

    # o servidor passa a devolver menos bytes do que anunciou
    asset_id = hub.releases[(REPO, "world-v1")]["assets"][0]["id"]
    hub.assets[asset_id] = b"y" * 10

    destino = tmp_path / "baixado" / origem.name
    with pytest.raises(Exception, match="incompleto"):
        releases.download_part("world-v1", origem.name, destino)

    assert not destino.exists()


def test_apaga_uma_publicacao_abortada(releases: GitHubReleases, hub: FakeGitHub):
    releases.create_release("world-v9", "Mundo v9", "")
    assert (REPO, "world-v9") in hub.releases

    releases.delete_release("world-v9")
    assert (REPO, "world-v9") not in hub.releases


def test_apagar_release_inexistente_nao_reclama(releases: GitHubReleases):
    releases.delete_release("world-v404")  # não levanta
