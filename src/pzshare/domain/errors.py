"""Erros do domínio.

Todos herdam de PzShareError para que a UI possa capturar uma coisa só e
mostrar `str(erro)` direto ao usuário — as mensagens são escritas para ele,
não para o log.
"""

from __future__ import annotations


class PzShareError(Exception):
    """Base de todos os erros previsíveis do app."""


class WorldNotFound(PzShareError):
    """O mundo não existe nem no disco local nem no repositório remoto."""


class IntegrityError(PzShareError):
    """Um hash não bateu. O pacote está corrompido ou incompleto."""


class LockHeldError(PzShareError):
    """Outra pessoa está hospedando este mundo agora."""

    def __init__(self, holder: str, since_iso: str) -> None:
        super().__init__(f"{holder} está hospedando este mundo desde {since_iso}.")
        self.holder = holder
        self.since_iso = since_iso


class RemoteConflict(PzShareError):
    """O arquivo remoto mudou entre a leitura e a escrita (CAS falhou)."""


class AuthError(PzShareError):
    """Sem token válido do GitHub."""


class GameNotFound(PzShareError):
    """Não foi possível localizar a instalação do Project Zomboid."""


class MissingMods(PzShareError):
    """Faltam mods da Workshop que o mundo exige."""

    def __init__(self, missing: tuple[str, ...]) -> None:
        lista = ", ".join(missing)
        super().__init__(
            f"Faltam {len(missing)} mod(s) da Workshop para hospedar este mundo: {lista}"
        )
        self.missing = missing
