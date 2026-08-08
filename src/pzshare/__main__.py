"""Ponto de entrada.

Sem argumentos abre a janela — é assim que os amigos do João vão usar. Com
argumentos, vira CLI.
"""

from __future__ import annotations

import contextlib
import sys


def _attach_windows_console() -> None:
    """Faz a CLI aparecer no ``cmd.exe`` mesmo num build sem console.

    O executável é construído com ``console=False``, senão uma janela preta
    ficaria atrás da interface o tempo todo. O efeito colateral é que a saída
    padrão vai para lugar nenhum — e ``PZWorldShare.exe config``, que é o
    comando de suporte, ficaria mudo justamente quando alguém precisa dele.

    ``AttachConsole(-1)`` pega emprestado o console de quem chamou. Falha em
    silêncio quando não há um (duplo clique, por exemplo), que é o certo.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ATTACH_PARENT_PROCESS = -1
        if not ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            return  # ninguém para escrever: duplo clique, serviço, etc.

        # `CONOUT$` e `CONIN$` são os nomes que o Windows dá ao console anexado.
        for nome, dispositivo, modo in (
            ("stdout", "CONOUT$", "w"),
            ("stderr", "CONOUT$", "w"),
            ("stdin", "CONIN$", "r"),
        ):
            with contextlib.suppress(OSError):
                # Sem gerenciador de contexto de propósito: o objetivo é um
                # arquivo que *não* fecha — ele passa a ser o stdout do processo.
                setattr(sys, nome, open(dispositivo, modo))  # noqa: SIM115
    except Exception:
        pass


def main() -> int:
    from .cli import main as cli_main

    if len(sys.argv) == 1:
        return cli_main(["gui"])

    _attach_windows_console()
    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
