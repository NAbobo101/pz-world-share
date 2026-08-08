"""Varredura do save.

Um save de Project Zomboid passa de 100.000 arquivos ``map_*.bin``. Tudo aqui é
escrito para atravessar isso numa passada só, com ``os.scandir`` (que devolve o
``stat`` junto com o nome e evita uma syscall por arquivo).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from ..domain.models import Fingerprint

STATE_DIR_NAME = ".pzshare"
"""Metadados do app dentro do save. Nunca entram no pacote — são locais por definição."""


def iter_files(root: Path) -> Iterator[tuple[Path, os.stat_result]]:
    """Percorre ``root`` em profundidade, em ordem estável, ignorando ``.pzshare``.

    A ordem estável importa: é ela que faz dois pacotes do mesmo save saírem
    idênticos, o que por sua vez torna o sha256 do arquivo comparável.
    """
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                entries = sorted(it, key=lambda e: e.name)
        except (PermissionError, FileNotFoundError, NotADirectoryError):
            continue

        subdirs: list[Path] = []
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                if entry.name != STATE_DIR_NAME:
                    subdirs.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                try:
                    yield Path(entry.path), entry.stat()
                except OSError:
                    continue
        # a pilha é LIFO, então empilhar ao contrário faz as subpastas
        # serem visitadas em ordem alfabética
        stack.extend(reversed(subdirs))


def fingerprint(root: Path) -> Fingerprint:
    """Resumo do save: quantos arquivos, quantos bytes e qual o mtime mais recente."""
    count = 0
    total = 0
    newest = 0.0
    for _, st in iter_files(root):
        count += 1
        total += st.st_size
        if st.st_mtime > newest:
            newest = st.st_mtime
    return Fingerprint(file_count=count, total_bytes=total, newest_mtime=newest)
