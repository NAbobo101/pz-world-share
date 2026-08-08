"""As fronteiras do app, como Protocols.

Os serviços dependem só destes contratos; quem implementa são os adaptadores em
``pzshare.adapters``. Nos testes, dublês em memória entram no lugar sem que os
serviços saibam da diferença — é o que permite exercitar o fluxo inteiro de uma
sessão sem tocar no GitHub nem abrir o jogo.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .domain.models import Fingerprint, LocalState, LocalWorld, PackResult

ProgressFn = Callable[[str, float], None]
"""Relatório de progresso: (rótulo, fração de 0.0 a 1.0). Fração < 0 = indeterminado."""


def no_progress(label: str, fraction: float) -> None:
    """Sink padrão para quando ninguém está olhando."""


@runtime_checkable
class Clock(Protocol):
    """O tempo, injetado, para que os testes possam controlá-lo."""

    def now(self) -> datetime: ...


class LocalWorldStore(Protocol):
    """O que o app sabe fazer com a pasta ``Zomboid`` do usuário."""

    def list_worlds(self) -> list[LocalWorld]: ...

    def find_world(self, name: str) -> LocalWorld | None: ...

    def fingerprint(self, world: LocalWorld) -> Fingerprint: ...

    def read_state(self, world: LocalWorld) -> LocalState | None: ...

    def write_state(self, world: LocalWorld, state: LocalState) -> None: ...

    def save_dir_for(self, name: str) -> Path:
        """Onde o save moraria, exista ele ou não."""

    def config_dir(self) -> Path:
        """A pasta ``Zomboid/Server``."""


class RemoteIndex(Protocol):
    """Os arquivos pequenos do repositório: manifesto, lock, log e configs.

    Escritas são *compare-and-swap*: passa-se o ``sha`` do blob que se leu, e a
    implementação levanta ``RemoteConflict`` se alguém escreveu no meio do
    caminho. É esse detalhe que faz o lock funcionar sem servidor nenhum.
    """

    def ensure_repo(self, name: str, private: bool) -> str:
        """Cria o repositório se não existir. Devolve ``"owner/nome"``."""

    def read_json(self, path: str) -> tuple[dict[str, Any] | None, str | None]:
        """Devolve ``(conteúdo, sha)``. ``(None, None)`` se o arquivo não existe."""

    def write_json(
        self, path: str, content: dict[str, Any], *, sha: str | None, message: str
    ) -> str:
        """Grava e devolve o novo ``sha``. Levanta ``RemoteConflict`` se o ``sha`` não bate."""

    def write_bytes(self, path: str, content: bytes, *, sha: str | None, message: str) -> str: ...

    def list_dir(self, path: str) -> list[str]: ...

    def current_user(self) -> str:
        """O login do GitHub de quem está usando o app."""


class BlobStore(Protocol):
    """Os volumes do mundo, guardados como assets de Release."""

    def create_release(self, tag: str, title: str, body: str) -> int:
        """Devolve o id da release (idempotente: reusa a release se a tag já existe)."""

    def uploaded_parts(self, tag: str) -> dict[str, int]:
        """Assets já presentes na release, como ``{nome: tamanho}``, para retomar upload."""

    def upload_part(self, tag: str, path: Path, *, progress: ProgressFn = no_progress) -> None: ...

    def download_part(
        self, tag: str, name: str, dest: Path, *, progress: ProgressFn = no_progress
    ) -> None: ...

    def delete_release(self, tag: str) -> None:
        """Usado só para limpar uma publicação que falhou no meio."""


class Archiver(Protocol):
    """Empacota e desempacota o save."""

    def pack(
        self, sources: Sequence[Any], out_dir: Path, base_name: str, *, progress: ProgressFn = ...
    ) -> PackResult: ...

    def unpack(
        self, parts: list[Path], dest_dir: Path, *, progress: ProgressFn = no_progress
    ) -> None: ...


class GameLauncher(Protocol):
    """Sobe o Project Zomboid e espera a sessão terminar."""

    def locate_game(self) -> Path | None: ...

    def installed_workshop_ids(self) -> set[str]: ...

    def run_and_wait(self, *, on_started: Callable[[], None] | None = None) -> int:
        """Bloqueia até o jogo fechar. Devolve o código de saída."""


class TokenStore(Protocol):
    def get_token(self) -> str | None: ...

    def set_token(self, token: str) -> None: ...

    def clear_token(self) -> None: ...


__all__ = [
    "Archiver",
    "BlobStore",
    "Clock",
    "GameLauncher",
    "LocalWorldStore",
    "PackResult",
    "ProgressFn",
    "RemoteIndex",
    "TokenStore",
    "no_progress",
]
