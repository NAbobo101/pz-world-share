"""O layout do pacote e do repositório, num lugar só.

Um mundo de Project Zomboid não é uma pasta — são três lugares distintos na
pasta ``Zomboid`` do usuário, e o pacote precisa carregar os três para que o
próximo host receba o mundo inteiro::

    Zomboid/Saves/Multiplayer/<nome>/   ->  save/
    Zomboid/Server/<nome>*.ini|.lua     ->  config/
    Zomboid/db/<nome>.db                ->  db/

Os arquivos de ``config/`` também são copiados soltos para dentro do
repositório. É redundante de propósito: no pacote eles servem para restaurar,
no repositório servem para alguém abrir no navegador e ver quais mods o mundo
exige sem baixar 2 GB.
"""

from __future__ import annotations

# Prefixos dentro do pacote .tar.zst
SAVE_PREFIX = "save"
CONFIG_PREFIX = "config"
ACCOUNTS_PREFIX = "db"

# Caminhos dentro do repositório de log
MANIFEST_PATH = "manifest.json"
LOCK_PATH = "lock.json"
SESSIONS_DIR = "sessions"
CONFIG_DIR = "config"
README_PATH = "README.md"

ARCHIVE_SUFFIX = ".tar.zst"


def archive_base_name(version: int) -> str:
    """``world-v12.tar.zst`` — os volumes viram ``…part00``, ``…part01``."""
    return f"world-v{version}{ARCHIVE_SUFFIX}"


def repo_name_for(world_name: str) -> str:
    """Nome de repositório sugerido para um mundo.

    O nome do mundo é intocável (``players.db`` amarra personagens a ele), mas o
    nome do *repositório* pode ser higienizado à vontade.
    """
    safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_") else "-" for c in world_name)
    safe = "-".join(filter(None, safe.split("-"))) or "mundo"
    return f"world-share-{safe}"
