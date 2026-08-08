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
from .adapters.settings import Settings, SettingsStore, resolve_all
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
        settings_store: SettingsStore | None = None,
    ) -> None:
        self.registry = registry or WorldRegistry()
        self.token_store = token_store or default_token_store()
        self.settings_store = settings_store or SettingsStore()
        self._explicit = {"zomboid_dir": zomboid_dir}
        self._client: GitHubClient | None = None
        self._login: str | None = None
        self.apply_settings(self.settings_store.load(), persist=False)

    # ------------------------------------------------------------------ #
    # Configurações
    # ------------------------------------------------------------------ #

    def apply_settings(self, settings: Settings, *, persist: bool = True) -> None:
        """Monta (ou remonta) as peças que dependem de caminhos.

        Chamado no boot e de novo quando o usuário salva a tela de
        configurações — trocar a pasta Zomboid tem que valer na hora, sem
        exigir que ele reabra o app.
        """
        if persist:
            self.settings_store.save(settings)
        self.settings = settings
        self.overrides = resolve_all(settings, explicit=self._explicit)

        self.folder = ZomboidFolder(self.overrides["zomboid_dir"].path)
        self.launcher = SteamLauncher(
            game_dir=self.overrides["game_dir"].path,
            steam_root=self.overrides["steam_root"].path,
        )

    @property
    def work_dir(self) -> Path | None:
        """Onde o empacotamento monta os volumes. ``None`` = ao lado do save."""
        return self.overrides["work_dir"].path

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
        self._login = None

    def current_user(self) -> str | None:
        """O login do GitHub, consultado uma vez por sessão.

        Era uma requisição a cada chamada — e como a janela pergunta isso em
        cliques de botão, cada pergunta era uma pausa na interface.
        """
        if self._login is not None:
            return self._login
        try:
            response = self.client().request("GET", "/user")
        except PzShareError:
            return None
        self._login = response.json()["login"] if response else None
        return self._login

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
        for name, repo in links.items():
            if name in locals_by_name:
                continue
            # O registro pode ter guardado a grafia da pasta do save (`eu_,_x`)
            # enquanto o mundo aparece pelo nome do servidor (`eu , x`) — era
            # assim que o app gravava antes de distinguir os dois. Resolver o
            # nome pelo disco antes de desistir evita listar o mesmo mundo duas
            # vezes, uma delas como se estivesse só na nuvem.
            local = self.folder.find_world(name)
            if local is not None and local.name in locals_by_name:
                continue
            entries.append(WorldEntry(name=name, repo=repo, local=None))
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
        repo = links.get(world_name)
        if repo is not None:
            return repo
        # As versões anteriores gravavam o registro com o nome da pasta do save,
        # achando que era o nome do servidor. Quem vinculou um mundo naquela
        # época perderia o vínculo aqui — e o app ofereceria publicar de novo,
        # criando um segundo repositório para o mesmo mundo.
        if world is not None and world.save_dir.name != world_name:
            return links.get(world.save_dir.name)
        return None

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

    def unlink_world(self, world_name: str) -> None:
        """Solta o mundo do repositório, sem apagar nada.

        Precisa limpar **dois** lugares: o registro deste computador e o
        ``state.json`` gravado dentro do próprio save. O segundo tem prioridade
        em ``_repo_for`` justamente porque viaja junto com o mundo — limpar só
        o registro deixaria o vínculo de pé e o usuário sem entender por quê.

        O save, as configs e o repositório no GitHub ficam onde estão.
        """
        self.registry.unlink(world_name)
        world = self.folder.find_world(world_name)
        if world is not None and world.save_present:
            self.folder.clear_state(world)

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
            work_dir=self.work_dir,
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
