"""Valores do domínio e sua serialização JSON.

Três objetos formam o contrato entre as máquinas:

- ``Manifest``  -> ``manifest.json`` no repositório: aponta para a versão atual do mundo.
- ``Lock``      -> ``lock.json``: quem está hospedando agora.
- ``SessionLog``-> ``sessions/NNNN-*.json``: o histórico append-only.

E um objeto é puramente local:

- ``LocalState`` -> ``<save>/.pzshare/state.json``: de qual versão remota este save descende.

Todos são imutáveis. `from_json`/`to_json` são explícitos em vez de automáticos
porque estes arquivos são o formato de intercâmbio entre versões do app: um
campo renomeado sem querer quebraria o mundo de outra pessoa.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

# Um lock mais velho que isto é tratado como abandonado (o app caiu, a luz acabou).
# Não expira sozinho: só habilita o botão de forçar, com confirmação explícita.
LOCK_STALE_AFTER = timedelta(hours=12)

# Folga na comparação de mtime. Cobre só o arredondamento de três casas que o
# `to_json` aplica ao gravar. Deliberadamente apertada: cada segundo de folga
# aqui é uma janela em que uma sessão curta passaria por "nada mudou" e o
# progresso de alguém não subiria.
MTIME_TOLERANCE = 0.01


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# --------------------------------------------------------------------------- #
# Impressão digital do save
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """Resumo barato do save, usado para responder "isto mudou desde o último sync?".

    Hashear 130.000 arquivos a cada abertura do app custaria minutos. Contagem,
    tamanho total e mtime mais recente saem de uma única varredura e são
    suficientes: o jogo sempre reescreve chunks ao salvar, então qualquer sessão
    real move o mtime.
    """

    file_count: int
    total_bytes: int
    newest_mtime: float

    def to_json(self) -> dict[str, Any]:
        return {
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            # arredondado: alguns sistemas de arquivo perdem precisão sub-segundo
            # em cópia, e um falso "mudou" dispara upload de gigabytes à toa.
            "newest_mtime": round(self.newest_mtime, 3),
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Fingerprint:
        return cls(
            file_count=int(raw["file_count"]),
            total_bytes=int(raw["total_bytes"]),
            newest_mtime=float(raw["newest_mtime"]),
        )

    def differs_from(self, other: Fingerprint | None) -> bool:
        if other is None:
            return True
        return (
            self.file_count != other.file_count
            or self.total_bytes != other.total_bytes
            or abs(self.newest_mtime - other.newest_mtime) > MTIME_TOLERANCE
        )


# --------------------------------------------------------------------------- #
# Mundo local
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class LocalWorld:
    """Um mundo encontrado no disco: o save mais os arquivos de configuração."""

    name: str
    save_dir: Path
    save_present: bool
    ini_path: Path | None = None
    sandbox_path: Path | None = None
    spawnregions_path: Path | None = None
    spawnpoints_path: Path | None = None
    accounts_db_path: Path | None = None
    workshop_items: tuple[str, ...] = ()
    mods: tuple[str, ...] = ()

    def config_files(self) -> tuple[Path, ...]:
        """Arquivos de configuração existentes, na ordem de exibição."""
        candidates = (
            self.ini_path,
            self.sandbox_path,
            self.spawnregions_path,
            self.spawnpoints_path,
        )
        return tuple(p for p in candidates if p is not None)

    @property
    def is_hostable(self) -> bool:
        """Só dá para hospedar se o save e o .ini estiverem os dois no lugar."""
        return self.save_present and self.ini_path is not None


@dataclass(frozen=True, slots=True)
class LocalState:
    """De qual versão remota este save descende. Vive em ``<save>/.pzshare/state.json``.

    ``base_version`` é a âncora de toda a decisão de sync. Zero significa
    "nunca sincronizado".
    """

    repo: str  # "owner/nome"
    base_version: int
    fingerprint_at_sync: Fingerprint
    synced_at: datetime

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "repo": self.repo,
            "base_version": self.base_version,
            "fingerprint_at_sync": self.fingerprint_at_sync.to_json(),
            "synced_at": _iso(self.synced_at),
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> LocalState:
        return cls(
            repo=raw["repo"],
            base_version=int(raw["base_version"]),
            fingerprint_at_sync=Fingerprint.from_json(raw["fingerprint_at_sync"]),
            synced_at=_parse_iso(raw["synced_at"]),
        )


# --------------------------------------------------------------------------- #
# Manifesto remoto
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ArchivePart:
    """Um volume do pacote. Assets de Release do GitHub param em 2 GiB."""

    name: str
    sha256: str
    size: int

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "sha256": self.sha256, "size": self.size}

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> ArchivePart:
        return cls(name=raw["name"], sha256=raw["sha256"], size=int(raw["size"]))


@dataclass(frozen=True, slots=True)
class PackResult:
    """O que sobrou depois de empacotar um save: os volumes e como conferi-los."""

    parts: tuple[ArchivePart, ...]
    paths: tuple[Path, ...]
    archive_sha256: str
    uncompressed_bytes: int
    file_count: int

    @property
    def archive_bytes(self) -> int:
        return sum(p.size for p in self.parts)


@dataclass(frozen=True, slots=True)
class Manifest:
    """Ponteiro para a versão atual do mundo. É o ``manifest.json`` do repositório."""

    server_name: str
    world_version: int
    release_tag: str
    archive_sha256: str
    uncompressed_bytes: int
    file_count: int
    parts: tuple[ArchivePart, ...]
    created_at: datetime
    created_by: str
    workshop_items: tuple[str, ...] = ()
    mods: tuple[str, ...] = ()
    game_build: str | None = None
    save_dir_name: str | None = None
    """A pasta que o jogo usou no computador de quem publicou.

    Não é derivável do ``server_name``: o jogo troca espaço por underscore ao
    criar a pasta, e o caminho de volta é ambíguo. Sem este campo, cada máquina
    inventava a sua grafia e o mesmo mundo podia acabar em duas pastas.

    ``None`` nos manifestos publicados antes deste campo existir; quem lê cai
    na busca por grafia conhecida, que é o que se fazia antes.
    """

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "server_name": self.server_name,
            "save_dir_name": self.save_dir_name,
            "world_version": self.world_version,
            "release_tag": self.release_tag,
            "archive_sha256": self.archive_sha256,
            "uncompressed_bytes": self.uncompressed_bytes,
            "file_count": self.file_count,
            "parts": [p.to_json() for p in self.parts],
            "created_at": _iso(self.created_at),
            "created_by": self.created_by,
            "workshop_items": list(self.workshop_items),
            "mods": list(self.mods),
            "game_build": self.game_build,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Manifest:
        return cls(
            server_name=raw["server_name"],
            world_version=int(raw["world_version"]),
            release_tag=raw["release_tag"],
            archive_sha256=raw["archive_sha256"],
            uncompressed_bytes=int(raw["uncompressed_bytes"]),
            file_count=int(raw["file_count"]),
            parts=tuple(ArchivePart.from_json(p) for p in raw["parts"]),
            created_at=_parse_iso(raw["created_at"]),
            created_by=raw["created_by"],
            workshop_items=tuple(raw.get("workshop_items", ())),
            mods=tuple(raw.get("mods", ())),
            game_build=raw.get("game_build"),
            save_dir_name=raw.get("save_dir_name") or None,
        )


# --------------------------------------------------------------------------- #
# Lock
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Lock:
    """Quem está hospedando o mundo agora. ``lock.json`` vazio (``{}``) = livre."""

    holder: str
    since: datetime
    world_version: int
    app_version: str

    def is_stale(self, now: datetime, ttl: timedelta = LOCK_STALE_AFTER) -> bool:
        return now - self.since > ttl

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "holder": self.holder,
            "since": _iso(self.since),
            "world_version": self.world_version,
            "app_version": self.app_version,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Lock | None:
        """Devolve ``None`` para o lock livre — ``{}`` ou ``{"holder": null}``."""
        if not raw or not raw.get("holder"):
            return None
        return cls(
            holder=raw["holder"],
            since=_parse_iso(raw["since"]),
            world_version=int(raw["world_version"]),
            app_version=raw.get("app_version", "?"),
        )


FREE_LOCK: dict[str, Any] = {"schema": SCHEMA_VERSION, "holder": None}


# --------------------------------------------------------------------------- #
# Log de sessão
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class SessionLog:
    """O registro de uma sessão hospedada. Um arquivo por sessão, nunca editado."""

    world_version: int
    parent_version: int
    host: str
    started_at: datetime
    ended_at: datetime
    save_bytes: int
    archive_bytes: int
    file_count: int
    upload_seconds: float
    app_version: str

    @property
    def duration_seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()

    def filename(self) -> str:
        """``sessions/0012-2026-08-07T20-12-00Z.json`` — ordenável por nome."""
        stamp = _iso(self.started_at).replace(":", "-")
        return f"{self.world_version:04d}-{stamp}.json"

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "world_version": self.world_version,
            "parent_version": self.parent_version,
            "host": self.host,
            "started_at": _iso(self.started_at),
            "ended_at": _iso(self.ended_at),
            "duration_s": round(self.duration_seconds),
            "save_bytes": self.save_bytes,
            "archive_bytes": self.archive_bytes,
            "file_count": self.file_count,
            "upload_s": round(self.upload_seconds, 1),
            "app_version": self.app_version,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> SessionLog:
        return cls(
            world_version=int(raw["world_version"]),
            parent_version=int(raw["parent_version"]),
            host=raw["host"],
            started_at=_parse_iso(raw["started_at"]),
            ended_at=_parse_iso(raw["ended_at"]),
            save_bytes=int(raw["save_bytes"]),
            archive_bytes=int(raw["archive_bytes"]),
            file_count=int(raw["file_count"]),
            upload_seconds=float(raw.get("upload_s", 0.0)),
            app_version=raw.get("app_version", "?"),
        )
