"""Entrada do executável congelado. Não use isto rodando do código-fonte.

Existe por uma limitação do PyInstaller: ele executa o script de entrada como
**módulo de topo**, não como parte de um pacote. Apontá-lo direto para
``src/pzshare/__main__.py`` faz todos os imports relativos de lá
(``from .cli import main``) morrerem com *"attempted relative import with no
known parent package"* — e, pior, faz a análise estática parar ali, produzindo
um binário de 7 MB sem o PySide6 dentro.

Este arquivo resolve os dois problemas de uma vez: importando ``pzshare`` pelo
nome absoluto, o pacote é montado corretamente e o PyInstaller consegue seguir
as dependências até o fim.

Do lado do código-fonte nada muda — ``python -m pzshare`` e o comando
``pzshare`` do ``pyproject.toml`` continuam entrando por ``pzshare/__main__.py``.
"""

from pzshare.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
