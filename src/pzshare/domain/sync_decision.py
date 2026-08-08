"""A decisão "baixar ou enviar?", isolada como função pura.

Este é o ponto do sistema onde um bug custa o mundo inteiro de alguém, então ele
mora sozinho, sem I/O, e é coberto por uma tabela de testes. A regra que governa
tudo: **nenhum caminho aqui sobrescreve dados sem que o usuário confirme**.
Quando as duas pontas divergiram, a resposta é ``CONFLICT``, nunca um palpite.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .models import Fingerprint, LocalState, Manifest


class SyncAction(Enum):
    NOTHING = "nothing"
    """Nem local nem remoto — não há mundo nenhum."""

    IN_SYNC = "in_sync"
    """O local descende da versão remota atual e não mudou desde então."""

    PULL = "pull"
    """O remoto está à frente e o local não tem nada a perder."""

    PUSH = "push"
    """O local está à frente: jogou-se em cima da versão remota atual."""

    INIT = "init"
    """Existe mundo local mas nenhum remoto ainda — primeira publicação."""

    CONFLICT = "conflict"
    """As duas pontas avançaram. Exige escolha do usuário."""


class ConflictKind(Enum):
    BOTH_ADVANCED = "both_advanced"
    """Alguém hospedou lá enquanto se jogava aqui."""

    UNTRACKED_LOCAL = "untracked_local"
    """Existe save local com este nome, mas ele nunca foi vinculado a este repo."""

    REMOTE_REWOUND = "remote_rewound"
    """O remoto está numa versão anterior à que este save já conhecia."""

    FOREIGN_REPO = "foreign_repo"
    """O save local está vinculado a outro repositório."""


@dataclass(frozen=True, slots=True)
class SyncPlan:
    action: SyncAction
    reason: str
    """Frase pronta para a UI, em português, explicando o porquê."""

    local_version: int | None = None
    remote_version: int | None = None
    conflict: ConflictKind | None = None

    @property
    def needs_user_choice(self) -> bool:
        return self.action is SyncAction.CONFLICT


def decide(
    *,
    local_present: bool,
    local_fingerprint: Fingerprint | None,
    state: LocalState | None,
    remote: Manifest | None,
    repo: str | None = None,
) -> SyncPlan:
    """Resolve o que fazer com um mundo, comparando disco e nuvem.

    Args:
        local_present: existe a pasta do save no disco.
        local_fingerprint: impressão digital atual do save (``None`` se ausente).
        state: o ``.pzshare/state.json`` lido de dentro do save, se houver.
        remote: o ``manifest.json`` do repositório, se houver.
        repo: o repositório com que se está comparando, ``"owner/nome"``.
    """
    if not local_present and remote is None:
        return SyncPlan(SyncAction.NOTHING, "Não há mundo local nem remoto.")

    if not local_present:
        assert remote is not None
        return SyncPlan(
            SyncAction.PULL,
            f"O mundo não existe neste computador. Baixar a versão {remote.world_version}.",
            local_version=None,
            remote_version=remote.world_version,
        )

    if remote is None:
        return SyncPlan(
            SyncAction.INIT,
            "O mundo existe só aqui. Publicar a primeira versão no GitHub.",
            local_version=state.base_version if state else 0,
            remote_version=None,
        )

    # Daqui para baixo as duas pontas existem.
    if state is None:
        return SyncPlan(
            SyncAction.CONFLICT,
            "Já existe um save com este nome aqui, mas ele nunca foi vinculado a este "
            "repositório. Não dá para saber qual dos dois é mais novo.",
            local_version=None,
            remote_version=remote.world_version,
            conflict=ConflictKind.UNTRACKED_LOCAL,
        )

    if repo is not None and state.repo != repo:
        return SyncPlan(
            SyncAction.CONFLICT,
            f"Este save está vinculado a {state.repo}, não a {repo}.",
            local_version=state.base_version,
            remote_version=remote.world_version,
            conflict=ConflictKind.FOREIGN_REPO,
        )

    dirty = local_fingerprint is not None and local_fingerprint.differs_from(
        state.fingerprint_at_sync
    )
    base = state.base_version
    head = remote.world_version

    if base > head:
        return SyncPlan(
            SyncAction.CONFLICT,
            f"O save daqui descende da versão {base}, mas o repositório está na {head}. "
            "Alguma release foi apagada no GitHub.",
            local_version=base,
            remote_version=head,
            conflict=ConflictKind.REMOTE_REWOUND,
        )

    if base == head:
        if dirty:
            return SyncPlan(
                SyncAction.PUSH,
                f"Jogou-se aqui em cima da versão {head}. Enviar a versão {head + 1}.",
                local_version=base,
                remote_version=head,
            )
        return SyncPlan(
            SyncAction.IN_SYNC,
            f"Tudo em dia na versão {head}.",
            local_version=base,
            remote_version=head,
        )

    # base < head: alguém hospedou depois de você.
    if dirty:
        return SyncPlan(
            SyncAction.CONFLICT,
            f"Outra pessoa já publicou a versão {head}, mas este save também mudou desde "
            f"a versão {base}. Duas sessões correram em paralelo.",
            local_version=base,
            remote_version=head,
            conflict=ConflictKind.BOTH_ADVANCED,
        )

    return SyncPlan(
        SyncAction.PULL,
        f"Outra pessoa hospedou. Baixar a versão {head} por cima da {base}.",
        local_version=base,
        remote_version=head,
    )


def next_version(remote: Manifest | None) -> int:
    """A versão que uma nova publicação vai ocupar."""
    return 1 if remote is None else remote.world_version + 1


def release_tag(version: int) -> str:
    return f"world-v{version}"


_TAG_SAFE = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


def orphan_tag(version: int, author: str) -> str:
    """Tag da release de resgate criada quando o usuário abandona um save divergente.

    Restrito a ASCII de propósito: isto vira uma ref de git, e login com acento
    ou espaço geraria uma tag que o GitHub aceita mas as ferramentas tropeçam.
    """
    safe = "".join(c if c in _TAG_SAFE else "-" for c in author).strip("-") or "anon"
    return f"orphan-v{version}-{safe}"
