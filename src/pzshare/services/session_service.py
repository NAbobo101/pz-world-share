"""O ciclo de uma sessão hospedada: travar, jogar, publicar, destravar.

O ponto delicado é o lock. Ele não é um aviso na tela — é uma escrita
compare-and-swap no ``lock.json`` do repositório. Duas pessoas que apertam
"Hospedar" no mesmo minuto leem o mesmo ``sha``; a primeira que escrever ganha,
e a segunda leva um 409 do GitHub e é barrada. Sem servidor no meio, sem
combinar nada no grupo.

O outro ponto é a ordem ao encerrar: **publicar primeiro, destravar depois**. Se
destravasse antes, alguém poderia pegar o mundo enquanto o upload de 2 GB ainda
está subindo, e jogar por cima de uma versão que está prestes a ser substituída.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .. import layout
from ..adapters.zomboid_paths import ZomboidFolder
from ..domain.errors import LockHeldError, MissingMods, PzShareError, WorldNotFound
from ..domain.models import FREE_LOCK, LOCK_STALE_AFTER, Lock, Manifest
from ..domain.sync_decision import SyncAction
from ..ports import GameLauncher, ProgressFn, no_progress
from .mods_service import ModCheck, check_mods
from .sync_service import SyncService, WorldStatus, require_config


@dataclass(frozen=True, slots=True)
class HostSession:
    """Uma sessão em andamento. Guarda o ``sha`` do lock para poder devolvê-lo."""

    world_name: str
    holder: str
    started_at: datetime
    lock_sha: str
    base_version: int

    def elapsed(self, now: datetime) -> timedelta:
        return now - self.started_at


@dataclass(frozen=True, slots=True)
class InterruptedSession:
    """Um lock nosso, deixado para trás por um app que morreu no meio."""

    lock: Lock
    lock_sha: str
    local_is_dirty: bool

    @property
    def has_unpublished_progress(self) -> bool:
        return self.local_is_dirty


class SessionService:
    """Orquestra o que acontece entre apertar "Hospedar" e o mundo voltar para a nuvem."""

    def __init__(
        self,
        sync: SyncService,
        folder: ZomboidFolder,
        launcher: GameLauncher,
        *,
        app_version: str = "0.1.0",
    ) -> None:
        self.sync = sync
        self.folder = folder
        self.launcher = launcher
        self.app_version = app_version

    # ------------------------------------------------------------------ #
    # Antes de hospedar
    # ------------------------------------------------------------------ #

    def check_mods(self, world_name: str) -> ModCheck:
        world = self.folder.find_world(world_name)
        if world is None:
            raise WorldNotFound(f"O mundo '{world_name}' não está neste computador.")
        # Sem o `.ini` não há lista de mods para conferir, e "nenhum mod exigido"
        # é indistinguível de "nenhum mod encontrado". Deixar passar aqui seria
        # abrir o mundo sem os itens da Workshop — o cenário que apaga
        # construções — achando que estava tudo certo.
        require_config(world, self.folder)
        return check_mods(world, self.launcher.installed_workshop_ids())

    def prepare(self, world_name: str, *, progress: ProgressFn = no_progress) -> WorldStatus:
        """Deixa o disco pronto para hospedar: sincroniza e confere os mods.

        Não pega o lock ainda. Baixar 2 GB pode levar meia hora, e segurar o
        mundo travado durante o download tiraria dos outros a chance de jogar
        por um tempo em que ninguém está jogando.
        """
        status = self.sync.status(world_name)

        if status.plan.action is SyncAction.CONFLICT:
            raise PzShareError(status.plan.reason)
        if status.plan.action is SyncAction.PULL:
            self.sync.pull(world_name, progress=progress)
            status = self.sync.status(world_name)
        elif status.plan.action is SyncAction.NOTHING:
            raise WorldNotFound(f"Não há mundo '{world_name}' nem aqui nem no repositório.")

        check = self.check_mods(world_name)
        if not check.ok:
            raise MissingMods(check.missing)
        return status

    # ------------------------------------------------------------------ #
    # O lock
    # ------------------------------------------------------------------ #

    def inspect_lock(self, now: datetime | None = None) -> tuple[Lock | None, str | None, bool]:
        """``(lock, sha, está_abandonado)``."""
        lock, sha = self.sync.read_lock()
        moment = now or datetime.now(UTC)
        return lock, sha, bool(lock and lock.is_stale(moment, LOCK_STALE_AFTER))

    def find_interrupted_session(
        self, world_name: str, *, status: WorldStatus | None = None, me: str | None = None
    ) -> InterruptedSession | None:
        """Detecta um lock nosso sobrando de um app que caiu.

        Sem isto, quem tivesse o app fechado à força ficaria com o mundo travado
        em seu próprio nome e sem saber como devolvê-lo.

        ``status`` e ``me`` existem para quem já pagou essas chamadas — a tela de
        detalhe do mundo busca o status de qualquer jeito, e refazer a consulta
        aqui seria duas idas ao GitHub para reler exatamente o mesmo estado.
        """
        current = status or self.sync.status(world_name)
        lock, sha = current.lock, current.lock_sha
        if lock is None or sha is None:
            return None
        if lock.holder != (me if me is not None else self.sync.who()):
            return None

        dirty = current.plan.action in (SyncAction.PUSH, SyncAction.CONFLICT)
        return InterruptedSession(lock=lock, lock_sha=sha, local_is_dirty=dirty)

    def acquire(self, world_name: str, *, force: bool = False) -> HostSession:
        """Pega o lock. Levanta ``LockHeldError`` se outra pessoa estiver hospedando.

        ``force`` só deve chegar aqui depois de o usuário confirmar na tela que
        o lock parece abandonado — o app nunca decide isso sozinho.
        """
        now = datetime.now(UTC)
        lock, sha, stale = self.inspect_lock(now)
        me = self.sync.who()

        if lock is not None and lock.holder != me and not (force and stale):
            raise LockHeldError(lock.holder, lock.since.strftime("%d/%m %H:%M UTC"))

        manifest, _ = self.sync.read_manifest()
        version = manifest.world_version if manifest else 0

        mine = Lock(holder=me, since=now, world_version=version, app_version=self.app_version)
        new_sha = self.sync.index.claim(
            layout.LOCK_PATH, mine.to_json(), sha=sha, message=f"{me} está hospedando"
        )
        return HostSession(
            world_name=world_name,
            holder=me,
            started_at=now,
            lock_sha=new_sha,
            base_version=version,
        )

    def release(self, session: HostSession) -> None:
        """Devolve o mundo para o grupo."""
        _, current_sha = self.sync.read_lock()
        self.sync.index.write_json(
            layout.LOCK_PATH,
            FREE_LOCK,
            sha=current_sha or session.lock_sha,
            message=f"{session.holder} encerrou a sessão",
        )

    # ------------------------------------------------------------------ #
    # A sessão inteira
    # ------------------------------------------------------------------ #

    def host(
        self,
        world_name: str,
        *,
        force: bool = False,
        progress: ProgressFn = no_progress,
        on_game_started=None,
    ) -> Manifest | None:
        """Do clique em "Hospedar" até o mundo estar de volta na nuvem.

        Devolve o manifesto publicado, ou ``None`` se ninguém jogou nada — sair
        do jogo sem abrir o mundo não deve gerar uma versão nova nem poluir o log.
        """
        self.prepare(world_name, progress=progress)
        session = self.acquire(world_name, force=force)

        try:
            progress("Abrindo o Project Zomboid…", -1.0)
            self.launcher.run_and_wait(on_started=on_game_started)
            progress("O jogo fechou. Salvando o mundo…", -1.0)
            return self.finish(session, progress=progress)
        except BaseException:
            # O jogo não subiu, ou o usuário cancelou: devolver o lock é o certo,
            # porque nada foi jogado. Se o upload é que falhou, quem trata é
            # `finish`, que mantém o lock de propósito.
            self._release_quietly(session)
            raise

    def finish(
        self, session: HostSession, *, progress: ProgressFn = no_progress
    ) -> Manifest | None:
        """Publica o resultado da sessão e libera o mundo.

        Se o upload falhar, o lock **fica** com quem estava hospedando. É o
        comportamento seguro: o mundo mais novo está só naquela máquina, e
        liberar o lock convidaria outra pessoa a jogar por cima de uma versão
        que ainda vai chegar.
        """
        status = self.sync.status(session.world_name)
        if status.plan.action not in (SyncAction.PUSH, SyncAction.INIT):
            progress("Nada mudou no mundo — nenhuma versão nova foi publicada.", 1.0)
            self.release(session)
            return None

        manifest = self.sync.push(
            session.world_name, session_started_at=session.started_at, progress=progress
        )
        self.release(session)
        progress(f"Mundo publicado na versão {manifest.world_version} e liberado.", 1.0)
        return manifest

    def resume_interrupted(
        self,
        world_name: str,
        interrupted: InterruptedSession,
        *,
        progress: ProgressFn = no_progress,
    ) -> Manifest | None:
        """Termina uma sessão que ficou pendurada: publica o que houver e destrava."""
        session = HostSession(
            world_name=world_name,
            holder=interrupted.lock.holder,
            started_at=interrupted.lock.since,
            lock_sha=interrupted.lock_sha,
            base_version=interrupted.lock.world_version,
        )
        return self.finish(session, progress=progress)

    def abandon(self, session: HostSession) -> None:
        """Larga o lock sem publicar. Só para quando o usuário assume a perda."""
        self._release_quietly(session)

    def _release_quietly(self, session: HostSession) -> None:
        # Já estamos tratando outra falha; esta não pode enterrar aquela.
        with contextlib.suppress(Exception):
            self.release(session)
