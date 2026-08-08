"""A injeção do ``CLIENT_ID`` no momento do build.

Este módulo existe por causa de uma falha que só apareceria no executável: num
`.exe` congelado não há variável de ambiente, então ler o ``client_id`` de
``os.environ`` em tempo de execução daria sempre vazio — e o build sairia sem
Device Flow mesmo com o OAuth App registrado, sem erro nenhum que denunciasse.

Como o valor real só é gravado pelo CI, os testes montam um ``_build.py``
falso e recarregam o módulo.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

import pzshare
from pzshare import build_info

BUILD_MODULE = Path(pzshare.__file__).parent / "_build.py"


@pytest.fixture()
def sem_build_py():
    """Garante que o `_build.py` não existe e devolve o módulo recarregado."""
    assert not BUILD_MODULE.exists(), (
        "_build.py existe no código-fonte — ele deveria ser gerado só pelo CI "
        "e estar no .gitignore."
    )
    yield importlib.reload(build_info)
    importlib.reload(build_info)


@pytest.fixture()
def com_build_py():
    """Escreve um `_build.py` como o CI faria, e limpa depois.

    O ``invalidate_caches()`` não é zelo excessivo. O importador guarda a
    listagem de cada pasta indexada pelo mtime dela, e o mtime tem resolução de
    um segundo em boa parte dos sistemas de arquivo. Criar o ``_build.py`` e
    importá-lo no mesmo segundo faz o Python não enxergar o arquivo que ele
    mesmo acabou de escrever: o ``from ._build import ...`` levanta
    ``ImportError``, o ``build_info`` cai no valor vazio e o teste falha
    dizendo que o carimbo não chegou. Falhava mais ou menos uma vez em três,
    conforme a máquina.
    """
    BUILD_MODULE.write_text(
        'CLIENT_ID = "Iv1.doCarimbo"\nTAG = "v9.9.9"\nBUILT_AT = "2026-08-08T03:00:00Z"\n',
        encoding="utf-8",
    )
    sys.modules.pop("pzshare._build", None)
    importlib.invalidate_caches()
    yield importlib.reload(build_info)

    BUILD_MODULE.unlink(missing_ok=True)
    sys.modules.pop("pzshare._build", None)
    importlib.invalidate_caches()
    importlib.reload(build_info)


def test_rodando_do_codigo_fonte_nao_ha_client_id(sem_build_py, monkeypatch):
    monkeypatch.delenv("PZSHARE_CLIENT_ID", raising=False)
    modulo = importlib.reload(build_info)

    assert modulo.CLIENT_ID == ""
    assert modulo.TAG == ""
    assert modulo.describe() == "rodando do código-fonte"


def test_o_ci_carimba_o_client_id_no_binario(com_build_py, monkeypatch):
    """O caso que a versão anterior errava silenciosamente."""
    monkeypatch.delenv("PZSHARE_CLIENT_ID", raising=False)
    modulo = importlib.reload(build_info)

    assert modulo.CLIENT_ID == "Iv1.doCarimbo"
    assert modulo.TAG == "v9.9.9"
    assert "v9.9.9" in modulo.describe()


def test_a_variavel_de_ambiente_vence_o_carimbo(com_build_py, monkeypatch):
    """Permite apontar um OAuth App de teste sem reconstruir o executável."""
    monkeypatch.setenv("PZSHARE_CLIENT_ID", "Iv1.deTeste")
    modulo = importlib.reload(build_info)

    assert modulo.CLIENT_ID == "Iv1.deTeste"


def test_o_gh_auth_enxerga_o_valor_carimbado(com_build_py, monkeypatch):
    """De nada adianta o carimbo se o módulo que usa o valor não o vir."""
    monkeypatch.delenv("PZSHARE_CLIENT_ID", raising=False)
    importlib.reload(build_info)
    from pzshare.adapters import gh_auth

    recarregado = importlib.reload(gh_auth)
    assert recarregado.CLIENT_ID == "Iv1.doCarimbo"

    importlib.reload(build_info)
    importlib.reload(gh_auth)


def test_sem_client_id_o_device_flow_recusa_comecar(sem_build_py, monkeypatch):
    """E recusa com uma mensagem, não com um erro de rede confuso."""
    monkeypatch.delenv("PZSHARE_CLIENT_ID", raising=False)
    from pzshare.adapters.gh_auth import DeviceFlow
    from pzshare.domain.errors import AuthError

    with pytest.raises(AuthError, match="OAuth App"):
        DeviceFlow(client_id="").start()


def test_nao_estamos_congelados_rodando_os_testes():
    assert not build_info.is_frozen()
