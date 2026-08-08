"""A pasta ``Zomboid`` do usuário: onde ela fica, que mundos há nela, o que o .ini diz.

Layout que interessa (idêntico no Windows e no Linux, mudando só a raiz)::

    Zomboid/
    ├─ Saves/Multiplayer/<nome>/          o mundo: map_*.bin, players.db, …
    ├─ Server/<nome>.ini                  config: mods, senha, nome público
    │  ├─ <nome>_SandboxVars.lua          regras de jogo
    │  ├─ <nome>_spawnregions.lua
    │  └─ <nome>_spawnpoints.lua
    └─ db/<nome>.db                       contas dos jogadores

O ``db/<nome>.db`` **entra** no pacote. Os guias de migração para servidor
dedicado mandam deixá-lo de fora porque lá a autenticação é outra, mas aqui os
dois lados são hosts pelo próprio jogo — levar o arquivo é o que preserva os
logins de todo mundo.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from ..domain.models import Fingerprint, LocalState, LocalWorld
from .fingerprint import STATE_DIR_NAME, fingerprint

STATE_FILE = "state.json"


def default_zomboid_dir() -> Path:
    """A pasta ``Zomboid`` padrão da plataforma.

    No Windows fica em ``%USERPROFILE%\\Zomboid`` — na raiz do perfil, **não**
    em Documentos, que é o palpite errado mais comum.
    """
    override = os.environ.get("PZSHARE_ZOMBOID_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        profile = os.environ.get("USERPROFILE")
        if profile:
            return Path(profile) / "Zomboid"
    return Path.home() / "Zomboid"


def parse_server_ini(path: Path) -> dict[str, str]:
    """Lê o ``servertest.ini``.

    Não é um INI de verdade: não tem seções, então ``configparser`` engasga.
    São linhas ``chave=valor``, comentários com ``#``, e listas separadas por
    ponto e vírgula.
    """
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip()
    return values


def split_list(value: str) -> tuple[str, ...]:
    """``"2392709985;2169435993;"`` -> ``("2392709985", "2169435993")``."""
    return tuple(item.strip() for item in value.split(";") if item.strip())


class ZomboidFolder:
    """Implementa ``ports.LocalWorldStore`` sobre uma pasta ``Zomboid`` real."""

    def __init__(self, base: Path | None = None) -> None:
        self.base = base or default_zomboid_dir()

    # -- caminhos ---------------------------------------------------------- #

    @property
    def saves_dir(self) -> Path:
        return self.base / "Saves" / "Multiplayer"

    def config_dir(self) -> Path:
        return self.base / "Server"

    def accounts_dir(self) -> Path:
        return self.base / "db"

    def save_dir_for(self, name: str) -> Path:
        return self.saves_dir / name

    # -- descoberta -------------------------------------------------------- #

    def list_worlds(self) -> list[LocalWorld]:
        """Todos os mundos visíveis: os que têm save, os que têm só config, ou ambos.

        Um mundo recém-baixado tem save e config; um mundo que o usuário criou
        pelo botão *Host* mas nunca abriu pode ter só a config. Os dois aparecem
        na lista — a UI usa ``is_hostable`` para saber o que oferecer.
        """
        names: set[str] = set()
        if self.saves_dir.is_dir():
            # O ponto na frente filtra as pastas de trabalho do próprio app
            # (`.pzshare-retired-…`), que ficam ao lado dos saves de propósito:
            # renomear dentro do mesmo volume é instantâneo, copiar 19 GB não é.
            names.update(
                p.name
                for p in self.saves_dir.iterdir()
                if p.is_dir() and not p.name.startswith(".")
            )
        config_dir = self.config_dir()
        if config_dir.is_dir():
            names.update(p.stem for p in config_dir.glob("*.ini"))

        return sorted(
            (w for w in (self.find_world(n) for n in names) if w is not None),
            key=lambda w: w.name.lower(),
        )

    def find_world(self, name: str) -> LocalWorld | None:
        save_dir = self.save_dir_for(name)
        ini = self.config_dir() / f"{name}.ini"
        save_present = save_dir.is_dir()
        if not save_present and not ini.is_file():
            return None

        settings = parse_server_ini(ini) if ini.is_file() else {}
        return LocalWorld(
            name=name,
            save_dir=save_dir,
            save_present=save_present,
            ini_path=ini if ini.is_file() else None,
            sandbox_path=self._optional(self.config_dir() / f"{name}_SandboxVars.lua"),
            spawnregions_path=self._optional(self.config_dir() / f"{name}_spawnregions.lua"),
            spawnpoints_path=self._optional(self.config_dir() / f"{name}_spawnpoints.lua"),
            accounts_db_path=self._optional(self.accounts_dir() / f"{name}.db"),
            workshop_items=split_list(settings.get("WorkshopItems", "")),
            mods=split_list(settings.get("Mods", "")),
        )

    @staticmethod
    def _optional(path: Path) -> Path | None:
        return path if path.is_file() else None

    # -- impressão digital ------------------------------------------------- #

    def fingerprint(self, world: LocalWorld) -> Fingerprint:
        return fingerprint(world.save_dir)

    # -- estado de sincronismo --------------------------------------------- #

    def state_path(self, world: LocalWorld) -> Path:
        return world.save_dir / STATE_DIR_NAME / STATE_FILE

    def read_state(self, world: LocalWorld) -> LocalState | None:
        path = self.state_path(world)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            return LocalState.from_json(raw)
        except (KeyError, ValueError):
            # Estado corrompido ou de um schema futuro: tratar como "não rastreado"
            # faz o app cair no caminho de conflito, que é o seguro.
            return None

    def write_state(self, world: LocalWorld, state: LocalState) -> None:
        path = self.state_path(world)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(state.to_json(), indent=2), encoding="utf-8")
        temporary.replace(path)

    def clear_state(self, world: LocalWorld) -> None:
        """Desfaz o vínculo gravado dentro do save.

        Some com o ``.pzshare/state.json`` e nada mais: o save, as configs e o
        repositório no GitHub continuam intactos. Depois disto o mundo volta a
        ser "não rastreado" — se for vinculado de novo, ``decide()`` cai em
        ``UNTRACKED_LOCAL`` e pergunta ao usuário em vez de chutar.
        """
        self.state_path(world).unlink(missing_ok=True)
        # `rmdir` só remove pasta vazia, que é exatamente o que se quer: se
        # alguma versão futura guardar mais coisa ali, ela sobrevive.
        with contextlib.suppress(OSError):
            (world.save_dir / STATE_DIR_NAME).rmdir()

    def record_sync(self, world: LocalWorld, repo: str, version: int) -> LocalState:
        """Grava o estado **depois** de mexer no save.

        A ordem é obrigatória: a impressão digital tem que ser tirada com os
        arquivos já no lugar final, senão o próximo `decide()` vê o save como
        "sujo" e sobe gigabytes sem ninguém ter jogado.
        """
        state = LocalState(
            repo=repo,
            base_version=version,
            fingerprint_at_sync=self.fingerprint(world),
            synced_at=datetime.now(UTC),
        )
        self.write_state(world, state)
        return state
