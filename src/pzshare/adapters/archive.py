"""Empacota e desempacota o save: tar -> zstd -> volumes.

Por que streaming e não "zipa a pasta": um save pode ter 19 GB e 130.000
arquivos. Materializar o pacote inteiro em memória, ou até calcular o tamanho
antes de comprimir, não é opção. O save entra num ``tar`` que alimenta um
compressor zstd que alimenta um escritor que troca de arquivo a cada 1900 MiB —
tudo num fluxo só, com o sha256 sendo calculado de passagem.

O corte em 1900 MiB existe porque **asset de Release do GitHub para em 2 GiB**.

Nível de compressão 10, não 19: em vários gigabytes o nível 19 leva horas para
economizar uns poucos por cento, e ninguém vai esperar isso ao sair do jogo.
"""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import zstandard

from ..domain.errors import IntegrityError
from ..domain.models import ArchivePart, PackResult
from ..ports import ProgressFn, no_progress
from .fingerprint import iter_files


@dataclass(frozen=True, slots=True)
class PackSource:
    """Uma origem do pacote: uma pasta ou um arquivo, e onde ela cai lá dentro.

    Existe porque um mundo mora em três lugares diferentes da pasta ``Zomboid``
    (veja ``pzshare.layout``), e o pacote precisa reuni-los sem perder de vista
    de onde cada coisa veio.
    """

    path: Path
    arcname: str

PART_SIZE = 1900 * 1024 * 1024
"""Folga confortável abaixo do limite de 2 GiB por asset do GitHub."""

COMPRESSION_LEVEL = 10
READ_CHUNK = 1024 * 1024


# --------------------------------------------------------------------------- #
# Escrita: um fluxo, vários arquivos
# --------------------------------------------------------------------------- #


class _SplitWriter(io.RawIOBase):
    """Recebe um fluxo de bytes e o derrama em volumes numerados.

    Vai calculando o sha256 de cada volume e o do fluxo inteiro, para que a
    conferência na volta não precise de mais uma leitura do disco.
    """

    def __init__(self, out_dir: Path, base_name: str, part_size: int = PART_SIZE) -> None:
        super().__init__()
        self._out_dir = out_dir
        self._base_name = base_name
        self._part_size = part_size
        self._index = -1
        self._handle: io.BufferedWriter | None = None
        self._written_in_part = 0
        self._part_digest = hashlib.sha256()
        self._total_digest = hashlib.sha256()
        self.parts: list[ArchivePart] = []
        self.paths: list[Path] = []
        self.total_written = 0

    def writable(self) -> bool:
        return True

    def _open_next_part(self) -> None:
        self._close_current_part()
        self._index += 1
        path = self._out_dir / f"{self._base_name}.part{self._index:02d}"
        self._handle = path.open("wb")
        self.paths.append(path)
        self._written_in_part = 0
        self._part_digest = hashlib.sha256()

    def _close_current_part(self) -> None:
        if self._handle is None:
            return
        self._handle.close()
        self._handle = None
        self.parts.append(
            ArchivePart(
                name=self.paths[-1].name,
                sha256=self._part_digest.hexdigest(),
                size=self._written_in_part,
            )
        )

    def write(self, data) -> int:
        view = memoryview(data)
        remaining = view
        while remaining:
            if self._handle is None or self._written_in_part >= self._part_size:
                self._open_next_part()
            assert self._handle is not None
            space = self._part_size - self._written_in_part
            chunk = remaining[:space]
            self._handle.write(chunk)
            self._part_digest.update(chunk)
            self._total_digest.update(chunk)
            self._written_in_part += len(chunk)
            self.total_written += len(chunk)
            remaining = remaining[len(chunk) :]
        return len(view)

    def close(self) -> None:
        self._close_current_part()
        super().close()

    @property
    def sha256(self) -> str:
        return self._total_digest.hexdigest()


# --------------------------------------------------------------------------- #
# Leitura: vários arquivos, um fluxo
# --------------------------------------------------------------------------- #


class _ChainReader(io.RawIOBase):
    """Lê uma lista de volumes como se fosse um arquivo contínuo."""

    def __init__(self, paths: list[Path]) -> None:
        super().__init__()
        self._paths = list(paths)
        self._index = 0
        self._handle: io.BufferedReader | None = None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        while True:
            if self._handle is None:
                if self._index >= len(self._paths):
                    return 0
                self._handle = self._paths[self._index].open("rb")
                self._index += 1
            read = self._handle.readinto(buffer)
            if read:
                return read
            self._handle.close()
            self._handle = None

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None
        super().close()


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #


class ZstdTarArchiver:
    """Implementa ``ports.Archiver``."""

    def __init__(
        self, part_size: int = PART_SIZE, level: int = COMPRESSION_LEVEL, threads: int = -1
    ) -> None:
        self.part_size = part_size
        self.level = level
        self.threads = threads

    def pack(
        self,
        sources: Sequence[PackSource],
        out_dir: Path,
        base_name: str,
        *,
        progress: ProgressFn = no_progress,
        total_bytes_hint: int | None = None,
    ) -> PackResult:
        """Empacota as origens em ``out_dir/base_name.partNN``.

        ``base_name`` já deve incluir as extensões, ex.: ``world-v12.tar.zst``.
        """
        out_dir.mkdir(parents=True, exist_ok=True)
        entries = list(_walk_sources(sources))

        total_expected = total_bytes_hint
        if total_expected is None:
            total_expected = sum(st.st_size for _, _, st in entries)

        writer = _SplitWriter(out_dir, base_name, self.part_size)
        compressor = zstandard.ZstdCompressor(level=self.level, threads=self.threads)
        file_count = 0
        packed_bytes = 0

        try:
            # A cascata: tar -> zstd -> volumes. Nada é materializado no meio.
            with (
                compressor.stream_writer(writer, closefd=False) as compressed,
                tarfile.open(mode="w|", fileobj=compressed, format=tarfile.PAX_FORMAT) as tar,
            ):
                for path, arcname, st in entries:
                    info = tarfile.TarInfo(name=arcname)
                    info.size = st.st_size
                    info.mtime = int(st.st_mtime)
                    # Zerado de propósito: o pacote atravessa Windows e Linux,
                    # e o dono/permissão da máquina de origem não significa
                    # nada na de destino — além de vazar o nome de usuário.
                    info.mode = 0o644
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    with path.open("rb") as handle:
                        tar.addfile(info, handle)
                    file_count += 1
                    packed_bytes += st.st_size
                    if total_expected:
                        progress(
                            f"Empacotando ({file_count} arquivos)…",
                            min(packed_bytes / total_expected, 1.0),
                        )
        finally:
            writer.close()

        return PackResult(
            parts=tuple(writer.parts),
            paths=tuple(writer.paths),
            archive_sha256=writer.sha256,
            uncompressed_bytes=packed_bytes,
            file_count=file_count,
        )

    def unpack(
        self, parts: list[Path], dest_dir: Path, *, progress: ProgressFn = no_progress
    ) -> None:
        """Extrai os volumes para ``dest_dir``, que deve estar vazio ou não existir."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        reader = _ChainReader(parts)
        decompressor = zstandard.ZstdDecompressor()
        extracted = 0

        # A mesma cascata da ida, ao contrário: volumes -> zstd -> tar.
        with (
            reader,
            decompressor.stream_reader(reader) as stream,
            tarfile.open(mode="r|", fileobj=stream) as tar,
        ):
            for member in tar:
                # `data` recusa caminhos absolutos, `..` e links —
                # o pacote vem da internet, mesmo que de um amigo.
                tar.extract(member, dest_dir, filter="data")
                extracted += 1
                if extracted % 500 == 0:
                    progress(f"Extraindo ({extracted} arquivos)…", -1.0)
        progress(f"Extraídos {extracted} arquivos.", 1.0)


def _walk_sources(
    sources: Sequence[PackSource],
) -> Iterator[tuple[Path, str, os.stat_result]]:
    """Expande as origens em ``(caminho, nome no pacote, stat)``, em ordem estável."""
    for source in sources:
        if source.path.is_dir():
            for path, st in iter_files(source.path):
                relative = path.relative_to(source.path).as_posix()
                yield path, f"{source.arcname}/{relative}", st
        elif source.path.is_file():
            yield source.path, source.arcname, source.path.stat()


def verify_parts(paths: list[Path], expected: tuple[ArchivePart, ...]) -> None:
    """Confere tamanho e sha256 de cada volume. Levanta ``IntegrityError`` no primeiro erro.

    Roda **antes** de tocar no save existente. Um pacote truncado por queda de
    rede não pode chegar perto dos arquivos de quem já tem o mundo.
    """
    by_name = {p.name: p for p in paths}
    for part in expected:
        path = by_name.get(part.name)
        if path is None:
            raise IntegrityError(f"Falta o volume {part.name} do pacote.")
        actual_size = path.stat().st_size
        if actual_size != part.size:
            raise IntegrityError(
                f"O volume {part.name} tem {actual_size} bytes, esperado {part.size}."
            )
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(READ_CHUNK):
                digest.update(chunk)
        if digest.hexdigest() != part.sha256:
            raise IntegrityError(f"O volume {part.name} está corrompido (sha256 não confere).")
