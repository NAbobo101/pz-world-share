"""Um GitHub de mentira, servido por ``httpx.MockTransport``.

Implementa só o que o app usa — contents, repos, releases e assets — mas
implementa o comportamento que **importa**: o ``sha`` como compare-and-swap.
Sem isso não dá para testar o lock, que é a peça que impede duas pessoas de
hospedarem o mesmo mundo e uma perder a sessão.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any

import httpx


class FakeGitHub:
    """Estado de um GitHub inteiro num dicionário."""

    def __init__(self, login: str = "joao") -> None:
        self.login = login
        self.logins_by_token: dict[str, str] = {}
        """Token -> login. É o que permite simular duas pessoas no mesmo repositório."""
        self.repos: dict[str, dict[str, Any]] = {}
        self.files: dict[tuple[str, str], bytes] = {}
        self.releases: dict[tuple[str, str], dict[str, Any]] = {}
        self.assets: dict[int, bytes] = {}
        self._next_id = 1
        self.upload_calls = 0
        self.fail_next_uploads = 0
        """Quantos uploads devem falhar com 502 antes de passar — para testar retentativa."""
        self.oversized_files: set[tuple[str, str]] = set()
        """Arquivos que o fake responde como > 1 MB, com `content` vazio, igual ao GitHub."""

    # -- utilidades -------------------------------------------------------- #

    def _id(self) -> int:
        value = self._next_id
        self._next_id += 1
        return value

    @staticmethod
    def blob_sha(content: bytes) -> str:
        """O mesmo sha1 de blob que o git calcula — é o que a Contents API devolve."""
        header = f"blob {len(content)}\0".encode()
        return hashlib.sha1(header + content).hexdigest()

    def put_file(self, repo: str, path: str, content: bytes) -> None:
        self.files[(repo, path)] = content

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=self.transport(), follow_redirects=True)

    # -- roteamento -------------------------------------------------------- #

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method

        if path == "/user" and method == "GET":
            return _json(200, {"login": self._login_for(request)})

        if path == "/user/repos" and method == "POST":
            return self._create_repo(request)

        if match := re.fullmatch(r"/repos/([^/]+/[^/]+)", path):
            return self._get_repo(match.group(1))

        if match := re.fullmatch(r"/repos/([^/]+/[^/]+)/contents/(.+)", path):
            return self._contents(method, match.group(1), match.group(2), request)

        if match := re.fullmatch(r"/repos/([^/]+/[^/]+)/releases", path):
            return self._releases(method, match.group(1), request)

        if match := re.fullmatch(r"/repos/([^/]+/[^/]+)/releases/tags/(.+)", path):
            return self._release_by_tag(match.group(1), match.group(2))

        if match := re.fullmatch(r"/repos/([^/]+/[^/]+)/releases/(\d+)", path):
            return self._delete_release(method, match.group(1), int(match.group(2)))

        if match := re.fullmatch(r"/repos/([^/]+/[^/]+)/releases/(\d+)/assets", path):
            return self._upload_asset(match.group(1), int(match.group(2)), request)

        if match := re.fullmatch(r"/repos/([^/]+/[^/]+)/releases/assets/(\d+)", path):
            return self._asset(method, match.group(1), int(match.group(2)), request)

        return _json(404, {"message": f"rota não implementada no fake: {method} {path}"})

    # -- repos ------------------------------------------------------------- #

    def _login_for(self, request: httpx.Request) -> str:
        """Quem está falando, deduzido do token — igual ao GitHub de verdade."""
        header = request.headers.get("authorization", "")
        token = header.removeprefix("Bearer ").strip()
        return self.logins_by_token.get(token, self.login)

    def _create_repo(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        full = f"{self._login_for(request)}/{body['name']}"
        if full in self.repos:
            return _json(422, {"message": "name already exists on this account"})
        self.repos[full] = {
            "full_name": full,
            "private": body.get("private", True),
            "default_branch": "main",
        }
        return _json(201, self.repos[full])

    def _get_repo(self, repo: str) -> httpx.Response:
        if repo not in self.repos:
            return _json(404, {"message": "Not Found"})
        return _json(200, self.repos[repo])

    # -- contents ---------------------------------------------------------- #

    def _contents(
        self, method: str, repo: str, path: str, request: httpx.Request
    ) -> httpx.Response:
        if method == "GET":
            return self._read_contents(repo, path)
        if method == "PUT":
            return self._write_contents(repo, path, request)
        if method == "DELETE":
            return self._delete_contents(repo, path, request)
        return _json(405, {"message": "método não suportado"})

    def _read_contents(self, repo: str, path: str) -> httpx.Response:
        content = self.files.get((repo, path))
        if content is not None:
            oversized = (repo, path) in self.oversized_files
            return _json(
                200,
                {
                    "name": path.rsplit("/", 1)[-1],
                    "path": path,
                    "sha": self.blob_sha(content),
                    "size": 2_000_000 if oversized else len(content),
                    "type": "file",
                    "content": "" if oversized else base64.b64encode(content).decode(),
                    "encoding": "base64",
                },
            )

        prefix = path.rstrip("/") + "/"
        children = [p for (r, p) in self.files if r == repo and p.startswith(prefix)]
        if children:
            return _json(
                200,
                [
                    {
                        "name": child[len(prefix) :],
                        "path": child,
                        "type": "file",
                        "sha": self.blob_sha(self.files[(repo, child)]),
                        "size": len(self.files[(repo, child)]),
                    }
                    for child in sorted(children)
                ],
            )
        return _json(404, {"message": "Not Found"})

    def _write_contents(self, repo: str, path: str, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        existing = self.files.get((repo, path))
        given_sha = body.get("sha")

        # O compare-and-swap: o coração do lock de host.
        if existing is None and given_sha is not None:
            return _json(422, {"message": "sha informado para arquivo que não existe"})
        if existing is not None:
            if given_sha is None:
                return _json(422, {"message": "sha is required to update an existing file"})
            if given_sha != self.blob_sha(existing):
                return _json(409, {"message": "is at another sha but expected"})

        content = base64.b64decode(body["content"])
        self.files[(repo, path)] = content
        return _json(
            200 if existing else 201,
            {"content": {"path": path, "sha": self.blob_sha(content), "size": len(content)}},
        )

    def _delete_contents(self, repo: str, path: str, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        existing = self.files.get((repo, path))
        if existing is None:
            return _json(404, {"message": "Not Found"})
        if body.get("sha") != self.blob_sha(existing):
            return _json(409, {"message": "sha não confere"})
        del self.files[(repo, path)]
        return _json(200, {"commit": {}})

    # -- releases ---------------------------------------------------------- #

    def _releases(self, method: str, repo: str, request: httpx.Request) -> httpx.Response:
        if method == "GET":
            found = [r for (rep, _), r in self.releases.items() if rep == repo]
            return _json(200, found)
        body = json.loads(request.content)
        tag = body["tag_name"]
        if (repo, tag) in self.releases:
            return _json(422, {"message": "already_exists"})
        release = {
            "id": self._id(),
            "tag_name": tag,
            "name": body.get("name", tag),
            "body": body.get("body", ""),
            "assets": [],
        }
        self.releases[(repo, tag)] = release
        return _json(201, release)

    def _release_by_tag(self, repo: str, tag: str) -> httpx.Response:
        release = self.releases.get((repo, tag))
        if release is None:
            return _json(404, {"message": "Not Found"})
        return _json(200, release)

    def _delete_release(self, method: str, repo: str, release_id: int) -> httpx.Response:
        if method != "DELETE":
            return _json(405, {"message": "método não suportado"})
        for key, release in list(self.releases.items()):
            if key[0] == repo and release["id"] == release_id:
                del self.releases[key]
                return httpx.Response(204)
        return _json(404, {"message": "Not Found"})

    def _find_release(self, repo: str, release_id: int) -> dict[str, Any] | None:
        for (rep, _), release in self.releases.items():
            if rep == repo and release["id"] == release_id:
                return release
        return None

    def _upload_asset(self, repo: str, release_id: int, request: httpx.Request) -> httpx.Response:
        self.upload_calls += 1
        if self.fail_next_uploads > 0:
            self.fail_next_uploads -= 1
            return _json(502, {"message": "Bad Gateway"})

        release = self._find_release(repo, release_id)
        if release is None:
            return _json(404, {"message": "Not Found"})

        name = request.url.params.get("name")
        if any(a["name"] == name for a in release["assets"]):
            return _json(422, {"message": "already_exists"})

        content = request.content
        asset_id = self._id()
        self.assets[asset_id] = content
        release["assets"].append({"id": asset_id, "name": name, "size": len(content)})
        return _json(201, release["assets"][-1])

    def _asset(
        self, method: str, repo: str, asset_id: int, request: httpx.Request
    ) -> httpx.Response:
        if method == "DELETE":
            self.assets.pop(asset_id, None)
            for (rep, _), release in self.releases.items():
                if rep == repo:
                    release["assets"] = [a for a in release["assets"] if a["id"] != asset_id]
            return httpx.Response(204)

        content = self.assets.get(asset_id)
        if content is None:
            return _json(404, {"message": "Not Found"})
        return httpx.Response(200, content=content)


def _json(status: int, payload: Any) -> httpx.Response:
    return httpx.Response(status, json=payload)
