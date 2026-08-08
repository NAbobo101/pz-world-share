"""Baixar, enviar e publicar mundos.

A regra que atravessa tudo aqui: **o save existente nunca é tocado até que o
substituto esteja completo e conferido no disco**. Um download que morreu no
meio, um pacote corrompido, um erro de rede — nada disso pode chegar perto do
mundo que já está funcionando. Por isso a ordem é sempre baixar tudo, conferir
todos os sha256, extrair para uma pasta ao lado e só então trocar.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .. import layout
from ..adapters.archive import PackSource, ZstdTarArchiver, verify_parts
from ..adapters.gh_index import GitHubIndex
from ..adapters.gh_releases import GitHubReleases
from ..adapters.zomboid_paths import ZomboidFolder
from ..domain.errors import PzShareError, WorldNotFound
from ..domain.models import (
    FREE_LOCK,
    LocalWorld,
    Lock,
    Manifest,
    PackResult,
    SessionLog,
)
from ..domain.sync_decision import SyncPlan, decide, next_version, orphan_tag
from ..ports import ProgressFn, no_progress

RETIRED_PREFIX = ".pzshare-retired-"


@dataclass(frozen=True, slots=True)
class WorldStatus:
    """Tudo que a UI precisa saber sobre um mundo, numa consulta só."""

    name: str
    repo: str
    plan: SyncPlan
    manifest: Manifest | None
    lock: Lock | None
    local: LocalWorld | None
    lock_sha: str | None = None
    """O ``sha`` do ``lock.json`` no momento da leitura.

    Guardado porque é o que permite *escrever* no lock depois — e porque a tela
    já paga a chamada de rede que o obtém. Sem isto, retomar uma sessão
    interrompida custaria uma segunda ida ao GitHub para reler o mesmo arquivo.
    """

    @property
    def is_locked(self) -> bool:
        return self.lock is not None


class SyncService:
    """Une pasta local, índice remoto e releases."""

    def __init__(
        self,
        folder: ZomboidFolder,
        index: GitHubIndex,
        releases: GitHubReleases,
        archiver: ZstdTarArchiver | None = None,
        *,
        work_dir: Path | None = None,
        app_version: str = "0.1.0",
    ) -> None:
        self.folder = folder
        self.index = index
        self.releases = releases
        self.archiver = archiver or ZstdTarArchiver()
        self.work_dir = work_dir
        self.app_version = app_version

    # ------------------------------------------------------------------ #
    # Leitura de estado
    # ------------------------------------------------------------------ #

    def read_manifest(self) -> tuple[Manifest | None, str | None]:
        raw, sha = self.index.read_json(layout.MANIFEST_PATH)
        if raw is None:
            return None, sha
        try:
            return Manifest.from_json(raw), sha
        except (KeyError, ValueError) as exc:
            raise PzShareError(
                "O manifest.json do repositório está num formato que este app não entende."
            ) from exc

    def read_lock(self) -> tuple[Lock | None, str | None]:
        raw, sha = self.index.read_json(layout.LOCK_PATH)
        return (Lock.from_json(raw or {}), sha)

    def status(self, world_name: str) -> WorldStatus:
        """Compara disco e nuvem e devolve o veredito, sem mexer em nada."""
        local = self.folder.find_world(world_name)
        manifest, _ = self.read_manifest()
        lock, lock_sha = self.read_lock()

        state = self.folder.read_state(local) if local else None
        fingerprint = (
            self.folder.fingerprint(local) if local and local.save_present else None
        )

        plan = decide(
            local_present=bool(local and local.save_present),
            local_fingerprint=fingerprint,
            state=state,
            remote=manifest,
            repo=self.index.repo,
        )
        return WorldStatus(
            name=world_name,
            repo=self.index.repo,
            plan=plan,
            manifest=manifest,
            lock=lock,
            local=local,
            lock_sha=lock_sha,
        )

    # ------------------------------------------------------------------ #
    # Baixar
    # ------------------------------------------------------------------ #

    def pull(self, world_name: str, *, progress: ProgressFn = no_progress) -> Manifest:
        """Traz a versão remota para o disco, substituindo o que houver.

        Só deve ser chamado quando ``decide()`` disse ``PULL``. Chamar por cima
        de um save divergente perde progresso — quem trata esse caso é
        ``rescue_and_pull``.
        """
        manifest, _ = self.read_manifest()
        if manifest is None:
            raise WorldNotFound("Este repositório ainda não tem nenhum mundo publicado.")

        with self._workspace(f"pull-{world_name}") as scratch:
            downloaded = self._download_parts(manifest, scratch, progress=progress)

            progress("Conferindo o pacote…", -1.0)
            verify_parts(downloaded, manifest.parts)

            staging = scratch / "extraido"
            self.archiver.unpack(downloaded, staging, progress=progress)

            progress("Instalando o mundo…", -1.0)
            self._install(world_name, staging, dir_name=manifest.save_dir_name)

        world = self.folder.find_world(world_name)
        if world is None:
            raise PzShareError("O mundo não apareceu no disco depois de extraído.")
        self.folder.record_sync(world, repo=self.index.repo, version=manifest.world_version)
        progress(f"Mundo na versão {manifest.world_version}.", 1.0)
        return manifest

    def _download_parts(
        self, manifest: Manifest, scratch: Path, *, progress: ProgressFn
    ) -> list[Path]:
        destination = scratch / "pacote"
        destination.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for index, part in enumerate(manifest.parts, start=1):
            target = destination / part.name
            label = f"volume {index}/{len(manifest.parts)}"
            self.releases.download_part(
                manifest.release_tag,
                part.name,
                target,
                progress=lambda text, fraction, label=label: progress(
                    f"Baixando {label}…", fraction
                ),
            )
            paths.append(target)
        return paths

    def _install(self, world_name: str, staging: Path, *, dir_name: str | None = None) -> None:
        """Move ``save/``, ``config/`` e ``db/`` extraídos para os lugares certos.

        A troca do save é o único ponto destrutivo do app, então ela é feita por
        renomeação: o save antigo vira ``.pzshare-retired-…`` **antes** de o novo
        entrar, e só é apagado depois que o novo já está no lugar. Se a máquina
        cair no meio, o mundo antigo ainda está lá, com nome estranho, mas
        inteiro.

        ``dir_name`` é a pasta que o jogo usou na máquina de quem publicou. Vem
        do manifesto justamente para que os dois lados não inventem grafias
        diferentes para o mesmo mundo.
        """
        save_source = staging / layout.SAVE_PREFIX
        if not save_source.is_dir():
            raise PzShareError("O pacote não contém a pasta do save. Ele pode estar corrompido.")

        target = self.folder.save_dir_for(world_name, dir_name=dir_name)
        target.parent.mkdir(parents=True, exist_ok=True)

        retired = target.parent / f"{RETIRED_PREFIX}{target.name}-{_stamp()}"
        had_previous = target.exists()
        if had_previous:
            target.rename(retired)
        try:
            _move_tree(save_source, target)
        except Exception:
            if had_previous and not target.exists():
                retired.rename(target)  # devolve o mundo antigo
            raise

        self._install_side_files(world_name, staging)

        if had_previous:
            shutil.rmtree(retired, ignore_errors=True)

    def _install_side_files(self, world_name: str, staging: Path) -> None:
        config_source = staging / layout.CONFIG_PREFIX
        if config_source.is_dir():
            config_dir = self.folder.config_dir()
            config_dir.mkdir(parents=True, exist_ok=True)
            for item in sorted(config_source.iterdir()):
                if item.is_file():
                    shutil.copy2(item, config_dir / item.name)

        accounts_source = staging / layout.ACCOUNTS_PREFIX / f"{world_name}.db"
        if accounts_source.is_file():
            accounts_dir = self.folder.accounts_dir()
            accounts_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(accounts_source, accounts_dir / f"{world_name}.db")

    # ------------------------------------------------------------------ #
    # Enviar
    # ------------------------------------------------------------------ #

    def push(
        self,
        world_name: str,
        *,
        session_started_at: datetime | None = None,
        progress: ProgressFn = no_progress,
    ) -> Manifest:
        """Publica o estado local como a próxima versão do mundo.

        A ordem importa: a release completa vai primeiro, o ``manifest.json``
        depois. Assim, se o upload morrer no meio, o manifesto ainda aponta para
        a versão anterior — que continua íntegra e baixável — em vez de apontar
        para uma release pela metade.
        """
        world = self.folder.find_world(world_name)
        if world is None or not world.save_present:
            raise WorldNotFound(f"O mundo '{world_name}' não está neste computador.")
        require_config(world, self.folder)

        remote, manifest_sha = self.read_manifest()
        version = next_version(remote)
        tag = f"world-v{version}"
        started = session_started_at or datetime.now(UTC)

        with self._workspace(f"push-{world_name}") as scratch:
            progress("Empacotando o mundo…", 0.0)
            packed = self.archiver.pack(
                self._sources_for(world),
                scratch,
                layout.archive_base_name(version),
                progress=progress,
            )

            upload_started = datetime.now(UTC)
            self._publish_release(tag, version, world, packed, progress=progress)
            upload_seconds = (datetime.now(UTC) - upload_started).total_seconds()

        manifest = Manifest(
            server_name=world_name,
            world_version=version,
            release_tag=tag,
            archive_sha256=packed.archive_sha256,
            uncompressed_bytes=packed.uncompressed_bytes,
            file_count=packed.file_count,
            parts=packed.parts,
            created_at=datetime.now(UTC),
            created_by=self.who(),
            workshop_items=world.workshop_items,
            mods=world.mods,
            save_dir_name=world.save_dir.name,
        )

        progress("Atualizando o log…", -1.0)
        self._write_configs(world)
        self.index.write_json(
            layout.MANIFEST_PATH,
            manifest.to_json(),
            sha=manifest_sha,
            message=f"mundo v{version} por {manifest.created_by}",
        )
        self._write_session_log(
            SessionLog(
                world_version=version,
                parent_version=remote.world_version if remote else 0,
                host=manifest.created_by,
                started_at=started,
                ended_at=datetime.now(UTC),
                save_bytes=packed.uncompressed_bytes,
                archive_bytes=packed.archive_bytes,
                file_count=packed.file_count,
                upload_seconds=upload_seconds,
                app_version=self.app_version,
            )
        )
        self._write_readme(manifest)

        self.folder.record_sync(world, repo=self.index.repo, version=version)
        progress(f"Publicada a versão {version}.", 1.0)
        return manifest

    def init(self, world_name: str, *, private: bool = True, progress: ProgressFn = no_progress):
        """Cria o repositório do mundo e publica a versão 1."""
        progress("Preparando o repositório…", -1.0)
        self.index.ensure_repo(layout.repo_name_for(world_name), private=private)
        self.index.default_branch()
        self.releases.repo = self.index.repo

        _, lock_sha = self.index.read_json(layout.LOCK_PATH)
        if lock_sha is None:
            self.index.write_json(
                layout.LOCK_PATH, FREE_LOCK, sha=None, message="lock inicial (livre)"
            )
        return self.push(world_name, progress=progress)

    def _sources_for(self, world: LocalWorld) -> list[PackSource]:
        """As três origens do mundo. Veja ``pzshare.layout`` para o porquê de cada uma."""
        sources = [PackSource(world.save_dir, layout.SAVE_PREFIX)]
        for config in world.config_files():
            sources.append(PackSource(config, f"{layout.CONFIG_PREFIX}/{config.name}"))
        if world.accounts_db_path is not None:
            sources.append(
                PackSource(
                    world.accounts_db_path,
                    f"{layout.ACCOUNTS_PREFIX}/{world.accounts_db_path.name}",
                )
            )
        return sources

    def _publish_release(
        self, tag: str, version: int, world: LocalWorld, packed: PackResult, *, progress: ProgressFn
    ) -> None:
        body = (
            f"Mundo **{world.name}** na versão {version}.\n\n"
            f"- {packed.file_count} arquivos, {_human(packed.uncompressed_bytes)} descompactados\n"
            f"- {len(packed.parts)} volume(s), {_human(packed.archive_bytes)} no total\n"
            f"- sha256 `{packed.archive_sha256}`\n\n"
            "Baixe pelo app PZ World Share — os volumes precisam ser remontados na ordem."
        )
        self.releases.create_release(tag, f"Mundo v{version}", body)
        for number, path in enumerate(packed.paths, start=1):
            label = f"volume {number}/{len(packed.paths)}"
            self.releases.upload_part(
                tag,
                path,
                progress=lambda text, fraction, label=label: progress(
                    f"Enviando {label}…", fraction
                ),
            )

    def _write_configs(self, world: LocalWorld) -> None:
        """Espelha os arquivos de config no repositório, para leitura humana."""
        for config in world.config_files():
            path = f"{layout.CONFIG_DIR}/{config.name}"
            _, sha = self.index.read_bytes(path)
            try:
                content = config.read_bytes()
            except OSError:
                continue
            self.index.write_bytes(path, content, sha=sha, message=f"config: {config.name}")

    def _write_session_log(self, session: SessionLog) -> None:
        self.index.write_json(
            f"{layout.SESSIONS_DIR}/{session.filename()}",
            session.to_json(),
            sha=None,  # nunca sobrescreve: o histórico é append-only
            message=f"sessão v{session.world_version} por {session.host}",
        )

    def _write_readme(self, manifest: Manifest) -> None:
        mods = "\n".join(f"- `{item}`" for item in manifest.workshop_items) or "- (nenhum)"
        text = f"""# Mundo compartilhado: {manifest.server_name}

Gerido pelo **PZ World Share**. Não edite estes arquivos à mão.

| | |
|---|---|
| Versão atual | **{manifest.world_version}** |
| Publicada por | {manifest.created_by} |
| Em | {manifest.created_at:%d/%m/%Y %H:%M UTC} |
| Tamanho | {_human(manifest.uncompressed_bytes)} em {manifest.file_count} arquivos |

## Mods da Workshop necessários

Quem for hospedar precisa estar inscrito nestes itens, senão o mundo abre quebrado:

{mods}

## Como entrar

1. Abra o PZ World Share e adicione este repositório pelo link.
2. O app baixa a versão atual e coloca o mundo no lugar certo.
3. Aperte **Hospedar sessão** — o app trava o mundo em seu nome, abre o jogo e,
   quando você fechar, publica o backup e libera para o próximo.

O convite do Steam muda a cada host: quem hospedar precisa mandar um convite novo.

*O histórico de sessões está em [`sessions/`](sessions/).*
"""
        _, sha = self.index.read_bytes(layout.README_PATH)
        self.index.write_text(layout.README_PATH, text, sha=sha, message="atualiza o README")

    # ------------------------------------------------------------------ #
    # Conflito
    # ------------------------------------------------------------------ #

    def rescue_and_pull(self, world_name: str, *, progress: ProgressFn = no_progress) -> Manifest:
        """Salva o save divergente numa release paralela e só então baixa a versão boa.

        É a saída para ``CONFLICT`` quando o usuário quer o mundo do grupo mas
        não quer jogar fora o que jogou sozinho. A release ``orphan-…`` não entra
        no manifesto: fica ali, fora do fluxo, para quem quiser recuperar depois.
        """
        world = self.folder.find_world(world_name)
        if world is None or not world.save_present:
            raise WorldNotFound(f"O mundo '{world_name}' não está neste computador.")

        state = self.folder.read_state(world)
        base = state.base_version if state else 0
        tag = orphan_tag(base, self.who())

        with self._workspace(f"rescue-{world_name}") as scratch:
            progress("Guardando a sua versão antes de substituí-la…", 0.0)
            packed = self.archiver.pack(
                self._sources_for(world), scratch, f"{tag}.tar.zst", progress=progress
            )
            self.releases.create_release(
                tag,
                f"Resgate de {self.who()} (a partir da v{base})",
                "Save que divergiu do mundo do grupo, guardado antes de ser substituído.\n"
                "Não faz parte do fluxo normal — está aqui só para recuperação.",
            )
            for path in packed.paths:
                self.releases.upload_part(tag, path, progress=progress)

        return self.pull(world_name, progress=progress)

    def discard_and_pull(self, world_name: str, *, progress: ProgressFn = no_progress) -> Manifest:
        """Descarta o save local sem guardar nada e baixa a versão do grupo."""
        return self.pull(world_name, progress=progress)

    def adopt_local(self, world_name: str, version: int) -> None:
        """Vincula um save que já existia ao repositório, sem transferir arquivo.

        Para o conflito ``UNTRACKED_LOCAL`` quando o usuário confirma que o save
        do disco é aquela versão — por exemplo, porque ele mesmo copiou a pasta
        na mão antes de conhecer o app.
        """
        world = self.folder.find_world(world_name)
        if world is None:
            raise WorldNotFound(f"O mundo '{world_name}' não está neste computador.")
        self.folder.record_sync(world, repo=self.index.repo, version=version)

    # ------------------------------------------------------------------ #
    # Apoio
    # ------------------------------------------------------------------ #

    def who(self) -> str:
        try:
            return self.index.current_user()
        except Exception:
            return "?"

    class _Workspace:
        def __init__(self, path: Path, cleanup: bool) -> None:
            self.path = path
            self._cleanup = cleanup

        def __enter__(self) -> Path:
            return self.path

        def __exit__(self, *exc: object) -> None:
            if self._cleanup:
                shutil.rmtree(self.path, ignore_errors=True)

    def _workspace(self, label: str) -> SyncService._Workspace:
        """Pasta temporária no mesmo volume do save, quando possível.

        Importa: renomear entre volumes diferentes vira cópia, e copiar 19 GB
        depois de já ter baixado 2 GB dobraria o tempo e o espaço em disco.
        """
        base = self.work_dir if self.work_dir is not None else self.folder.base / ".pzshare-tmp"
        base.mkdir(parents=True, exist_ok=True)
        path = Path(tempfile.mkdtemp(prefix=f"{label}-", dir=base))
        return SyncService._Workspace(path, cleanup=True)


def require_config(world: LocalWorld, folder: ZomboidFolder) -> None:
    """Barra a publicação de um mundo sem o ``.ini``.

    Sem o ``.ini`` o pacote sai só com o mapa: sem as regras do sandbox, sem o
    ``db`` das contas e — o pior — com a lista de mods vazia, o que faz a trava
    do "não hospedar sem os mods" passar batido do outro lado. Já aconteceu, em
    silêncio, porque o app procurava a config pela grafia da pasta do save em
    vez da do servidor.

    Barrar é melhor que publicar pela metade: um mundo incompleto no repositório
    parece bom até alguém baixá-lo e perder as construções.
    """
    if world.ini_path is not None:
        return
    esperado = folder.config_dir() / f"{world.name}.ini"
    raise PzShareError(
        f"Não achei a configuração do mundo '{world.name}', então publicar agora "
        f"deixaria o mundo sem as regras, sem os mods e sem os logins do grupo.\n\n"
        f"Procurei por:\n{esperado}\n\n"
        "Abra o mundo uma vez pelo botão Host do Project Zomboid — é isso que "
        "cria o arquivo — ou aponte a pasta certa em ⚙ Configurações."
    )


def _move_tree(source: Path, target: Path) -> None:
    """Renomeia se der, copia se for entre volumes."""
    try:
        source.rename(target)
    except OSError:
        shutil.copytree(source, target)
        shutil.rmtree(source, ignore_errors=True)


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"
