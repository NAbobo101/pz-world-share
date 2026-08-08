"""Os volumes do mundo, guardados como assets de Release.

O repositório Git guarda o log; a Release guarda os gigabytes. Um asset de
Release aceita até 2 GiB e não pesa no tamanho do repositório, o que é a única
forma de um mundo de 19 GB caber no GitHub sem Git LFS (que dá 1 GB no plano
grátis e acabaria na primeira sessão).

Tudo aqui é pensado para ser **retomável**: subir um volume de 1,9 GB numa
conexão doméstica leva bastante tempo, e o app não pode perder tudo porque o
Wi-Fi piscou no fim.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..domain.errors import PzShareError
from ..ports import ProgressFn, no_progress
from .gh_client import API_ROOT, UPLOAD_ROOT, GitHubClient, paginate

CHUNK = 1024 * 1024


class GitHubReleases:
    """Implementa ``ports.BlobStore``."""

    def __init__(self, client: GitHubClient, repo: str) -> None:
        self.client = client
        self.repo = repo

    # -- releases ---------------------------------------------------------- #

    def _release_by_tag(self, tag: str) -> dict[str, Any] | None:
        response = self.client.request(
            "GET", f"/repos/{self.repo}/releases/tags/{tag}", allow_404=True
        )
        return response.json() if response is not None else None

    def create_release(self, tag: str, title: str, body: str) -> int:
        """Cria a release, ou reusa a que já existe com essa tag.

        Idempotente de propósito: uma publicação que morreu no meio é retomada
        chamando isto de novo, sem duplicar nada.
        """
        existing = self._release_by_tag(tag)
        if existing is not None:
            return int(existing["id"])

        response = self.client.request(
            "POST",
            f"/repos/{self.repo}/releases",
            json={"tag_name": tag, "name": title, "body": body, "draft": False},
        )
        assert response is not None
        return int(response.json()["id"])

    def delete_release(self, tag: str) -> None:
        """Limpa uma publicação abortada. A tag em si fica, e é inofensiva."""
        release = self._release_by_tag(tag)
        if release is None:
            return
        self.client.request(
            "DELETE", f"/repos/{self.repo}/releases/{release['id']}", allow_404=True
        )

    def list_releases(self) -> list[dict[str, Any]]:
        return paginate(self.client, f"/repos/{self.repo}/releases?per_page=100")

    # -- assets ------------------------------------------------------------ #

    def _assets(self, tag: str) -> list[dict[str, Any]]:
        release = self._release_by_tag(tag)
        return list(release.get("assets", [])) if release else []

    def uploaded_parts(self, tag: str) -> dict[str, int]:
        """``{nome: tamanho}`` dos volumes já lá. É com isto que o upload retoma."""
        return {a["name"]: int(a["size"]) for a in self._assets(tag)}

    def upload_part(self, tag: str, path: Path, *, progress: ProgressFn = no_progress) -> None:
        """Sobe um volume. Um asset com nome e tamanho iguais é pulado.

        Nome *e* tamanho: o GitHub não recusa asset repetido, ele erra com
        "already_exists", e um asset truncado de um upload anterior tem que ser
        apagado antes de tentar de novo.
        """
        release = self._release_by_tag(tag)
        if release is None:
            raise PzShareError(f"A release {tag} não existe.")

        size = path.stat().st_size
        for asset in release.get("assets", []):
            if asset["name"] != path.name:
                continue
            if int(asset["size"]) == size:
                progress(f"{path.name} já estava enviado.", 1.0)
                return
            self.client.request(
                "DELETE", f"/repos/{self.repo}/releases/assets/{asset['id']}", allow_404=True
            )

        url = f"{UPLOAD_ROOT}/repos/{self.repo}/releases/{release['id']}/assets?name={path.name}"
        self.client.request(
            "POST",
            url,
            # Função, não gerador: uma retentativa precisa reconstruir o corpo
            # do zero — reenviar um gerador esgotado subiria um asset vazio.
            content=lambda: _read_with_progress(path, size, path.name, progress),
            headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)},
        )
        progress(f"{path.name} enviado.", 1.0)

    def download_part(
        self, tag: str, name: str, dest: Path, *, progress: ProgressFn = no_progress
    ) -> None:
        """Baixa um volume para ``dest``, escrevendo primeiro num ``.part`` temporário."""
        asset = next((a for a in self._assets(tag) if a["name"] == name), None)
        if asset is None:
            raise PzShareError(f"O volume {name} não está na release {tag}.")

        size = int(asset["size"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        temporary = dest.with_name(dest.name + ".downloading")

        with self.client.stream(
            "GET",
            f"{API_ROOT}/repos/{self.repo}/releases/assets/{asset['id']}",
            headers=self.client.headers(Accept="application/octet-stream"),
        ) as response:
            response.raise_for_status()
            received = 0
            with temporary.open("wb") as handle:
                for chunk in response.iter_bytes(CHUNK):
                    handle.write(chunk)
                    received += len(chunk)
                    if size:
                        progress(f"Baixando {name}…", min(received / size, 1.0))

        if size and temporary.stat().st_size != size:
            temporary.unlink(missing_ok=True)
            raise PzShareError(f"O download de {name} veio incompleto. Tente de novo.")

        # Só vira o arquivo definitivo depois de completo: assim uma queda de rede
        # nunca deixa para trás um volume pela metade parecendo bom.
        temporary.replace(dest)
        progress(f"{name} baixado.", 1.0)


def _read_with_progress(
    path: Path, size: int, label: str, progress: ProgressFn
) -> Iterator[bytes]:
    """Gera o corpo do upload em pedaços, avisando o progresso a cada um."""
    sent = 0
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            sent += len(chunk)
            if size:
                progress(f"Enviando {label}…", min(sent / size, 1.0))
            yield chunk
