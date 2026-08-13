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
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..adapters.settings import FIELDS, LABELS, Settings, Source, resolve_all
from ..adapters.steam_launcher import SteamLauncher
from ..adapters.zomboid_paths import ZomboidFolder
from . import components, icons, theme

OK = "ok"
WARN = "warn"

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
    """Um campo da tela, num cartão: rótulo, caminho, procurar, detectar e o selo.

    Era uma grade de doze linhas para quatro campos, e cada campo se misturava
    visualmente com o de cima e o de baixo. Um cartão por campo agrupa o que é do
    mesmo assunto — o caminho, o veredito e a dica — e separa do resto.
    """

    def __init__(self, dialog: SettingsDialog, field: str, parent_layout) -> None:
        self.dialog = dialog
        self.field = field

        cartao = components.Card(padding=14, spacing=8)
        parent_layout.addWidget(cartao)

        cabecalho = QHBoxLayout()
        cabecalho.setSpacing(8)
        rotulo = components.heading(LABELS[field], "h2", cartao)
        cabecalho.addWidget(rotulo)
        cabecalho.addStretch()
        cartao.body.addLayout(cabecalho)

        linha = QHBoxLayout()
        linha.setSpacing(8)
        self.edit = QLineEdit(cartao)
        self.edit.setPlaceholderText("(detectar automaticamente)")
        self.edit.textChanged.connect(dialog.revalidate)
        linha.addWidget(self.edit, 1)

        procurar = QPushButton("Procurar…", cartao)
        icons.decorate(procurar, "folder-open", role="muted")
        procurar.clicked.connect(self._browse)
        linha.addWidget(procurar)

        self.detect_button = QPushButton("Detectar", cartao)
        self.detect_button.setToolTip("Limpa a escolha e volta a deixar o app procurar sozinho.")
        self.detect_button.clicked.connect(self.edit.clear)
        linha.addWidget(self.detect_button)
        cartao.body.addLayout(linha)

        self.badge = QLabel("", cartao)
        self.badge.setWordWrap(True)
        self.badge.setProperty("badge", True)
        cartao.body.addWidget(self.badge)

        cartao.body.addWidget(components.muted(HINTS[field], parent=cartao))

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

    def show_badge(self, text: str, tone: str) -> None:
        """O veredito da linha. A cor vem do tom, não de um hex fixo — este selo
        aparece igualmente sobre fundo claro e escuro."""
        self.badge.setText(text)
        components.set_prop(self.badge, "tone", tone)


class SettingsDialog(QDialog):
    """Quatro pastas, cada uma validada na hora."""

    def __init__(self, app, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configurações")
        self.setMinimumWidth(720)
        self._app = app

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        intro = QLabel(
            "O app acha tudo sozinho na maioria dos casos. Preencha uma pasta só se "
            "a detecção estiver errando — por exemplo, se o Project Zomboid estiver "
            "instalado num disco secundário."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.rows: dict[str, _PathRow] = {}
        for field in FIELDS:
            self.rows[field] = _PathRow(self, field, layout)

        layout.addStretch()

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
        # Se o Windows trocar de esquema com esta janela aberta, os selos e o
        # rodapé (que são rich text com cor embutida) precisam ser reescritos.
        theme.instance().changed.connect(self.revalidate)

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
                WARN,
            )
            return
        mundos = pasta.list_worlds()
        quantos = len(mundos)
        nomes = ", ".join(w.name for w in mundos[:4]) + ("…" if quantos > 4 else "")
        linha.show_badge(
            f"✓ {pasta.base} — {quantos} mundo(s)" + (f": {nomes}" if quantos else ""),
            OK if quantos else WARN,
        )

    def _check_game(self, launcher: SteamLauncher) -> None:
        executavel = launcher.locate_game()
        if executavel is None:
            self.rows["game_dir"].show_badge(
                "✗ Executável do Project Zomboid não encontrado — sem ele o app não "
                "consegue abrir o jogo nem saber quando a sessão acabou.",
                WARN,
            )
        else:
            self.rows["game_dir"].show_badge(f"✓ {executavel}", OK)

    def _check_steam(self, launcher: SteamLauncher) -> None:
        raiz = launcher.steam_root()
        if raiz is None:
            self.rows["steam_root"].show_badge(
                "✗ Steam não encontrada — o app não vai conseguir conferir se você tem "
                "os mods que o mundo exige.",
                WARN,
            )
            return
        bibliotecas = len(launcher.library_dirs())
        mods = len(launcher.installed_workshop_ids())
        self.rows["steam_root"].show_badge(
            f"✓ {raiz} — {bibliotecas} biblioteca(s), {mods} item(ns) da Workshop assinado(s)",
            OK,
        )

    def _check_work(self, work: Path | None, zomboid: Path | None) -> None:
        alvo = work or (ZomboidFolder(zomboid).base / ".pzshare-tmp")
        existente = alvo
        while not existente.exists() and existente != existente.parent:
            existente = existente.parent
        try:
            livre = shutil.disk_usage(existente).free
        except OSError:
            self.rows["work_dir"].show_badge(f"✗ Não consegui ler {alvo}.", WARN)
            return
        padrao = "" if work else " (padrão, ao lado do save)"
        self.rows["work_dir"].show_badge(
            f"✓ {alvo}{padrao} — {_human(livre)} livres", OK
        )

    def _describe_origins(self, overrides) -> None:
        # As cores saem dos tokens na hora de desenhar, e o diálogo se redesenha
        # quando o esquema muda (ligado no `__init__`) — senão este rodapé ficaria
        # com as cores do tema claro sobre fundo escuro.
        t = theme.tokens()
        partes = []
        for field in FIELDS:
            origem = overrides[field].source
            cor = t.text_muted if origem is Source.DETECTED else t.ok_fg
            if origem is Source.ENVIRONMENT:
                cor = t.warn_fg
            partes.append(f'<span style="color:{cor}">{LABELS[field]}: {origem.value}</span>')
        aviso = ""
        if any(o.source is Source.ENVIRONMENT for o in overrides.values()):
            aviso = (
                "<br><b>Atenção:</b> uma variável de ambiente está mandando mais que o "
                "que você salvar aqui. Ela vence até ser removida."
            )
        self.origins.setText("De onde vem cada valor — " + " · ".join(partes) + aviso)
