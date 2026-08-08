"""Quais mundos este computador conhece, e a que repositório cada um pertence.

O vínculo definitivo mora no ``.pzshare/state.json`` dentro do save. Este
registro existe para o momento anterior: quando alguém cola o link de um
repositório e o mundo ainda não desceu para o disco, não há save onde guardar
nada. É também o que faz o app lembrar dos mundos entre uma abertura e outra.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from ..domain.errors import PzShareError

REPO_PATTERN = re.compile(
    r"^(?:https?://github\.com/|git@github\.com:)?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$"
)


def parse_repo(link: str) -> str:
    """Aceita o que o usuário colar e devolve ``owner/nome``.

    ``https://github.com/joao/world-share-servertest``, ``joao/world-share-servertest``
    e a URL de clone dão todos no mesmo lugar — colar o endereço da barra do
    navegador é o que as pessoas vão fazer.
    """
    match = REPO_PATTERN.match(link.strip())
    if not match:
        raise PzShareError(
            f"Não reconheci '{link}' como um repositório do GitHub. "
            "Cole o endereço completo, como https://github.com/usuario/nome-do-repo"
        )
    return f"{match.group(1)}/{match.group(2)}"


def config_dir() -> Path:
    override = os.environ.get("PZSHARE_CONFIG_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "pzshare"
    return Path.home() / ".config" / "pzshare"


@dataclass(frozen=True, slots=True)
class KnownWorld:
    world_name: str
    repo: str


class WorldRegistry:
    """Um JSON pequeno com os mundos que o usuário já vinculou."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "worlds.json"

    def _load(self) -> dict[str, str]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        entries = raw.get("worlds", {})
        return {str(k): str(v) for k, v in entries.items()} if isinstance(entries, dict) else {}

    def _save(self, entries: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps({"schema": 1, "worlds": entries}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        temporary.replace(self.path)

    def all(self) -> list[KnownWorld]:
        return [KnownWorld(name, repo) for name, repo in sorted(self._load().items())]

    def repo_for(self, world_name: str) -> str | None:
        return self._load().get(world_name)

    def link(self, world_name: str, repo: str) -> None:
        entries = self._load()
        entries[world_name] = repo
        self._save(entries)

    def unlink(self, world_name: str) -> None:
        entries = self._load()
        if entries.pop(world_name, None) is not None:
            self._save(entries)
