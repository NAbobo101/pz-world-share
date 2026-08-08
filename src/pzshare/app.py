"""Raiz de composição: é aqui, e só aqui, que as peças concretas são escolhidas.

Todo o resto do app fala com Protocols. Este módulo é o único que sabe que o
índice é o GitHub, que o compressor é zstd e que o jogo sobe pela Steam — o que
significa que trocar qualquer um deles é mexer num arquivo só.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import __version__, layout
from .adapters.archive import ZstdTarArchiver
from .adapters.gh_auth import DeviceFlow, default_token_store
from .adapters.gh_client import GitHubClient
from .adapters.gh_index import GitHubIndex
from .adapters.gh_releases import GitHubReleases
from .adapters.registry import WorldRegistry, parse_repo
from .adapters.steam_launcher import SteamLauncher
from .adapters.zomboid_paths import ZomboidFolder
from .domain.errors import AuthError, PzShareError, WorldNotFound
from .domain.models import LocalWorld
from .services.session_service import SessionService
from .services.sync_service import SyncService, WorldStatus


@dataclass(frozen=True, slots=True)
class WorldEntry:
    """Uma linha da tela inicial, antes de qualquer consulta à rede."""

    name: str
    repo: str | None
    local: LocalWorld | None

    @property
    def is_linked(self) -> bool:
        return self.repo is not None


class App:
    """O app inteiro, montado. A UI e a CLI conversam só com esta classe."""

    def __init__(
        self,
        *,
        zomboid_dir: Path | None = None,
        registry: WorldRegistry | None = None,
        token_store=None,
    ) -> None:
        self.folder = ZomboidFolder(zomboid_dir)
        self.registry = registry or WorldRegistry()
        self.token_store = token_store or default_token_store()
        self.launcher = SteamLauncher()
        self._client: GitHubClient | None = None

    # ------------------------------------------------------------------ #
    # Sessão do GitHub
    # ------------------------------------------------------------------ #

    @property
    def is_signed_in(self) -> bool:
        return bool(self.token_store.get_token())

    def client(self) -> GitHubClient:
        if self._client is None:
            token = self.token_store.get_token()
            if not token:
                raise AuthError("Entre no GitHub para sincronizar mundos.")
            self._client = GitHubClient(token)
        return self._client

    def sign_in_start(self) -> tuple[DeviceFlow, object]:
        flow = DeviceFlow()
        return flow, flow.start()

    def sign_in_finish(self, flow: DeviceFlow, code, *, should_stop=lambda: False) -> str:
        token = flow.poll(code, should_stop=should_stop)
        self.token_store.set_token(token)
        self._client = None
        return token

    def sign_in_with_token(self, token: str) -> None:
        """Plano B para quem prefere colar um Personal Access Token."""
        probe = GitHubClient(token.strip())
        probe.request("GET", "/user")  # falha alto se o token não presta
        self.token_store.set_token(token.strip())
        self._client = None

    def sign_out(self) -> None:
        self.token_store.clear_token()
        self._client = None

    def current_user(self) -> str | None:
        try:
            response = self.client().request("GET", "/user")
        except PzShareError:
            return None
        return response.json()["login"] if response else None

    # ------------------------------------------------------------------ #
    # Mundos
    # ------------------------------------------------------------------ #

    def list_worlds(self) -> list[WorldEntry]:
        """Mundos do disco mais os que só existem na nuvem, sem tocar na rede."""
        locals_by_name = {w.name: w for w in self.folder.list_worlds()}
        links = {k.world_name: k.repo for k in self.registry.all()}

        entries = [
            WorldEntry(name=name, repo=self._repo_for(name, links), local=world)
            for name, world in locals_by_name.items()
        ]
        entries += [
            WorldEntry(name=name, repo=repo, local=None)
            for name, repo in links.items()
            if name not in locals_by_name
        ]
        return sorted(entries, key=lambda e: e.name.lower())

    def _repo_for(self, world_name: str, links: dict[str, str] | None = None) -> str | None:
        """O vínculo gravado no save vence o registro local — ele viaja com o mundo."""
        world = self.folder.find_world(world_name)
        if world is not None:
            state = self.folder.read_state(world)
            if state is not None:
                return state.repo
        if links is None:
            links = {k.world_name: k.repo for k in self.registry.all()}
        return links.get(world_name)

    def add_by_link(self, link: str) -> WorldEntry:
        """Vincula um repositório colado pelo usuário e descobre que mundo é.

        Não baixa nada: só lê o manifesto para saber o nome do mundo e registrar
        o vínculo. Baixar 2 GB é decisão do usuário, na tela seguinte.
        """
        repo = parse_repo(link)
        index = GitHubIndex(self.client(), repo)
        if not index.repo_exists():
            raise WorldNotFound(
                f"Não consegui abrir {repo}. Se o repositório for privado, peça acesso "
                "a quem o criou."
            )
        index.default_branch()

        raw, _ = index.read_json(layout.MANIFEST_PATH)
        if raw is None:
            raise WorldNotFound(f"{repo} existe, mas ainda não tem nenhum mundo publicado.")
        name = str(raw.get("server_name") or "").strip()
        if not name:
            raise PzShareError(f"O manifest.json de {repo} não diz a que mundo pertence.")

        self.registry.link(name, repo)
        return WorldEntry(name=name, repo=repo, local=self.folder.find_world(name))

    # ------------------------------------------------------------------ #
    # Serviços por mundo
    # ------------------------------------------------------------------ #

    def sync_for(self, world_name: str, repo: str | None = None) -> SyncService:
        target = repo or self._repo_for(world_name)
        if target is None:
            # Mundo local ainda não publicado: o repositório sugerido é onde ele
            # nasceria, e só é criado de fato se o usuário mandar publicar.
            target = f"{self.current_user() or 'me'}/{layout.repo_name_for(world_name)}"
        client = self.client()
        return SyncService(
            self.folder,
            GitHubIndex(client, target),
            GitHubReleases(client, target),
            ZstdTarArchiver(),
            app_version=__version__,
        )

    def session_for(self, world_name: str, repo: str | None = None) -> SessionService:
        return SessionService(
            self.sync_for(world_name, repo),
            self.folder,
            self.launcher,
            app_version=__version__,
        )

    def status_of(self, world_name: str, repo: str | None = None) -> WorldStatus:
        return self.sync_for(world_name, repo).status(world_name)

    def remember_after_publish(self, world_name: str, sync: SyncService) -> None:
        """Depois de um ``init``, o repositório real pode diferir do sugerido."""
        self.registry.link(world_name, sync.index.repo)
