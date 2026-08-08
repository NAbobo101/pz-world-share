"""Confere se os mods que o mundo exige estão instalados.

Motivo de existir: mods **não vão no pacote**. Eles são conteúdo da Steam
Workshop, baixado por assinatura, e o save só guarda as IDs. Se o próximo host
abrir o mundo sem os mesmos itens, o Zomboid não avisa direito — ele carrega o
mundo com os itens modificados faltando, o que na prática apaga construções,
veículos e itens dos jogadores.

Por isso a checagem é bloqueante antes de hospedar, e não um aviso.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.models import LocalWorld

WORKSHOP_ITEM_URL = "https://steamcommunity.com/sharedfiles/filedetails/?id={}"


@dataclass(frozen=True, slots=True)
class ModCheck:
    required: tuple[str, ...]
    installed: tuple[str, ...]
    missing: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.missing

    def subscribe_urls(self) -> tuple[str, ...]:
        """Links diretos para as páginas dos itens que faltam."""
        return tuple(WORKSHOP_ITEM_URL.format(item) for item in self.missing)


def check_mods(world: LocalWorld, installed_ids: set[str]) -> ModCheck:
    """Compara o ``WorkshopItems=`` do mundo com o que está assinado na máquina."""
    required = world.workshop_items
    present = tuple(item for item in required if item in installed_ids)
    missing = tuple(item for item in required if item not in installed_ids)
    return ModCheck(required=required, installed=present, missing=missing)
