"""Login no GitHub por Device Flow, e onde o token fica guardado.

Device Flow em vez de pedir um Personal Access Token porque os amigos do João
não vão querer navegar até *Developer settings* para jogar Zomboid: o app mostra
um código de oito caracteres, a pessoa cola em github.com/login/device e pronto.

O ``CLIENT_ID`` de um OAuth App não é segredo — ele aparece na URL de qualquer
fluxo OAuth. O Device Flow foi desenhado justamente para clientes que não
conseguem guardar segredo, que é o caso de um ``.exe`` na máquina do usuário.
"""

from __future__ import annotations

import contextlib
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import build_info
from ..domain.errors import AuthError

DEVICE_CODE_URL = "https://github.com/login/device/code"
ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"

CLIENT_ID = build_info.CLIENT_ID
"""O ``client_id`` do OAuth App, carimbado no build ou vindo do ambiente.

Enquanto estiver vazio, o app cai no caminho do token pessoal — que é clicável,
mas tem três passos a mais. Veja ``pzshare.build_info`` para o porquê de não ser
lido direto de ``os.environ``.
"""

SCOPE = "repo"
"""Necessário para criar o repositório do mundo e publicar releases nele."""

NEW_TOKEN_URL = (
    "https://github.com/settings/tokens/new"
    "?description=PZ%20World%20Share"
    f"&scopes={SCOPE}"
)
"""Página de criação de token **já com o escopo marcado**.

Existe porque "cole um Personal Access Token" é uma instrução inútil para quem
não é programador. Com esta URL o caminho vira: clicar, gerar, copiar, colar —
sem precisar entender o que é um escopo nem caçar a opção certa numa lista de
trinta caixinhas.
"""

SERVICE_NAME = "pzshare"
ACCOUNT_NAME = "github-token"


@dataclass(frozen=True, slots=True)
class DeviceCode:
    """O que a UI precisa mostrar enquanto espera o usuário autorizar."""

    device_code: str
    user_code: str
    verification_uri: str
    interval: int
    expires_in: int


# --------------------------------------------------------------------------- #
# Guarda do token
# --------------------------------------------------------------------------- #


class KeyringTokenStore:
    """Cofre do sistema: Credential Manager no Windows, Keychain no macOS."""

    def __init__(self) -> None:
        import keyring  # import tardio: a lib puxa backends pesados

        self._keyring = keyring

    def get_token(self) -> str | None:
        return self._keyring.get_password(SERVICE_NAME, ACCOUNT_NAME)

    def set_token(self, token: str) -> None:
        self._keyring.set_password(SERVICE_NAME, ACCOUNT_NAME, token)

    def clear_token(self) -> None:
        # "já não existe" levanta coisas diferentes em cada backend
        with contextlib.suppress(Exception):
            self._keyring.delete_password(SERVICE_NAME, ACCOUNT_NAME)


class FileTokenStore:
    """Plano B para quando não há cofre — servidor Linux sem sessão gráfica, por exemplo.

    Modo 0600. É pior que o cofre do sistema e por isso só entra quando o
    keyring não está disponível.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path.home() / ".config" / "pzshare" / "token"

    def get_token(self) -> str | None:
        try:
            token = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return token or None

    def set_token(self, token: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        self.path.chmod(0o600)
        self.path.write_text(token, encoding="utf-8")

    def clear_token(self) -> None:
        self.path.unlink(missing_ok=True)


def default_token_store():
    """O cofre do sistema quando existe; arquivo protegido quando não."""
    env_token_path = os.environ.get("PZSHARE_TOKEN_FILE")
    if env_token_path:
        return FileTokenStore(Path(env_token_path))
    try:
        store = KeyringTokenStore()
        store.get_token()  # força o backend a se resolver agora, não no meio de um upload
        return store
    except Exception:
        return FileTokenStore()


# --------------------------------------------------------------------------- #
# Device Flow
# --------------------------------------------------------------------------- #


class DeviceFlow:
    """As duas metades do Device Flow: pedir o código e esperar a autorização."""

    def __init__(self, client_id: str = CLIENT_ID, *, client: httpx.Client | None = None) -> None:
        self.client_id = client_id
        self._client = client or httpx.Client(timeout=30.0)

    def start(self) -> DeviceCode:
        if not self.client_id:
            raise AuthError(
                "Este build não tem um OAuth App configurado. Cole um token do GitHub "
                "nas configurações, ou defina PZSHARE_CLIENT_ID."
            )
        response = self._client.post(
            DEVICE_CODE_URL,
            data={"client_id": self.client_id, "scope": SCOPE},
            headers={"Accept": "application/json"},
        )
        response.raise_for_status()
        payload = response.json()
        if "device_code" not in payload:
            raise AuthError(f"O GitHub recusou o pedido de login: {payload}")
        return DeviceCode(
            device_code=payload["device_code"],
            user_code=payload["user_code"],
            verification_uri=payload["verification_uri"],
            interval=int(payload.get("interval", 5)),
            expires_in=int(payload.get("expires_in", 900)),
        )

    def poll(self, code: DeviceCode, *, should_stop=lambda: False) -> str:
        """Espera o usuário autorizar no navegador. Devolve o token.

        Respeita ``slow_down``: pisar no acelerador aqui faz o GitHub bloquear o
        fluxo inteiro.
        """
        interval = code.interval
        deadline = time.monotonic() + code.expires_in

        while time.monotonic() < deadline:
            if should_stop():
                raise AuthError("Login cancelado.")
            time.sleep(interval)

            response = self._client.post(
                ACCESS_TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "device_code": code.device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                headers={"Accept": "application/json"},
            )
            payload = response.json()

            if token := payload.get("access_token"):
                return token

            error = payload.get("error")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval = int(payload.get("interval", interval + 5))
                continue
            if error == "expired_token":
                raise AuthError("O código expirou. Comece o login de novo.")
            if error == "access_denied":
                raise AuthError("Autorização negada no GitHub.")
            raise AuthError(f"Falha no login: {payload.get('error_description', error)}")

        raise AuthError("O código expirou. Comece o login de novo.")

    def close(self) -> None:
        self._client.close()
