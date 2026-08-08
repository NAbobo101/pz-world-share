"""Ponto de entrada.

Sem argumentos abre a janela — é assim que os amigos do João vão usar. Com
argumentos, vira CLI.
"""

from __future__ import annotations

import sys


def main() -> int:
    from .cli import main as cli_main

    if len(sys.argv) == 1:
        return cli_main(["gui"])
    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
