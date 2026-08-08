"""Um save de Project Zomboid sintético, para exercitar os adaptadores sem o jogo."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

INI_TEMPLATE = """\
# Sample server config
PublicName=Mundo dos amigos
Password=segredo123
Mods=Brita;ItemTweakerAPI
WorkshopItems=2392709985;1299328280
MaxPlayers=8
PVP=false
"""


def build_save(
    root: Path,
    name: str = "servertest",
    chunks: int = 120,
    *,
    save_dir_name: str | None = None,
) -> Path:
    """Monta ``Zomboid/Saves/Multiplayer/<pasta>`` parecido com o de verdade.

    O real tem dezenas de milhares de ``map_*.bin`` pequenos espalhados em
    subpastas; aqui a forma é a mesma, só que em escala de teste.

    ``save_dir_name`` existe porque o jogo **não** usa o nome do servidor como
    nome de pasta: ele troca espaço por underscore, e mantém o nome literal no
    ``Server/`` e no ``db/``. Passar as duas grafias reproduz um mundo cujo nome
    tem espaço, que é onde o app se perdia.
    """
    save = root / "Saves" / "Multiplayer" / (save_dir_name or name)
    save.mkdir(parents=True, exist_ok=True)
    rng = random.Random(1337)

    for index in range(chunks):
        region = save / f"region_{index % 5}"
        region.mkdir(exist_ok=True)
        (region / f"map_{index}_{index * 7}.bin").write_bytes(
            bytes(rng.randrange(256) for _ in range(64))
        )

    (save / "players.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 512)
    (save / "map_t.bin").write_bytes(b"\x01\x02\x03" * 100)

    server = root / "Server"
    server.mkdir(parents=True, exist_ok=True)
    (server / f"{name}.ini").write_text(INI_TEMPLATE, encoding="utf-8")
    (server / f"{name}_SandboxVars.lua").write_text("SandboxVars = { Zombies = 3 }\n")
    (server / f"{name}_spawnregions.lua").write_text("function SpawnRegions() end\n")

    db = root / "db"
    db.mkdir(parents=True, exist_ok=True)
    (db / f"{name}.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 256)

    return save


@pytest.fixture(autouse=True)
def isolate_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Nenhum teste enxerga (nem suja) a configuração real do usuário.

    Vale para todos: ``WorldRegistry`` e ``SettingsStore`` caem os dois em
    ``config_dir()``, então sem isto uma escolha salva na máquina de quem roda
    os testes mudaria o resultado deles.
    """
    config = tmp_path / "config"
    monkeypatch.setenv("PZSHARE_CONFIG_DIR", str(config))
    for variable in (
        "PZSHARE_ZOMBOID_DIR",
        "PZSHARE_GAME_DIR",
        "PZSHARE_STEAM_ROOT",
        "PZSHARE_WORK_DIR",
        "PZSHARE_TOKEN_FILE",
        "PZSHARE_CLIENT_ID",
    ):
        monkeypatch.delenv(variable, raising=False)
    return config


@pytest.fixture()
def zomboid_dir(tmp_path: Path) -> Path:
    """Uma pasta ``Zomboid`` completa com um mundo chamado ``servertest``."""
    root = tmp_path / "Zomboid"
    build_save(root)
    return root
