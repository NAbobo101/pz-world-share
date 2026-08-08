"""A tabela de precedência das configurações.

Cada linha desta tabela é uma resposta possível para "por que o app está
olhando na pasta errada?". Se a ordem quebrar, o usuário salva uma escolha na
tela e ela simplesmente não vale — sem nenhum erro que explique o porquê.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pzshare.adapters.settings import (
    ENV_VARS,
    FIELDS,
    LABELS,
    Settings,
    SettingsStore,
    Source,
    resolve,
    resolve_all,
)

# --------------------------------------------------------------------------- #
# Precedência
# --------------------------------------------------------------------------- #


def test_sem_nada_o_app_detecta_sozinho():
    override = resolve("zomboid_dir")
    assert override.path is None
    assert override.source is Source.DETECTED
    assert not override.is_fixed


def test_o_que_o_usuario_salvou_vence_a_deteccao():
    override = resolve("zomboid_dir", saved=Path("/discos/D/Zomboid"))
    assert override.path == Path("/discos/D/Zomboid")
    assert override.source is Source.SAVED


def test_a_variavel_de_ambiente_vence_o_que_foi_salvo(monkeypatch):
    """Forçar um valor por uma execução só não pode exigir mexer no que foi salvo."""
    monkeypatch.setenv("PZSHARE_ZOMBOID_DIR", "/tmp/depuracao")
    override = resolve("zomboid_dir", saved=Path("/discos/D/Zomboid"))
    assert override.path == Path("/tmp/depuracao")
    assert override.source is Source.ENVIRONMENT


def test_o_argumento_explicito_vence_tudo(monkeypatch):
    monkeypatch.setenv("PZSHARE_ZOMBOID_DIR", "/tmp/depuracao")
    override = resolve(
        "zomboid_dir", explicit=Path("/tmp/linha-de-comando"), saved=Path("/discos/D/Zomboid")
    )
    assert override.path == Path("/tmp/linha-de-comando")
    assert override.source is Source.EXPLICIT


@pytest.mark.parametrize("field", FIELDS)
def test_os_quatro_campos_seguem_a_mesma_regra(field, monkeypatch):
    monkeypatch.setenv(ENV_VARS[field], f"/env/{field}")
    assert resolve(field).source is Source.ENVIRONMENT
    assert resolve(field, explicit=Path("/x")).source is Source.EXPLICIT

    monkeypatch.delenv(ENV_VARS[field])
    assert resolve(field, saved=Path("/y")).source is Source.SAVED
    assert resolve(field).source is Source.DETECTED


def test_o_til_e_expandido():
    override = resolve("zomboid_dir", saved=Path("~/Zomboid"))
    assert override.path is not None
    assert "~" not in str(override.path)


def test_resolve_all_cobre_os_quatro_campos():
    settings = Settings(zomboid_dir=Path("/a"), work_dir=Path("/b"))
    tabela = resolve_all(settings, explicit={"game_dir": Path("/c")})

    assert set(tabela) == set(FIELDS)
    assert tabela["zomboid_dir"].source is Source.SAVED
    assert tabela["game_dir"].source is Source.EXPLICIT
    assert tabela["work_dir"].path == Path("/b")
    assert tabela["steam_root"].source is Source.DETECTED


def test_toda_origem_tem_texto_para_o_usuario():
    """O rodapé da tela mostra isto; nenhuma pode sair como 'Source.SAVED'."""
    for origem in Source:
        assert origem.value and origem.value.islower()
    for field in FIELDS:
        assert LABELS[field]


# --------------------------------------------------------------------------- #
# Persistência
# --------------------------------------------------------------------------- #


def test_ida_e_volta_do_arquivo(tmp_path: Path):
    store = SettingsStore(tmp_path / "settings.json")
    original = Settings(
        zomboid_dir=Path("/discos/D/Zomboid"),
        game_dir=Path("/discos/D/SteamLibrary/steamapps/common/ProjectZomboid"),
        steam_root=None,
        work_dir=Path("/discos/E/temp"),
    )
    store.save(original)

    lido = SettingsStore(tmp_path / "settings.json").load()
    assert lido == original


def test_arquivo_ausente_vira_configuracao_vazia(tmp_path: Path):
    lido = SettingsStore(tmp_path / "nao-existe.json").load()
    assert lido == Settings()


def test_arquivo_corrompido_nao_derruba_o_app(tmp_path: Path):
    """É justamente na tela de configurações que ele consertaria isso."""
    caminho = tmp_path / "settings.json"
    caminho.write_text("{ isto nao e json")
    assert SettingsStore(caminho).load() == Settings()


def test_arquivo_com_formato_inesperado_vira_configuracao_vazia(tmp_path: Path):
    caminho = tmp_path / "settings.json"
    caminho.write_text('["uma", "lista"]')
    assert SettingsStore(caminho).load() == Settings()


def test_campo_desconhecido_no_arquivo_e_ignorado(tmp_path: Path):
    caminho = tmp_path / "settings.json"
    caminho.write_text('{"schema": 1, "zomboid_dir": "/a", "algo_do_futuro": "x"}')
    lido = SettingsStore(caminho).load()
    assert lido.zomboid_dir == Path("/a")


def test_campo_nulo_significa_detectar(tmp_path: Path):
    caminho = tmp_path / "settings.json"
    caminho.write_text('{"schema": 1, "zomboid_dir": null}')
    assert SettingsStore(caminho).load().zomboid_dir is None


def test_with_field_devolve_uma_copia():
    original = Settings()
    novo = original.with_field("game_dir", Path("/jogo"))

    assert original.game_dir is None  # imutável
    assert novo.game_dir == Path("/jogo")


def test_with_field_recusa_campo_inventado():
    with pytest.raises(KeyError, match="não é uma configuração"):
        Settings().with_field("pasta_magica", Path("/x"))


def test_salvar_e_atomico(tmp_path: Path):
    """Grava num `.tmp` e renomeia — queda de energia não deixa JSON pela metade."""
    caminho = tmp_path / "settings.json"
    store = SettingsStore(caminho)
    store.save(Settings(zomboid_dir=Path("/a")))
    store.save(Settings(zomboid_dir=Path("/b")))

    assert SettingsStore(caminho).load().zomboid_dir == Path("/b")
    assert not (tmp_path / "settings.json.tmp").exists()
