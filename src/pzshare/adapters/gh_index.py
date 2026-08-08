"""Os arquivos pequenos do repositório: manifesto, lock, log de sessões e configs.

Usa a Contents API em vez do binário ``git`` por dois motivos. O prático: o app
vira um ``.exe`` e ninguém precisa instalar git. O importante: **o PUT da
Contents API é um compare-and-swap**. Manda-se junto o ``sha`` do blob que se
leu, e se alguém escreveu no meio do caminho o GitHub responde 409 em vez de
sobrescrever. É esse detalhe que faz o lock de host funcionar sem servidor
nenhum no meio.
"""

from __future__ import annotations

import base64
import json
from typing import Any

from ..domain.errors import RemoteConflict
from .gh_client import GitHubClient, GitHubError

MANIFEST_PATH = "manifest.json"
LOCK_PATH = "lock.json"
SESSIONS_DIR = "sessions"
CONFIG_DIR = "config"


class GitHubIndex:
    """Implementa ``ports.RemoteIndex`` para um repositório ``owner/nome``."""

    def __init__(self, client: GitHubClient, repo: str, *, branch: str = "main") -> None:
        self.client = client
        self.repo = repo
        self.branch = branch

    # -- repositório ------------------------------------------------------- #

    def current_user(self) -> str:
        response = self.client.request("GET", "/user")
        assert response is not None
        return response.json()["login"]

    def repo_exists(self) -> bool:
        return self.client.request("GET", f"/repos/{self.repo}", allow_404=True) is not None

    def ensure_repo(self, name: str, private: bool = True) -> str:
        """Cria o repositório se preciso. Devolve ``owner/nome``.

        ``auto_init`` é obrigatório: a Contents API não consegue escrever no
        primeiro commit de um repositório sem branch.
        """
        if self.repo_exists():
            return self.repo

        response = self.client.request(
            "POST",
            "/user/repos",
            json={
                "name": name,
                "private": private,
                "auto_init": True,
                "description": (
                    "Mundo compartilhado de Project Zomboid — gerido pelo PZ World Share"
                ),
            },
        )
        assert response is not None
        payload = response.json()
        self.repo = payload["full_name"]
        self.branch = payload.get("default_branch", "main")
        return self.repo

    def default_branch(self) -> str:
        response = self.client.request("GET", f"/repos/{self.repo}", allow_404=True)
        if response is None:
            return self.branch
        self.branch = response.json().get("default_branch", self.branch)
        return self.branch

    # -- leitura ----------------------------------------------------------- #

    def read_bytes(self, path: str) -> tuple[bytes | None, str | None]:
        """Devolve ``(conteúdo, sha)``, ou ``(None, None)`` se o arquivo não existe.

        Lê pela representação JSON, não pela crua: o ``sha`` que volta aqui é o
        do blob, e é ele que a escrita usa como compare-and-swap. O ``ETag`` da
        representação crua *parece* servir, mas é um validador fraco que o
        GitHub não promete manter igual ao sha — apostar nele seria apostar o
        lock inteiro.
        """
        response = self.client.request(
            "GET", f"/repos/{self.repo}/contents/{path}", allow_404=True
        )
        if response is None:
            return None, None

        payload = response.json()
        if isinstance(payload, list):
            raise GitHubError(200, f"{path} é uma pasta, não um arquivo.")

        sha = payload.get("sha")
        encoded = payload.get("content", "")
        if not encoded and payload.get("size", 0) > 0:
            # A Contents API devolve conteúdo vazio acima de 1 MB. Nada que este
            # app grava no índice chega perto disso; se chegou, algo está errado.
            raise GitHubError(200, f"{path} passou de 1 MB — não deveria estar no índice.")
        return base64.b64decode(encoded) if encoded else b"", sha

    def read_json(self, path: str) -> tuple[dict[str, Any] | None, str | None]:
        raw, sha = self.read_bytes(path)
        if raw is None:
            return None, None
        try:
            return json.loads(raw.decode("utf-8")), sha
        except (ValueError, UnicodeDecodeError):
            return None, sha

    def list_dir(self, path: str) -> list[str]:
        response = self.client.request(
            "GET", f"/repos/{self.repo}/contents/{path}", allow_404=True
        )
        if response is None:
            return []
        payload = response.json()
        if not isinstance(payload, list):
            return []
        return sorted(item["name"] for item in payload if item.get("type") == "file")

    # -- escrita (compare-and-swap) ---------------------------------------- #

    def write_bytes(self, path: str, content: bytes, *, sha: str | None, message: str) -> str:
        """Grava e devolve o novo ``sha``.

        Passar ``sha=None`` significa "só crie se não existir": se o arquivo
        existir, o GitHub recusa. Passar o ``sha`` lido significa "substitua,
        desde que ninguém tenha escrito antes de mim".
        """
        body: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(content).decode("ascii"),
            "branch": self.branch,
        }
        if sha is not None:
            body["sha"] = sha

        response = self.client.request(
            "PUT",
            f"/repos/{self.repo}/contents/{path}",
            json=body,
            expect_conflict=True,
        )
        assert response is not None
        return response.json()["content"]["sha"]

    def write_json(
        self, path: str, content: dict[str, Any], *, sha: str | None, message: str
    ) -> str:
        raw = (json.dumps(content, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        return self.write_bytes(path, raw, sha=sha, message=message)

    def write_text(self, path: str, text: str, *, sha: str | None, message: str) -> str:
        return self.write_bytes(path, text.encode("utf-8"), sha=sha, message=message)

    def delete(self, path: str, *, sha: str, message: str) -> None:
        self.client.request(
            "DELETE",
            f"/repos/{self.repo}/contents/{path}",
            json={"message": message, "sha": sha, "branch": self.branch},
            expect_conflict=True,
        )

    # -- conveniências do domínio ------------------------------------------ #

    def claim(self, path: str, content: dict[str, Any], *, sha: str | None, message: str) -> str:
        """Escrita que só vale se o arquivo estiver exatamente como foi lido.

        Existe para deixar a intenção explícita no ponto de uso: ``claim`` é o
        que o serviço de sessão chama para pegar o lock, e o ``RemoteConflict``
        que sai daqui significa uma coisa só — outra pessoa chegou primeiro.
        """
        try:
            return self.write_json(path, content, sha=sha, message=message)
        except RemoteConflict as exc:
            raise RemoteConflict(
                "Outra pessoa mexeu neste mundo no mesmo instante. Tente de novo."
            ) from exc
