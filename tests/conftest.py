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


def build_save(root: Path, name: str = "servertest", chunks: int = 120) -> Path:
    """Monta ``Zomboid/Saves/Multiplayer/<name>`` parecido com o de verdade.

    O real tem dezenas de milhares de ``map_*.bin`` pequenos espalhados em
    subpastas; aqui a forma é a mesma, só que em escala de teste.
    """
    save = root / "Saves" / "Multiplayer" / name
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


@pytest.fixture()
def zomboid_dir(tmp_path: Path) -> Path:
    """Uma pasta ``Zomboid`` completa com um mundo chamado ``servertest``."""
    root = tmp_path / "Zomboid"
    build_save(root)
    return root
