"""Descoberta de mundos, impressão digital e o ida-e-volta do empacotador."""

from __future__ import annotations

import filecmp
from pathlib import Path

import pytest

from pzshare.adapters.archive import PackSource, ZstdTarArchiver, verify_parts
from pzshare.adapters.fingerprint import fingerprint, iter_files
from pzshare.adapters.zomboid_paths import ZomboidFolder, parse_server_ini, split_list
from pzshare.domain.errors import IntegrityError

from .conftest import build_save

# --------------------------------------------------------------------------- #
# .ini
# --------------------------------------------------------------------------- #


def test_le_o_ini_que_nao_e_um_ini_de_verdade(zomboid_dir: Path):
    """Sem seções, com comentários — `configparser` não daria conta."""
    values = parse_server_ini(zomboid_dir / "Server" / "servertest.ini")
    assert values["PublicName"] == "Mundo dos amigos"
    assert values["PVP"] == "false"
    assert "# Sample server config" not in values


def test_listas_do_ini_sao_separadas_por_ponto_e_virgula():
    assert split_list("2392709985;1299328280;") == ("2392709985", "1299328280")
    assert split_list("") == ()


def test_ini_ausente_nao_explode(tmp_path: Path):
    assert parse_server_ini(tmp_path / "nao-existe.ini") == {}


# --------------------------------------------------------------------------- #
# Descoberta
# --------------------------------------------------------------------------- #


def test_encontra_o_mundo_com_todos_os_arquivos(zomboid_dir: Path):
    folder = ZomboidFolder(zomboid_dir)
    worlds = folder.list_worlds()
    assert [w.name for w in worlds] == ["servertest"]

    world = worlds[0]
    assert world.save_present
    assert world.is_hostable
    assert world.workshop_items == ("2392709985", "1299328280")
    assert world.mods == ("Brita", "ItemTweakerAPI")
    assert world.accounts_db_path is not None  # db/servertest.db entra no pacote
    assert len(world.config_files()) == 3  # .ini + SandboxVars + spawnregions


def test_mundo_so_com_config_aparece_mas_nao_da_para_hospedar(tmp_path: Path):
    """Criado pelo botão Host e nunca aberto: tem .ini, não tem save."""
    root = tmp_path / "Zomboid"
    (root / "Server").mkdir(parents=True)
    (root / "Server" / "novo.ini").write_text("PublicName=novo\n")

    world = ZomboidFolder(root).find_world("novo")
    assert world is not None
    assert not world.save_present
    assert not world.is_hostable


def test_mundo_inexistente_devolve_none(zomboid_dir: Path):
    assert ZomboidFolder(zomboid_dir).find_world("nao-existe") is None


def test_pasta_zomboid_vazia_nao_quebra(tmp_path: Path):
    assert ZomboidFolder(tmp_path / "vazio").list_worlds() == []


# --------------------------------------------------------------------------- #
# Impressão digital
# --------------------------------------------------------------------------- #


def test_impressao_digital_conta_o_save_inteiro(zomboid_dir: Path):
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    marca = fingerprint(save)
    assert marca.file_count == 122  # 120 chunks + players.db + map_t.bin
    assert marca.total_bytes > 0


def test_impressao_digital_ignora_os_metadados_do_app(zomboid_dir: Path):
    """`.pzshare/` é local por definição; se contasse, todo sync marcaria 'mudou'."""
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    antes = fingerprint(save)

    (save / ".pzshare").mkdir()
    (save / ".pzshare" / "state.json").write_text("{}" * 100)

    assert fingerprint(save) == antes


def test_impressao_digital_muda_quando_se_joga(zomboid_dir: Path):
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    antes = fingerprint(save)
    (save / "region_0" / "map_999_999.bin").write_bytes(b"novo chunk")
    assert fingerprint(save).differs_from(antes)


def test_estado_de_sync_sobrevive_a_ida_e_volta(zomboid_dir: Path):
    folder = ZomboidFolder(zomboid_dir)
    world = folder.find_world("servertest")
    assert world is not None

    gravado = folder.record_sync(world, repo="joao/world-share-servertest", version=7)
    lido = folder.read_state(world)

    assert lido is not None
    assert lido.base_version == 7
    assert lido.repo == "joao/world-share-servertest"
    # O mtime é arredondado ao ser gravado, então a comparação que vale é a
    # semântica — a mesma que `decide()` usa para responder "isto mudou?".
    assert not lido.fingerprint_at_sync.differs_from(gravado.fingerprint_at_sync)


def test_estado_recem_gravado_nao_conta_como_mudanca(zomboid_dir: Path):
    """Se o arredondamento do mtime vazasse, todo sync viraria um upload à toa."""
    folder = ZomboidFolder(zomboid_dir)
    world = folder.find_world("servertest")
    assert world is not None
    folder.record_sync(world, repo="joao/world-share-servertest", version=7)

    estado = folder.read_state(world)
    assert estado is not None
    assert not folder.fingerprint(world).differs_from(estado.fingerprint_at_sync)


def test_estado_corrompido_vira_nao_rastreado(zomboid_dir: Path):
    """Preferir 'não sei' a um palpite: o app cai no caminho de conflito, que é o seguro."""
    folder = ZomboidFolder(zomboid_dir)
    world = folder.find_world("servertest")
    assert world is not None
    path = folder.state_path(world)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{lixo")

    assert folder.read_state(world) is None


# --------------------------------------------------------------------------- #
# Empacotador
# --------------------------------------------------------------------------- #


def _tree(root: Path) -> dict[str, int]:
    return {str(p.relative_to(root)): st.st_size for p, st in iter_files(root)}


def test_ida_e_volta_reconstroi_o_save_byte_a_byte(zomboid_dir: Path, tmp_path: Path):
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    archiver = ZstdTarArchiver()

    result = archiver.pack([PackSource(save, "save")], tmp_path / "pack", "world-v1.tar.zst")
    assert result.file_count == 122
    assert result.parts[0].name == "world-v1.tar.zst.part00"

    destino = tmp_path / "restaurado"
    archiver.unpack(list(result.paths), destino)

    assert _tree(destino / "save") == _tree(save)
    match, mismatch, errors = filecmp.cmpfiles(
        save, destino / "save", list(_tree(save)), shallow=False
    )
    assert not mismatch and not errors


def test_pacote_grande_e_cortado_em_volumes(zomboid_dir: Path, tmp_path: Path):
    """Com o limite reduzido, o mesmo mecanismo que atende os 2 GiB do GitHub."""
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    archiver = ZstdTarArchiver(part_size=4096)

    result = archiver.pack([PackSource(save, "save")], tmp_path / "pack", "world-v1.tar.zst")

    assert len(result.parts) > 1
    assert [p.name for p in result.parts] == [
        f"world-v1.tar.zst.part{i:02d}" for i in range(len(result.parts))
    ]
    # todos cheios menos o último
    assert all(p.size == 4096 for p in result.parts[:-1])
    assert 0 < result.parts[-1].size <= 4096

    destino = tmp_path / "restaurado"
    archiver.unpack(list(result.paths), destino)
    assert _tree(destino / "save") == _tree(save)


def test_verificacao_aprova_um_pacote_intacto(zomboid_dir: Path, tmp_path: Path):
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    result = ZstdTarArchiver(part_size=4096).pack(
        [PackSource(save, "save")], tmp_path / "pack", "world-v1.tar.zst"
    )
    verify_parts(list(result.paths), result.parts)  # não levanta


def test_verificacao_pega_volume_corrompido(zomboid_dir: Path, tmp_path: Path):
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    result = ZstdTarArchiver(part_size=4096).pack(
        [PackSource(save, "save")], tmp_path / "pack", "world-v1.tar.zst"
    )

    alvo = result.paths[0]
    dados = bytearray(alvo.read_bytes())
    dados[10] ^= 0xFF  # um bit trocado, mesmo tamanho
    alvo.write_bytes(bytes(dados))

    with pytest.raises(IntegrityError, match="corrompido"):
        verify_parts(list(result.paths), result.parts)


def test_verificacao_pega_download_truncado(zomboid_dir: Path, tmp_path: Path):
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    result = ZstdTarArchiver(part_size=4096).pack(
        [PackSource(save, "save")], tmp_path / "pack", "world-v1.tar.zst"
    )

    alvo = result.paths[0]
    alvo.write_bytes(alvo.read_bytes()[:100])

    with pytest.raises(IntegrityError, match="bytes"):
        verify_parts(list(result.paths), result.parts)


def test_verificacao_pega_volume_faltando(zomboid_dir: Path, tmp_path: Path):
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    result = ZstdTarArchiver(part_size=4096).pack(
        [PackSource(save, "save")], tmp_path / "pack", "world-v1.tar.zst"
    )

    with pytest.raises(IntegrityError, match="Falta o volume"):
        verify_parts(list(result.paths)[:-1], result.parts)


def test_dois_pacotes_do_mesmo_save_sao_identicos(zomboid_dir: Path, tmp_path: Path):
    """A ordem de varredura é estável, então o sha256 vira um identificador do conteúdo."""
    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    archiver = ZstdTarArchiver()

    um = archiver.pack([PackSource(save, "save")], tmp_path / "a", "world-v1.tar.zst")
    dois = archiver.pack([PackSource(save, "save")], tmp_path / "b", "world-v1.tar.zst")

    assert um.archive_sha256 == dois.archive_sha256


def test_pacote_nao_carrega_dono_nem_permissao_da_maquina_de_origem(
    zomboid_dir: Path, tmp_path: Path
):
    """O pacote atravessa Windows e Linux; uid do host de origem não significa nada lá."""
    import tarfile

    import zstandard

    save = zomboid_dir / "Saves" / "Multiplayer" / "servertest"
    result = ZstdTarArchiver().pack(
        [PackSource(save, "save")], tmp_path / "pack", "world-v1.tar.zst"
    )

    with (
        result.paths[0].open("rb") as raw,
        zstandard.ZstdDecompressor().stream_reader(raw) as stream,
        tarfile.open(mode="r|", fileobj=stream) as tar,
    ):
        membros = [tar.next() for _ in range(5)]

    for membro in membros:
        assert membro is not None
        assert membro.uid == 0 and membro.gid == 0
        assert membro.uname == "" and membro.gname == ""
        assert not membro.name.startswith("/") and ".." not in membro.name


def test_save_vazio_gera_pacote_valido(tmp_path: Path):
    vazio = tmp_path / "vazio"
    vazio.mkdir()
    archiver = ZstdTarArchiver()

    result = archiver.pack([PackSource(vazio, "save")], tmp_path / "pack", "world-v1.tar.zst")
    assert result.file_count == 0

    destino = tmp_path / "restaurado"
    archiver.unpack(list(result.paths), destino)
    assert _tree(destino) == {}  # nem o prefixo save/ é criado


def test_pacote_grande_o_bastante_para_varios_volumes_reais(tmp_path: Path):
    """Um save com mais conteúdo, para o corte cair no meio de um arquivo."""
    root = tmp_path / "Zomboid"
    save = build_save(root, chunks=800)
    archiver = ZstdTarArchiver(part_size=8192)

    result = archiver.pack([PackSource(save, "save")], tmp_path / "pack", "world-v3.tar.zst")
    assert len(result.parts) >= 2
    verify_parts(list(result.paths), result.parts)

    destino = tmp_path / "restaurado"
    archiver.unpack(list(result.paths), destino)
    assert _tree(destino / "save") == _tree(save)
