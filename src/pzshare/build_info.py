"""Dados carimbados no momento em que o executável foi construído.

Existe por um motivo específico: num `.exe` congelado **não há variável de
ambiente**. O ``CLIENT_ID`` do OAuth App era lido de `os.environ` em tempo de
execução, o que funciona rodando do código-fonte e falha silenciosamente no
binário — o build sairia sempre sem Device Flow, mesmo depois do App registrado.

A solução é o CI gravar um ``_build.py`` ao lado deste arquivo, logo antes de
chamar o PyInstaller. Rodando do código-fonte esse arquivo não existe, e tudo
cai nos valores vazios daqui.
"""

from __future__ import annotations

import os
import sys

try:  # gravado pelo CI; ausente quando se roda do código-fonte
    from ._build import BUILT_AT as _BUILT_AT
    from ._build import CLIENT_ID as _CLIENT_ID
    from ._build import TAG as _TAG
except ImportError:
    _CLIENT_ID = ""
    _TAG = ""
    _BUILT_AT = ""


CLIENT_ID = os.environ.get("PZSHARE_CLIENT_ID") or _CLIENT_ID
"""O ``client_id`` do OAuth App. Vazio = login só por token pessoal.

A variável de ambiente vence o valor embutido para que dê para testar um App
diferente sem reconstruir o executável.
"""

TAG = _TAG
"""A tag que originou este build, ex.: ``v0.1.0``. Vazio rodando do código."""

BUILT_AT = _BUILT_AT
"""Quando o CI construiu, em ISO 8601. Vazio rodando do código."""


def is_frozen() -> bool:
    """Estamos dentro de um executável do PyInstaller?"""
    return getattr(sys, "frozen", False)


def describe() -> str:
    """Uma linha para a tela "Sobre" e para o suporte."""
    if not TAG:
        return "rodando do código-fonte"
    return f"build {TAG} de {BUILT_AT}"
