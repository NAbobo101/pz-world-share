"""A tela que faltava: onde o app procura as coisas.

O que separa uma tela de configurações útil de um formulário que só guarda
strings é a **validação ao vivo**. Apontar uma pasta e não saber se ela é a
certa não resolve nada — a pessoa fecha a janela sem confiança nenhuma. Aqui
cada linha responde na hora: quantos mundos achei, se o executável está lá,
quantos mods estão assinados, quanto espaço sobrou no disco.

O rodapé mostra a **origem** de cada valor. É o que responde à pergunta que
trouxe o usuário até aqui: "por que ele está olhando na pasta errada?".
"""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..adapters.settings import FIELDS, LABELS, Settings, Source, resolve_all
from ..adapters.steam_launcher import SteamLauncher
from ..adapters.zomboid_paths import ZomboidFolder

OK_COLOR = "#2e7d32"
WARN_COLOR = "#ef6c00"
MUTED_COLOR = "#616161"

HINTS = {
    "zomboid_dir": "Onde ficam os seus mundos. No Windows costuma ser C:\\Users\\<você>\\Zomboid.",
    "game_dir": "A pasta que contém ProjectZomboid64.exe. Só preencha se a Steam não for achada.",
    "steam_root": "Usada para descobrir quais mods da Workshop você assinou.",
    "work_dir": (
        "Onde o mundo é compactado antes de subir. Deixe vazio para usar o mesmo disco "
        "do save — mudar de disco transforma a instalação de um mundo baixado em cópia "
        "de vários GB."
    ),
}


def _human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


class _PathRow:
    """Uma linha da tela: rótulo, caminho, procurar, detectar e o selo de estado."""

    def __init__(self, dialog: SettingsDialog, field: str, grid: QGridLayout, row: int) -> None:
        self.dialog = dialog
        self.field = field

        rotulo = QLabel(f"<b>{LABELS[field]}</b>")
        rotulo.setTextFormat(Qt.TextFormat.RichText)
        grid.addWidget(rotulo, row, 0, Qt.AlignmentFlag.AlignRight)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("(detectar automaticamente)")
        self.edit.textChanged.connect(dialog.revalidate)
        grid.addWidget(self.edit, row, 1)

        procurar = QPushButton("Procurar…")
        procurar.clicked.connect(self._browse)
        grid.addWidget(procurar, row, 2)

        self.detect_button = QPushButton("Detectar")
        self.detect_button.setToolTip("Limpa a escolha e volta a deixar o app procurar sozinho.")
        self.detect_button.clicked.connect(lambda: self.edit.clear())
        grid.addWidget(self.detect_button, row, 3)

        self.badge = QLabel("")
        self.badge.setWordWrap(True)
        grid.addWidget(self.badge, row + 1, 1, 1, 3)

        dica = QLabel(HINTS[field])
        dica.setWordWrap(True)
        dica.setStyleSheet(f"color: {MUTED_COLOR};")
        grid.addWidget(dica, row + 2, 1, 1, 3)

    def _browse(self) -> None:
        atual = self.edit.text().strip()
        escolhido = QFileDialog.getExistingDirectory(
            self.dialog, f"Escolher: {LABELS[self.field]}", atual or str(Path.home())
        )
        if escolhido:
            self.edit.setText(escolhido)

    @property
    def value(self) -> Path | None:
        texto = self.edit.text().strip()
        return Path(texto).expanduser() if texto else None

    def set_value(self, path: Path | None) -> None:
        self.edit.setText(str(path) if path else "")

    def show_badge(self, text: str, color: str) -> None:
        self.badge.setText(text)
        self.badge.setStyleSheet(f"color: {color};")


class SettingsDialog(QDialog):
    """Quatro pastas, cada uma validada na hora."""

    def __init__(self, app, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configurações")
        self.setMinimumWidth(720)
        self._app = app

        layout = QVBoxLayout(self)
        intro = QLabel(
            "O app acha tudo sozinho na maioria dos casos. Preencha uma pasta só se "
            "a detecção estiver errando — por exemplo, se o Project Zomboid estiver "
            "instalado num disco secundário."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.rows: dict[str, _PathRow] = {}
        for index, field in enumerate(FIELDS):
            self.rows[field] = _PathRow(self, field, grid, index * 3)
        layout.addLayout(grid)

        self.origins = QLabel("")
        self.origins.setTextFormat(Qt.TextFormat.RichText)
        self.origins.setWordWrap(True)
        layout.addWidget(self.origins)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Salvar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for field in FIELDS:
            self.rows[field].set_value(app.settings.get(field))
        self.revalidate()

    # ------------------------------------------------------------------ #

    def collect(self) -> Settings:
        return Settings(**{field: self.rows[field].value for field in FIELDS})

    def revalidate(self) -> None:
        """Reavalia as quatro linhas com o que está digitado agora.

        Tudo aqui é leitura de disco local — barato o bastante para rodar a cada
        tecla, e é justamente isso que dá o retorno imediato.
        """
        candidata = self.collect()
        overrides = resolve_all(candidata)

        self._check_zomboid(overrides["zomboid_dir"].path)
        launcher = SteamLauncher(
            game_dir=overrides["game_dir"].path, steam_root=overrides["steam_root"].path
        )
        self._check_game(launcher)
        self._check_steam(launcher)
        self._check_work(overrides["work_dir"].path, overrides["zomboid_dir"].path)
        self._describe_origins(overrides)

    def _check_zomboid(self, path: Path | None) -> None:
        pasta = ZomboidFolder(path)
        linha = self.rows["zomboid_dir"]
        if not pasta.saves_dir.is_dir() and not pasta.config_dir().is_dir():
            linha.show_badge(
                f"✗ {pasta.base} não parece uma pasta Zomboid "
                "(não tem Saves/Multiplayer nem Server).",
                WARN_COLOR,
            )
            return
        mundos = pasta.list_worlds()
        quantos = len(mundos)
        nomes = ", ".join(w.name for w in mundos[:4]) + ("…" if quantos > 4 else "")
        linha.show_badge(
            f"✓ {pasta.base} — {quantos} mundo(s)" + (f": {nomes}" if quantos else ""),
            OK_COLOR if quantos else WARN_COLOR,
        )

    def _check_game(self, launcher: SteamLauncher) -> None:
        executavel = launcher.locate_game()
        if executavel is None:
            self.rows["game_dir"].show_badge(
                "✗ Executável do Project Zomboid não encontrado — sem ele o app não "
                "consegue abrir o jogo nem saber quando a sessão acabou.",
                WARN_COLOR,
            )
        else:
            self.rows["game_dir"].show_badge(f"✓ {executavel}", OK_COLOR)

    def _check_steam(self, launcher: SteamLauncher) -> None:
        raiz = launcher.steam_root()
        if raiz is None:
            self.rows["steam_root"].show_badge(
                "✗ Steam não encontrada — o app não vai conseguir conferir se você tem "
                "os mods que o mundo exige.",
                WARN_COLOR,
            )
            return
        bibliotecas = len(launcher.library_dirs())
        mods = len(launcher.installed_workshop_ids())
        self.rows["steam_root"].show_badge(
            f"✓ {raiz} — {bibliotecas} biblioteca(s), {mods} item(ns) da Workshop assinado(s)",
            OK_COLOR,
        )

    def _check_work(self, work: Path | None, zomboid: Path | None) -> None:
        alvo = work or (ZomboidFolder(zomboid).base / ".pzshare-tmp")
        existente = alvo
        while not existente.exists() and existente != existente.parent:
            existente = existente.parent
        try:
            livre = shutil.disk_usage(existente).free
        except OSError:
            self.rows["work_dir"].show_badge(f"✗ Não consegui ler {alvo}.", WARN_COLOR)
            return
        padrao = "" if work else " (padrão, ao lado do save)"
        self.rows["work_dir"].show_badge(
            f"✓ {alvo}{padrao} — {_human(livre)} livres", OK_COLOR
        )

    def _describe_origins(self, overrides) -> None:
        partes = []
        for field in FIELDS:
            origem = overrides[field].source
            cor = MUTED_COLOR if origem is Source.DETECTED else OK_COLOR
            if origem is Source.ENVIRONMENT:
                cor = WARN_COLOR
            partes.append(f'<span style="color:{cor}">{LABELS[field]}: {origem.value}</span>')
        aviso = ""
        if any(o.source is Source.ENVIRONMENT for o in overrides.values()):
            aviso = (
                "<br><b>Atenção:</b> uma variável de ambiente está mandando mais que o "
                "que você salvar aqui. Ela vence até ser removida."
            )
        self.origins.setText("De onde vem cada valor — " + " · ".join(partes) + aviso)
