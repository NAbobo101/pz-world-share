"""Cliente HTTP compartilhado da API do GitHub.

Concentra o que todo adaptador de GitHub precisa e ninguém quer repetir:
cabeçalhos, tradução de status em erros do domínio, e retentativa com espera
progressiva. A retentativa importa mais aqui do que num app comum — um upload de
1 GB que morre num 502 no minuto oito não pode simplesmente desistir.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Any

import httpx

from ..domain.errors import AuthError, PzShareError, RemoteConflict

API_ROOT = "https://api.github.com"
UPLOAD_ROOT = "https://uploads.github.com"
API_VERSION = "2022-11-28"

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 5
TIMEOUT = httpx.Timeout(connect=15.0, read=120.0, write=None, pool=15.0)


class GitHubError(PzShareError):
    """Erro devolvido pela API que o app não sabe tratar de forma específica."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"GitHub respondeu {status}: {message}")
        self.status = status


def _describe(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text[:200] or response.reason_phrase
    message = payload.get("message", response.reason_phrase)
    errors = payload.get("errors")
    if errors:
        details = "; ".join(str(e.get("message") or e) for e in errors)
        return f"{message} ({details})"
    return str(message)


class GitHubClient:
    """Sessão autenticada. Um por token; compartilhado pelos adaptadores."""

    def __init__(self, token: str, *, client: httpx.Client | None = None) -> None:
        if not token:
            raise AuthError("Nenhum token do GitHub configurado.")
        self._token = token
        self._client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)

    def stream(self, method: str, url: str, **kwargs: Any):
        """Resposta em fluxo, para baixar volumes sem carregá-los na memória."""
        return self._client.stream(method, url, **kwargs)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def headers(self, **extra: str) -> dict[str, str]:
        base = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "pzshare",
        }
        base.update(extra)
        return base

    # -- chamadas ---------------------------------------------------------- #

    def request(
        self,
        method: str,
        url: str,
        *,
        json: Any | None = None,
        content: Any | None = None,
        headers: dict[str, str] | None = None,
        allow_404: bool = False,
        expect_conflict: bool = False,
    ) -> httpx.Response | None:
        """Faz a chamada e traduz o resultado.

        ``allow_404`` devolve ``None`` em vez de levantar — é como "não existe"
        chega aos adaptadores, já que a API usa 404 para arquivo ausente,
        repositório ausente e release ausente.

        ``content`` pode ser uma função sem argumentos que devolve o corpo. Use
        essa forma para corpos gerados em fluxo: a retentativa reconstrói o
        gerador, e sem isso a segunda tentativa de um upload de 1,9 GB enviaria
        um corpo vazio sobre um gerador já esgotado.
        """
        full = url if url.startswith("http") else f"{API_ROOT}{url}"
        response = self._send(method, full, json=json, content=content, headers=headers)

        if response.status_code == 404 and allow_404:
            return None
        if response.status_code == 401:
            raise AuthError("Token do GitHub inválido ou expirado. Entre de novo.")
        if response.status_code in (409, 422) and expect_conflict:
            raise RemoteConflict(_describe(response))
        if response.status_code >= 400:
            raise GitHubError(response.status_code, _describe(response))
        return response

    def _send(
        self,
        method: str,
        url: str,
        *,
        json: Any | None,
        content: Any | None,
        headers: dict[str, str] | None,
    ) -> httpx.Response:
        last: httpx.Response | None = None
        for attempt in range(MAX_ATTEMPTS):
            body = content() if callable(content) else content
            try:
                response = self._client.request(
                    method,
                    url,
                    json=json,
                    content=body,
                    headers=self.headers(**(headers or {})),
                )
            except httpx.TransportError as exc:
                if attempt == MAX_ATTEMPTS - 1:
                    raise PzShareError(f"Falha de rede ao falar com o GitHub: {exc}") from exc
                time.sleep(_backoff(attempt))
                continue

            if response.status_code not in RETRY_STATUSES or attempt == MAX_ATTEMPTS - 1:
                return response

            last = response
            time.sleep(_retry_after(response) or _backoff(attempt))
        assert last is not None
        return last


def _backoff(attempt: int) -> float:
    """Espera exponencial com jitter, para não sincronizar retentativas."""
    return min(2**attempt, 30) + random.random()


def _retry_after(response: httpx.Response) -> float | None:
    """O GitHub diz quanto esperar quando estoura o limite de requisições."""
    for header in ("retry-after", "x-ratelimit-reset"):
        value = response.headers.get(header)
        if not value:
            continue
        try:
            seconds = float(value)
        except ValueError:
            continue
        if header == "x-ratelimit-reset":
            seconds = max(0.0, seconds - time.time())
        return min(seconds, 60.0)
    return None


def paginate(client: GitHubClient, url: str) -> list[dict[str, Any]]:
    """Segue os cabeçalhos ``Link`` até acabar. Releases antigas passam de uma página."""
    items: list[dict[str, Any]] = []
    next_url: str | None = url
    while next_url:
        response = client.request("GET", next_url)
        assert response is not None
        items.extend(response.json())
        next_url = response.links.get("next", {}).get("url")
    return items


ProgressCallback = Callable[[str, float], None]
