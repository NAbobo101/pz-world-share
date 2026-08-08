"""Onde o app procura as coisas, quando a detecção automática erra.

Quatro caminhos podem ser fixados pelo usuário. Nenhum deles *precisa* ser: o
app acha tudo sozinho na esmagadora maioria dos casos. Isto existe para os
outros — quem instalou o Zomboid num disco secundário, quem tem a Steam num
lugar exótico, quem está com o C: cheio.

A parte que importa aqui não é guardar quatro strings: é a **ordem de
precedência**, resolvida num lugar só para que a tela de configurações possa
dizer ao usuário *de onde* veio cada valor. "Por que ele está olhando na pasta
errada?" é a pergunta que essa resposta encerra.

    argumento explícito  >  variável de ambiente  >  settings.json  >  detecção

O argumento explícito vem primeiro porque é o ``--zomboid-dir`` da linha de
comando e o que os testes usam. A variável de ambiente vem antes do arquivo
porque é escape hatch de depuração: forçar um valor por uma execução só não
pode exigir mexer no que o usuário salvou.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

from .registry import config_dir

SETTINGS_FILE = "settings.json"
SCHEMA_VERSION = 1

FIELDS = ("zomboid_dir", "game_dir", "steam_root", "work_dir")

ENV_VARS = {
    "zomboid_dir": "PZSHARE_ZOMBOID_DIR",
    "game_dir": "PZSHARE_GAME_DIR",
    "steam_root": "PZSHARE_STEAM_ROOT",
    "work_dir": "PZSHARE_WORK_DIR",
}

LABELS = {
    "zomboid_dir": "Pasta Zomboid",
    "game_dir": "Pasta do Project Zomboid",
    "steam_root": "Pasta da Steam",
    "work_dir": "Pasta de trabalho",
}


class Source(Enum):
    """De onde saiu o valor que está valendo."""

    EXPLICIT = "argumento da linha de comando"
    ENVIRONMENT = "variável de ambiente"
    SAVED = "definido por você"
    DETECTED = "detectado automaticamente"


@dataclass(frozen=True, slots=True)
class Override:
    """O caminho fixado, se houver, e a origem dele.

    ``path is None`` significa "ninguém fixou nada" — o componente detecta.
    """

    path: Path | None
    source: Source

    @property
    def is_fixed(self) -> bool:
        return self.path is not None


@dataclass(frozen=True, slots=True)
class Settings:
    """O que o usuário escolheu. Tudo opcional; ``None`` = deixar o app achar."""

    zomboid_dir: Path | None = None
    game_dir: Path | None = None
    steam_root: Path | None = None
    work_dir: Path | None = None

    def with_field(self, field: str, value: Path | None) -> Settings:
        if field not in FIELDS:
            raise KeyError(f"'{field}' não é uma configuração conhecida.")
        return replace(self, **{field: value})

    def get(self, field: str) -> Path | None:
        return getattr(self, field)

    def to_json(self) -> dict[str, object]:
        payload: dict[str, object] = {"schema": SCHEMA_VERSION}
        for field in FIELDS:
            value = self.get(field)
            payload[field] = str(value) if value is not None else None
        return payload

    @classmethod
    def from_json(cls, raw: dict[str, object]) -> Settings:
        values: dict[str, Path | None] = {}
        for field in FIELDS:
            text = raw.get(field)
            values[field] = Path(str(text)).expanduser() if text else None
        return cls(**values)


def resolve(field: str, *, explicit: Path | None = None, saved: Path | None = None) -> Override:
    """Aplica a tabela de precedência para um campo."""
    if explicit is not None:
        return Override(Path(explicit).expanduser(), Source.EXPLICIT)

    from_env = os.environ.get(ENV_VARS[field])
    if from_env:
        return Override(Path(from_env).expanduser(), Source.ENVIRONMENT)

    if saved is not None:
        return Override(Path(saved).expanduser(), Source.SAVED)

    return Override(None, Source.DETECTED)


def resolve_all(
    settings: Settings, *, explicit: dict[str, Path | None] | None = None
) -> dict[str, Override]:
    """A tabela inteira de uma vez, para a tela e para o ``pzshare config``."""
    given = explicit or {}
    return {
        field: resolve(field, explicit=given.get(field), saved=settings.get(field))
        for field in FIELDS
    }


class SettingsStore:
    """O ``settings.json``, ao lado do ``worlds.json`` do registro de mundos."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / SETTINGS_FILE

    def load(self) -> Settings:
        """Nunca levanta: um arquivo corrompido vira "não configurado".

        Configuração quebrada não pode impedir o app de abrir — é justamente na
        tela de configurações que o usuário conseguiria consertá-la.
        """
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return Settings()
        if not isinstance(raw, dict):
            return Settings()
        try:
            return Settings.from_json(raw)
        except (TypeError, ValueError):
            return Settings()

    def save(self, settings: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(settings.to_json(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        temporary.replace(self.path)
