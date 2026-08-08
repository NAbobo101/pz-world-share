"""Interface de linha de comando.

Existe por dois motivos. Primeiro, é com ela que dá para exercitar o app inteiro
num servidor sem tela — inclusive o teste de ponta a ponta deste projeto.
Segundo, quando algo der errado na casa de um amigo, pedir a saída de
``pzshare status`` é bem mais útil do que pedir um print da janela.
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

from . import __version__
from .app import App
from .domain.errors import LockHeldError, MissingMods, PzShareError
from .domain.sync_decision import SyncAction

BADGES = {
    SyncAction.IN_SYNC: "em dia",
    SyncAction.PULL: "desatualizado",
    SyncAction.PUSH: "há progresso para enviar",
    SyncAction.INIT: "nunca publicado",
    SyncAction.CONFLICT: "CONFLITO",
    SyncAction.NOTHING: "vazio",
}


def _progress(label: str, fraction: float) -> None:
    if fraction < 0:
        sys.stderr.write(f"\r{label:<60}")
    else:
        sys.stderr.write(f"\r{label:<45} {fraction * 100:5.1f}%")
    sys.stderr.flush()
    if fraction >= 1.0:
        sys.stderr.write("\n")


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


# --------------------------------------------------------------------------- #
# Comandos
# --------------------------------------------------------------------------- #


def cmd_login(app: App, args) -> int:
    if args.token:
        app.sign_in_with_token(args.token)
        print(f"Conectado como {app.current_user()}.")
        return 0

    flow, code = app.sign_in_start()
    print(f"\n  Abra {code.verification_uri} e digite o código:  {code.user_code}\n")
    if not args.no_browser:
        webbrowser.open(code.verification_uri)
    print("Esperando a autorização…")
    app.sign_in_finish(flow, code)
    print(f"Conectado como {app.current_user()}.")
    return 0


def cmd_logout(app: App, args) -> int:
    app.sign_out()
    print("Desconectado.")
    return 0


def cmd_list(app: App, args) -> int:
    entries = app.list_worlds()
    if not entries:
        print("Nenhum mundo encontrado em", app.folder.base)
        return 0

    for entry in entries:
        marca = "local" if entry.local and entry.local.save_present else "só na nuvem"
        vinculo = entry.repo or "(sem repositório)"
        print(f"  {entry.name:<28} {marca:<12} {vinculo}")
    return 0


def cmd_status(app: App, args) -> int:
    status = app.status_of(args.world)
    plan = status.plan

    print(f"Mundo:       {status.name}")
    print(f"Repositório: {status.repo}")
    print(f"Situação:    {BADGES[plan.action]}")
    print(f"             {plan.reason}")
    if status.manifest:
        m = status.manifest
        print(
            f"Nuvem:       versão {m.world_version} por {m.created_by}, "
            f"{_human(m.uncompressed_bytes)} em {m.file_count} arquivos"
        )
    if status.lock:
        print(f"Travado por: {status.lock.holder} desde {status.lock.since:%d/%m %H:%M UTC}")
    if status.local and status.local.workshop_items:
        check = app.session_for(args.world).check_mods(args.world)
        faltando = ", ".join(check.missing) if check.missing else "nenhum"
        print(f"Mods:        {len(check.required)} exigidos, faltando: {faltando}")
    return 0


def cmd_add(app: App, args) -> int:
    entry = app.add_by_link(args.link)
    print(f"Mundo '{entry.name}' vinculado a {entry.repo}.")
    print(f"Use 'pzshare pull {entry.name}' para baixá-lo.")
    return 0


def cmd_pull(app: App, args) -> int:
    sync = app.sync_for(args.world)
    plan = sync.status(args.world).plan

    if plan.action is SyncAction.CONFLICT and not (args.rescue or args.discard):
        print(f"Conflito: {plan.reason}", file=sys.stderr)
        print(
            "\nEscolha: --rescue guarda o seu save numa release paralela antes de "
            "substituí-lo; --discard joga fora o que está aqui.",
            file=sys.stderr,
        )
        return 2

    if args.rescue:
        manifest = sync.rescue_and_pull(args.world, progress=_progress)
    else:
        manifest = sync.pull(args.world, progress=_progress)
    print(f"Mundo na versão {manifest.world_version}.")
    return 0


def cmd_push(app: App, args) -> int:
    sync = app.sync_for(args.world)
    plan = sync.status(args.world).plan

    if plan.action is SyncAction.INIT:
        manifest = sync.init(args.world, private=not args.public, progress=_progress)
        app.remember_after_publish(args.world, sync)
        print(f"Repositório {sync.index.repo} criado, mundo publicado na versão 1.")
        return 0

    if plan.action is not SyncAction.PUSH and not args.force:
        print(f"Nada a enviar: {plan.reason}", file=sys.stderr)
        return 1

    manifest = sync.push(args.world, progress=_progress)
    print(f"Publicada a versão {manifest.world_version}.")
    return 0


def cmd_host(app: App, args) -> int:
    session = app.session_for(args.world)

    interrompida = session.find_interrupted_session(args.world)
    if interrompida and interrompida.has_unpublished_progress:
        print("Havia uma sessão sua interrompida com progresso não publicado. Retomando…")
        session.resume_interrupted(args.world, interrompida, progress=_progress)

    manifest = session.host(args.world, force=args.force, progress=_progress)
    if manifest is None:
        print("O jogo fechou sem mudanças no mundo. Nada foi publicado.")
    else:
        print(f"Sessão encerrada. Mundo publicado na versão {manifest.world_version}.")
    return 0


def cmd_log(app: App, args) -> int:
    sync = app.sync_for(args.world)
    nomes = sync.index.list_dir("sessions")
    if not nomes:
        print("Nenhuma sessão registrada ainda.")
        return 0

    print(f"{'ver':>4}  {'host':<16} {'quando':<17} {'duração':>8}  {'tamanho':>9}")
    for nome in nomes[-args.limit :]:
        raw, _ = sync.index.read_json(f"sessions/{nome}")
        if raw is None:
            continue
        minutos = int(raw.get("duration_s", 0)) // 60
        print(
            f"{raw['world_version']:>4}  {raw['host']:<16} "
            f"{raw['started_at'][:16].replace('T', ' '):<17} "
            f"{minutos:>6} min  {_human(raw.get('save_bytes', 0)):>9}"
        )
    return 0


def cmd_unlock(app: App, args) -> int:
    session = app.session_for(args.world)
    lock, sha, stale = session.inspect_lock()
    if lock is None:
        print("O mundo não está travado.")
        return 0

    print(f"Travado por {lock.holder} desde {lock.since:%d/%m %H:%M UTC}.")
    if not stale and not args.force:
        print(
            "Esse lock é recente — a pessoa pode estar jogando agora. "
            "Use --force se tiver certeza.",
            file=sys.stderr,
        )
        return 1

    from . import layout
    from .domain.models import FREE_LOCK

    sync = app.sync_for(args.world)
    sync.index.write_json(
        layout.LOCK_PATH, FREE_LOCK, sha=sha, message=f"lock liberado à força por {sync.who()}"
    )
    print("Lock liberado.")
    return 0


def cmd_config(app: App, args) -> int:
    """Mostra os quatro caminhos e **de onde cada um veio**.

    É o comando de suporte: quando algo falhar na casa de um amigo, isto
    responde "por que ele está olhando na pasta errada?" sem pedir print de tela.
    """
    from . import build_info
    from .adapters.settings import FIELDS, LABELS

    login = (
        "código de 8 caracteres (OAuth App configurado)"
        if build_info.CLIENT_ID
        else "token pessoal (este build não tem OAuth App)"
    )
    print(f"Versão:                  {__version__} — {build_info.describe()}")
    print(f"Forma de login:          {login}")
    print(f"Arquivo de configuração: {app.settings_store.path}")
    print(f"Mundos vinculados:       {app.registry.path}")
    print(f"Conta do GitHub:         {'conectado' if app.is_signed_in else 'não conectado'}")
    print()

    detectados = {
        "zomboid_dir": app.folder.base,
        "game_dir": app.launcher.locate_game(),
        "steam_root": app.launcher.steam_root(),
        "work_dir": app.work_dir or (app.folder.base / ".pzshare-tmp"),
    }
    for field in FIELDS:
        override = app.overrides[field]
        valor = override.path or detectados[field] or "(não encontrado)"
        print(f"{LABELS[field]:<26} {valor}")
        # ASCII de propósito: `└─` não existe em cp1252, e o console do Windows
        # derrubava o processo inteiro aqui — justo no comando de suporte, que
        # é o que alguém roda quando já está com problema.
        print(f"{'':<26} \\_ {override.source.value}")

    mods = len(app.launcher.installed_workshop_ids())
    print()
    print(f"Mundos encontrados: {len(app.folder.list_worlds())}")
    print(f"Mods da Workshop assinados: {mods}")
    return 0


def cmd_unlink(app: App, args) -> int:
    repo = app._repo_for(args.world)
    app.unlink_world(args.world)
    print(f"'{args.world}' desvinculado de {repo or '(nenhum repositório)'}.")
    print("Nada foi apagado: save, configurações e repositório continuam onde estavam.")
    return 0


def cmd_gui(app: App, args) -> int:
    from .ui.main_window import run

    return run(app)


# --------------------------------------------------------------------------- #
# Montagem
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    # Opções globais válidas antes *ou* depois do subcomando. O `SUPPRESS` é o
    # que evita o valor do subcomando (ausente) sobrescrever o que foi passado
    # antes dele.
    comuns = argparse.ArgumentParser(add_help=False)
    comuns.add_argument(
        "--zomboid-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="Pasta Zomboid, se não for a padrão do sistema.",
    )

    parser = argparse.ArgumentParser(
        prog="pzshare",
        parents=[comuns],
        description="Revezamento de host para mundos multiplayer de Project Zomboid.",
    )
    parser.add_argument("--version", action="version", version=f"pzshare {__version__}")

    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("login", help="Entrar no GitHub", parents=[comuns])
    p.add_argument("--token", help="Usar um Personal Access Token em vez do Device Flow")
    p.add_argument("--no-browser", action="store_true", help="Não abrir o navegador sozinho")
    p.set_defaults(func=cmd_login)

    sub.add_parser("logout", help="Sair do GitHub", parents=[comuns]).set_defaults(
        func=cmd_logout
    )
    sub.add_parser("list", help="Listar os mundos conhecidos", parents=[comuns]).set_defaults(
        func=cmd_list
    )

    p = sub.add_parser("status", help="Comparar um mundo com a nuvem", parents=[comuns])
    p.add_argument("world")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("add", help="Vincular um mundo por link do GitHub", parents=[comuns])
    p.add_argument("link")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("pull", help="Baixar a versão da nuvem", parents=[comuns])
    p.add_argument("world")
    p.add_argument("--rescue", action="store_true", help="Guardar o save local antes de trocar")
    p.add_argument("--discard", action="store_true", help="Descartar o save local sem guardar")
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("push", help="Publicar o estado local", parents=[comuns])
    p.add_argument("world")
    p.add_argument("--public", action="store_true", help="Criar o repositório público")
    p.add_argument("--force", action="store_true", help="Publicar mesmo sem mudanças detectadas")
    p.set_defaults(func=cmd_push)

    p = sub.add_parser(
        "host", help="Sincronizar, abrir o jogo e publicar ao fechar", parents=[comuns]
    )
    p.add_argument("world")
    p.add_argument("--force", action="store_true", help="Assumir um lock abandonado")
    p.set_defaults(func=cmd_host)

    p = sub.add_parser("log", help="Histórico de sessões", parents=[comuns])
    p.add_argument("world")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("unlock", help="Liberar um lock preso", parents=[comuns])
    p.add_argument("world")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_unlock)

    sub.add_parser(
        "config", help="Mostrar onde o app está procurando as coisas", parents=[comuns]
    ).set_defaults(func=cmd_config)

    p = sub.add_parser("unlink", help="Desvincular um mundo do repositório", parents=[comuns])
    p.add_argument("world")
    p.set_defaults(func=cmd_unlink)

    p = sub.add_parser("gui", help="Abrir a janela", parents=[comuns])
    p.set_defaults(func=cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = App(zomboid_dir=getattr(args, "zomboid_dir", None))

    try:
        return args.func(app, args)
    except LockHeldError as erro:
        print(f"\n{erro}", file=sys.stderr)
        print("Use 'pzshare unlock' se tiver certeza de que ninguém está jogando.", file=sys.stderr)
        return 3
    except MissingMods as erro:
        print(f"\n{erro}", file=sys.stderr)
        print("Inscreva-se nos itens da Workshop e tente de novo.", file=sys.stderr)
        return 4
    except PzShareError as erro:
        print(f"\n{erro}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelado.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
