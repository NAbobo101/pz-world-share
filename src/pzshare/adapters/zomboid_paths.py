"""A pasta ``Zomboid`` do usuário: onde ela fica, que mundos há nela, o que o .ini diz.

Layout que interessa (idêntico no Windows e no Linux, mudando só a raiz)::

    Zomboid/
    ├─ Saves/Multiplayer/<pasta>/         o mundo: map_*.bin, players.db, …
    ├─ Server/<nome>.ini                  config: mods, senha, nome público
    │  ├─ <nome>_SandboxVars.lua          regras de jogo
    │  ├─ <nome>_spawnregions.lua
    │  └─ <nome>_spawnpoints.lua
    └─ db/<nome>.db                       contas dos jogadores

**``<pasta>`` e ``<nome>`` não são a mesma string.** O jogo troca espaço por
underscore ao criar a pasta do save, mas mantém o nome literal no ``Server/`` e
no ``db/``. Um mundo chamado ``eu , miguel e caio`` vira::

    Saves/Multiplayer/eu_,_miguel_e_caio/
    Server/eu , miguel e caio.ini
    db/eu , miguel e caio.db

Tratar os dois como a mesma chave fazia um mundo só aparecer como dois — e,
pior, fazia o pacote sair sem config e sem o ``db``, porque a busca por
``Server/eu_,_miguel_e_caio.ini`` não achava nada e ninguém reclamava. Daí a
descoberta parear os dois lados em vez de assumir que batem.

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

CLIENT_CACHE_MARKER = "serverid.dat"
"""O que denuncia uma pasta do lado cliente, e não um mundo.

Ao entrar num servidor — inclusive no seu próprio — o jogo cria uma pasta
irmã com o cache do cliente: os pedaços do mapa já visitados, as marcas que
aquele jogador desenhou, o zoom do minimapa. Ela aparece dentro de
``Saves/Multiplayer`` igual a um mundo e já foi listada como se fosse um.

Não dá para reconhecê-la pelo sufixo ``_player``: quem *entra* num servidor
alheio recebe ``<serverid>_<nome>_player``, e nada impede alguém de batizar o
mundo de ``base_player``. O que separa os dois de verdade é o conteúdo — o
cache tem ``serverid.dat`` e não tem ``players.db``; o mundo, o contrário.
"""


def save_dir_name_for(server_name: str) -> str:
    """A pasta que o jogo cria para um mundo com este nome.

    Só o espaço é traduzido, porque é o único caso que se confirmou num save
    real. Manter a regra estreita é de propósito: um palpite a mais aqui
    inventaria uma pasta que o jogo não usa, e o mundo apareceria vazio. Para
    tudo que já existe no disco, quem manda é a busca, não esta função — veja
    ``ZomboidFolder._existing_save_dir``.
    """
    return server_name.replace(" ", "_")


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

    def save_dir_for(self, name: str, *, dir_name: str | None = None) -> Path:
        """Onde o save deste mundo mora — ou moraria, se ainda não existe.

        ``dir_name`` vem do manifesto de quem publicou: é a pasta exata que o
        jogo usou na outra máquina, e usá-la evita que cada lado invente a sua
        e o mundo acabe em dois lugares diferentes.
        """
        if dir_name:
            return self.saves_dir / dir_name
        existing = self._existing_save_dir(name)
        return existing if existing is not None else self.saves_dir / save_dir_name_for(name)

    # -- descoberta -------------------------------------------------------- #

    def _save_dirs(self) -> list[Path]:
        """As pastas de ``Saves/Multiplayer`` que são mundo de verdade.

        Fora ficam duas coisas: as que começam com ponto, que são as pastas de
        trabalho do próprio app (``.pzshare-retired-…``, deixadas ao lado dos
        saves porque renomear no mesmo volume é instantâneo e copiar 19 GB não
        é), e os caches do lado cliente — veja ``CLIENT_CACHE_MARKER``.
        """
        if not self.saves_dir.is_dir():
            return []
        return [
            p
            for p in sorted(self.saves_dir.iterdir())
            if p.is_dir()
            and not p.name.startswith(".")
            and not (p / CLIENT_CACHE_MARKER).is_file()
        ]

    def _existing_save_dir(self, server_name: str) -> Path | None:
        """Acha a pasta deste mundo tentando as grafias que o jogo usa."""
        for candidate in (server_name, save_dir_name_for(server_name)):
            path = self.saves_dir / candidate
            if path.is_dir() and not (path / CLIENT_CACHE_MARKER).is_file():
                return path
        return None

    def list_worlds(self) -> list[LocalWorld]:
        """Todos os mundos visíveis: os que têm save, os que têm só config, ou ambos.

        Um mundo recém-baixado tem save e config; um mundo criado pelo botão
        *Host* mas nunca aberto pode ter só a config. Os dois aparecem na lista
        — a UI usa ``is_hostable`` para saber o que oferecer.

        A ordem importa: os ``.ini`` mandam, porque o nome que está ali é o nome
        do servidor, o que o usuário reconhece e o que o ``players.db`` amarra.
        As pastas de save que sobram sem dono viram mundos por conta própria —
        é o caso de quem apagou a config sem apagar o mundo.
        """
        worlds: list[LocalWorld] = []
        reivindicadas: set[Path] = set()

        config_dir = self.config_dir()
        if config_dir.is_dir():
            for ini in sorted(config_dir.glob("*.ini")):
                world = self.find_world(ini.stem)
                if world is None:
                    continue
                worlds.append(world)
                if world.save_present:
                    reivindicadas.add(world.save_dir)

        for save_dir in self._save_dirs():
            if save_dir not in reivindicadas:
                world = self.find_world(save_dir.name)
                if world is not None:
                    worlds.append(world)

        return sorted(worlds, key=lambda w: w.name.lower())

    def find_world(self, name: str) -> LocalWorld | None:
        """O mundo chamado ``name``, seja ele o nome do servidor ou o da pasta.

        Aceita os dois porque o vínculo gravado no ``state.json`` e o registro
        deste computador podem ter guardado qualquer um dos dois antes de a
        distinção existir.
        """
        save_dir = self._existing_save_dir(name)
        server_name, config = self._config_for(name, save_dir)
        if save_dir is None and config is None:
            return None

        ini = config or (self.config_dir() / f"{server_name}.ini")
        settings = parse_server_ini(ini) if ini.is_file() else {}
        return LocalWorld(
            name=server_name,
            save_dir=save_dir if save_dir is not None else self.save_dir_for(server_name),
            save_present=save_dir is not None,
            ini_path=ini if ini.is_file() else None,
            sandbox_path=self._optional(self.config_dir() / f"{server_name}_SandboxVars.lua"),
            spawnregions_path=self._optional(self.config_dir() / f"{server_name}_spawnregions.lua"),
            spawnpoints_path=self._optional(self.config_dir() / f"{server_name}_spawnpoints.lua"),
            accounts_db_path=self._optional(self.accounts_dir() / f"{server_name}.db"),
            workshop_items=split_list(settings.get("WorkshopItems", "")),
            mods=split_list(settings.get("Mods", "")),
        )

    def _config_for(self, name: str, save_dir: Path | None) -> tuple[str, Path | None]:
        """``(nome do servidor, caminho do .ini)`` para um nome que pode ser o da pasta.

        O caminho de volta — da pasta para o ``.ini`` — não dá para calcular:
        underscore pode ter vindo de um espaço ou pode ser underscore mesmo. Em
        vez de adivinhar, procura entre os ``.ini`` que existem qual deles gera
        esta pasta. Assim ``eu_,_miguel_e_caio`` encontra
        ``eu , miguel e caio.ini`` sem inventar regra nenhuma.
        """
        direct = self.config_dir() / f"{name}.ini"
        if direct.is_file():
            return name, direct

        if save_dir is not None and self.config_dir().is_dir():
            for ini in sorted(self.config_dir().glob("*.ini")):
                if save_dir_name_for(ini.stem) == save_dir.name:
                    return ini.stem, ini

        return name, None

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
