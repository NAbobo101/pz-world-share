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
# Descoberta: nome com espaço e cache do cliente
# --------------------------------------------------------------------------- #
#
# Este bloco é a transcrição de uma pasta Zomboid de verdade. O mundo se chamava
# "eu , miguel e caio" e aparecia na tela como cinco mundos: o .ini, a pasta do
# save (que o jogo grafa com underscore), a cópia do lado cliente, e o mesmo
# para o servertest. Pior que a bagunça: como o app procurava a config pela
# grafia da pasta, não achava nada, e publicava o mundo sem regras, sem mods e
# sem o db das contas — em silêncio.

NOME = "eu , miguel e caio"
PASTA = "eu_,_miguel_e_caio"


def _zomboid_como_o_jogo_grava(root: Path) -> Path:
    """Monta a pasta exatamente como o Project Zomboid deixa no disco."""
    save = root / "Saves" / "Multiplayer" / PASTA
    save.mkdir(parents=True)
    (save / "map_0_0.bin").write_bytes(b"mundo")
    (save / "players.db").write_bytes(b"SQLite format 3\x00")

    # A pasta do lado cliente, criada ao entrar no próprio servidor.
    cache = root / "Saves" / "Multiplayer" / f"{PASTA}_player"
    cache.mkdir(parents=True)
    (cache / "serverid.dat").write_bytes(b"\x00\x92\x05\xf2")
    (cache / "map_symbols.bin").write_bytes(b"marcas do jogador")

    server = root / "Server"
    server.mkdir(parents=True)
    (server / f"{NOME}.ini").write_text(
        "WorkshopItems=2392709985;1299328280\nMods=Brita\n", encoding="utf-8"
    )
    (server / f"{NOME}_SandboxVars.lua").write_text("SandboxVars = {}\n", encoding="utf-8")

    db = root / "db"
    db.mkdir(parents=True)
    (db / f"{NOME}.db").write_bytes(b"SQLite format 3\x00")
    return root


def test_o_mundo_com_espaco_no_nome_e_um_so(tmp_path: Path):
    """O jogo grafa a pasta com underscore e o .ini com espaço. É o mesmo mundo."""
    folder = ZomboidFolder(_zomboid_como_o_jogo_grava(tmp_path / "Zomboid"))
    worlds = folder.list_worlds()

    assert [w.name for w in worlds] == [NOME]
    assert worlds[0].save_dir.name == PASTA


def test_a_config_e_o_db_sao_encontrados_apesar_da_grafia(tmp_path: Path):
    """O que fazia o pacote sair pela metade sem ninguém perceber."""
    folder = ZomboidFolder(_zomboid_como_o_jogo_grava(tmp_path / "Zomboid"))
    world = folder.list_worlds()[0]

    assert world.ini_path is not None
    assert world.accounts_db_path is not None
    assert world.is_hostable
    # E, o mais importante, a lista de mods deixa de vir vazia — era ela que
    # fazia a trava do "não hospedar sem os mods" passar batido.
    assert world.workshop_items == ("2392709985", "1299328280")
    assert len(world.config_files()) == 2


def test_a_pasta_do_lado_cliente_nao_e_um_mundo(tmp_path: Path):
    folder = ZomboidFolder(_zomboid_como_o_jogo_grava(tmp_path / "Zomboid"))
    assert [w.name for w in folder.list_worlds()] == [NOME]


def test_o_cache_e_reconhecido_pelo_conteudo_nao_pelo_sufixo(tmp_path: Path):
    """Quem entra num servidor alheio recebe ``<serverid>_<nome>_player``.

    E nada impede alguém de batizar o mundo de ``base_player``. Por isso a
    regra olha o ``serverid.dat``, não o fim do nome.
    """
    root = tmp_path / "Zomboid"
    saves = root / "Saves" / "Multiplayer"

    estranho = saves / "76561198_eu_,_miguel_e_caio_player"
    estranho.mkdir(parents=True)
    (estranho / "serverid.dat").write_bytes(b"\x01\x02\x03\x04")

    legitimo = saves / "base_player"
    legitimo.mkdir(parents=True)
    (legitimo / "players.db").write_bytes(b"SQLite format 3\x00")

    assert [w.name for w in ZomboidFolder(root).list_worlds()] == ["base_player"]


def test_o_mundo_e_achado_pelos_dois_nomes(tmp_path: Path):
    """O ``state.json`` antigo guardou a grafia da pasta; o registro, a do .ini."""
    folder = ZomboidFolder(_zomboid_como_o_jogo_grava(tmp_path / "Zomboid"))

    pelo_servidor = folder.find_world(NOME)
    pela_pasta = folder.find_world(PASTA)

    assert pelo_servidor is not None and pela_pasta is not None
    assert pelo_servidor.name == pela_pasta.name == NOME
    assert pelo_servidor.save_dir == pela_pasta.save_dir


def test_save_sem_config_continua_aparecendo(tmp_path: Path):
    """Quem apagou o .ini sem apagar o mundo não pode ver o mundo sumir."""
    root = tmp_path / "Zomboid"
    orfao = root / "Saves" / "Multiplayer" / "orfao"
    orfao.mkdir(parents=True)
    (orfao / "map_0_0.bin").write_bytes(b"x")

    worlds = ZomboidFolder(root).list_worlds()
    assert [w.name for w in worlds] == ["orfao"]
    assert worlds[0].save_present
    assert not worlds[0].is_hostable  # sem .ini, não dá para hospedar


def test_onde_instalar_um_mundo_que_ainda_nao_existe(tmp_path: Path):
    """Baixar um mundo com espaço no nome tem que criar a pasta com underscore."""
    folder = ZomboidFolder(tmp_path / "Zomboid")
    assert folder.save_dir_for(NOME).name == PASTA
    # E o manifesto de quem publicou manda mais que o palpite.
    assert folder.save_dir_for(NOME, dir_name="grafia_do_outro").name == "grafia_do_outro"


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
