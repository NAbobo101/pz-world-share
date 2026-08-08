"""Acha o Project Zomboid, sobe o jogo e espera a sessão acabar.

O fim da sessão é o gatilho do backup, então "saber que o jogo fechou" é uma
peça central e não um detalhe. O caminho bom é lançar o executável direto e
esperar o processo filho: é exato, não depende de nome de processo e funciona
mesmo com vários jogos abertos.

O caminho de reserva é o ``steam://`` mais vigia de processo, e ele existe
porque a Steam às vezes relança o jogo por conta própria — nesse caso o processo
filho morre na hora e o vigia é a única forma de saber que a pessoa ainda está
jogando.

Hospedar pelo botão *Host* significa que quem roda o servidor é o próprio
``ProjectZomboid64.exe``: não há processo de servidor separado para monitorar.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from ..domain.errors import GameNotFound

APP_ID = "108600"
PROCESS_NAMES = ("ProjectZomboid64", "ProjectZomboid32", "ProjectZomboid")

WATCHDOG_POLL_SECONDS = 5.0
WATCHDOG_STARTUP_TIMEOUT = 180.0
"""A Steam pode demorar: atualização pendente, verificação de arquivos, mods."""


class SteamLauncher:
    """Implementa ``ports.GameLauncher``."""

    def __init__(self, game_dir: Path | None = None, steam_root: Path | None = None) -> None:
        self._game_dir = game_dir
        self._steam_root = steam_root

    # ------------------------------------------------------------------ #
    # Onde a Steam guarda as coisas
    # ------------------------------------------------------------------ #

    def steam_root(self) -> Path | None:
        """A raiz da Steam: fixada nas configurações, ou procurada nos lugares de sempre."""
        if self._steam_root is not None:
            return self._steam_root

        override = os.environ.get("PZSHARE_STEAM_ROOT")
        candidates: list[Path] = [Path(override)] if override else []

        if sys.platform == "win32":
            registry_path = self._steam_root_from_registry()
            if registry_path:
                candidates.append(registry_path)
            candidates += [
                Path("C:/Program Files (x86)/Steam"),
                Path("C:/Program Files/Steam"),
            ]
        else:
            home = Path.home()
            candidates += [
                home / ".steam" / "steam",
                home / ".local" / "share" / "Steam",
                home / ".var/app/com.valvesoftware.Steam/data/Steam",
            ]

        for candidate in candidates:
            if (candidate / "steamapps").is_dir():
                self._steam_root = candidate
                return candidate
        return None

    @staticmethod
    def _steam_root_from_registry() -> Path | None:
        try:
            import winreg  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                value, _ = winreg.QueryValueEx(key, "SteamPath")
        except OSError:
            return None
        return Path(value) if value else None

    def library_dirs(self) -> list[Path]:
        """Todas as bibliotecas da Steam, lidas do ``libraryfolders.vdf``.

        Precisa disso porque o jogo raramente está na biblioteca padrão: quem
        tem SSD pequeno instala jogo grande em outro disco.
        """
        root = self.steam_root()
        if root is None:
            return []

        libraries = [root / "steamapps"]
        manifest = root / "steamapps" / "libraryfolders.vdf"
        try:
            text = manifest.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return libraries

        # O VDF é aninhado, mas só interessa cada `"path" "..."`.
        for match in re.finditer(r'"path"\s+"([^"]+)"', text):
            candidate = Path(match.group(1).replace("\\\\", "\\")) / "steamapps"
            if candidate.is_dir() and candidate not in libraries:
                libraries.append(candidate)
        return libraries

    def locate_game(self) -> Path | None:
        """O executável do jogo, ou ``None``."""
        if self._game_dir is not None:
            return self._executable_in(self._game_dir)

        override = os.environ.get("PZSHARE_GAME_DIR")
        if override:
            return self._executable_in(Path(override))

        for library in self.library_dirs():
            if not (library / f"appmanifest_{APP_ID}.acf").is_file():
                continue
            found = self._executable_in(library / "common" / "ProjectZomboid")
            if found is not None:
                return found
        return None

    @staticmethod
    def _executable_in(game_dir: Path) -> Path | None:
        names = (
            ["ProjectZomboid64.exe", "ProjectZomboid32.exe"]
            if sys.platform == "win32"
            else ["ProjectZomboid64", "projectzomboid", "ProjectZomboid64.sh"]
        )
        for name in names:
            candidate = game_dir / name
            if candidate.is_file():
                return candidate
        return None

    def installed_workshop_ids(self) -> set[str]:
        """IDs da Workshop baixadas nesta máquina.

        Uma pasta por item em ``steamapps/workshop/content/108600/<id>``. É o
        que permite barrar a hospedagem antes de o mundo abrir sem os mods e
        apagar as construções de todo mundo.
        """
        found: set[str] = set()
        for library in self.library_dirs():
            content = library / "workshop" / "content" / APP_ID
            if not content.is_dir():
                continue
            found.update(item.name for item in content.iterdir() if item.is_dir())
        return found

    # ------------------------------------------------------------------ #
    # Rodar e esperar
    # ------------------------------------------------------------------ #

    def run_and_wait(self, *, on_started: Callable[[], None] | None = None) -> int:
        """Bloqueia até o jogo fechar. Devolve o código de saída (0 no modo vigia)."""
        executable = self.locate_game()
        if executable is None:
            raise GameNotFound(
                "Não encontrei o Project Zomboid. Confira se ele está instalado pela Steam, "
                "ou aponte a pasta do jogo nas configurações."
            )

        process = subprocess.Popen(
            [str(executable)],
            cwd=str(executable.parent),
            stdin=subprocess.DEVNULL,
        )
        if on_started is not None:
            on_started()

        code = process.wait()

        # O jogo pode ter sido só um repassador para o processo real da Steam.
        # Se ele saiu em segundos e há um Zomboid rodando, a sessão continua.
        if code == 0 and _game_processes_running():
            self._watch_until_closed()
        return code

    def launch_via_steam(self, *, on_started: Callable[[], None] | None = None) -> int:
        """Plano B: pede para a Steam abrir o jogo e vigia o processo.

        Útil quando o executável direto recusa subir sem o cliente da Steam já
        no ar com o jogo registrado.
        """
        url = f"steam://rungameid/{APP_ID}"
        if sys.platform == "win32":
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL)

        if not _wait_for_game_to_appear(WATCHDOG_STARTUP_TIMEOUT):
            raise GameNotFound(
                "O jogo não abriu dentro do tempo esperado. Se a Steam estiver atualizando "
                "o Project Zomboid, espere terminar e tente de novo."
            )
        if on_started is not None:
            on_started()
        self._watch_until_closed()
        return 0

    @staticmethod
    def _watch_until_closed() -> None:
        while _game_processes_running():
            time.sleep(WATCHDOG_POLL_SECONDS)


def _game_processes_running() -> bool:
    try:
        import psutil
    except ImportError:
        return False

    for process in psutil.process_iter(["name"]):
        name = (process.info.get("name") or "").rsplit(".", 1)[0]
        if name in PROCESS_NAMES:
            return True
    return False


def _wait_for_game_to_appear(timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _game_processes_running():
            return True
        time.sleep(WATCHDOG_POLL_SECONDS)
    return False
