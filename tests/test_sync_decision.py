"""A tabela de decisão de sync.

Se algum destes testes ficar vermelho, alguém vai perder um mundo. Eles cobrem
os seis desfechos possíveis e, principalmente, os quatro caminhos que *não podem*
sobrescrever nada.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pzshare.domain.models import ArchivePart, Fingerprint, LocalState, Manifest
from pzshare.domain.sync_decision import (
    ConflictKind,
    SyncAction,
    decide,
    next_version,
    orphan_tag,
    release_tag,
)

NOW = datetime(2026, 8, 7, 20, 0, tzinfo=UTC)
REPO = "joao/world-share-servertest"


def fp(files: int = 1000, size: int = 500_000, mtime: float = 1_770_000_000.0) -> Fingerprint:
    return Fingerprint(file_count=files, total_bytes=size, newest_mtime=mtime)


def state(version: int, fingerprint: Fingerprint | None = None, repo: str = REPO) -> LocalState:
    return LocalState(
        repo=repo,
        base_version=version,
        fingerprint_at_sync=fingerprint or fp(),
        synced_at=NOW,
    )


def manifest(version: int) -> Manifest:
    return Manifest(
        server_name="servertest",
        world_version=version,
        release_tag=release_tag(version),
        archive_sha256="a" * 64,
        uncompressed_bytes=500_000,
        file_count=1000,
        parts=(ArchivePart(name="world-v1.tar.zst.part00", sha256="b" * 64, size=1234),),
        created_at=NOW,
        created_by="joao",
    )


# --------------------------------------------------------------------------- #
# Os seis desfechos
# --------------------------------------------------------------------------- #


def test_nada_em_lugar_nenhum():
    plan = decide(local_present=False, local_fingerprint=None, state=None, remote=None)
    assert plan.action is SyncAction.NOTHING


def test_so_remoto_baixa():
    plan = decide(local_present=False, local_fingerprint=None, state=None, remote=manifest(7))
    assert plan.action is SyncAction.PULL
    assert plan.remote_version == 7
    assert plan.local_version is None


def test_so_local_publica():
    plan = decide(local_present=True, local_fingerprint=fp(), state=None, remote=None)
    assert plan.action is SyncAction.INIT


def test_em_dia():
    marca = fp()
    plan = decide(
        local_present=True,
        local_fingerprint=marca,
        state=state(5, marca),
        remote=manifest(5),
        repo=REPO,
    )
    assert plan.action is SyncAction.IN_SYNC


def test_jogou_por_cima_da_versao_atual_envia():
    plan = decide(
        local_present=True,
        local_fingerprint=fp(files=1200, mtime=1_770_100_000.0),
        state=state(5, fp()),
        remote=manifest(5),
        repo=REPO,
    )
    assert plan.action is SyncAction.PUSH
    assert "6" in plan.reason  # a próxima versão aparece na explicação


def test_outro_hospedou_e_nada_mudou_aqui_baixa():
    marca = fp()
    plan = decide(
        local_present=True,
        local_fingerprint=marca,
        state=state(5, marca),
        remote=manifest(6),
        repo=REPO,
    )
    assert plan.action is SyncAction.PULL
    assert plan.local_version == 5
    assert plan.remote_version == 6


# --------------------------------------------------------------------------- #
# Os quatro conflitos — nenhum deles pode virar PULL ou PUSH silencioso
# --------------------------------------------------------------------------- #


def test_duas_sessoes_em_paralelo_da_conflito():
    plan = decide(
        local_present=True,
        local_fingerprint=fp(files=1200, mtime=1_770_100_000.0),
        state=state(5, fp()),
        remote=manifest(6),
        repo=REPO,
    )
    assert plan.action is SyncAction.CONFLICT
    assert plan.conflict is ConflictKind.BOTH_ADVANCED
    assert plan.needs_user_choice


def test_save_local_nao_rastreado_da_conflito():
    """O usuário já tinha um 'servertest' e colou o link de um repo alheio."""
    plan = decide(
        local_present=True, local_fingerprint=fp(), state=None, remote=manifest(3), repo=REPO
    )
    assert plan.action is SyncAction.CONFLICT
    assert plan.conflict is ConflictKind.UNTRACKED_LOCAL


def test_save_vinculado_a_outro_repositorio_da_conflito():
    plan = decide(
        local_present=True,
        local_fingerprint=fp(),
        state=state(5, repo="outro/repo"),
        remote=manifest(5),
        repo=REPO,
    )
    assert plan.action is SyncAction.CONFLICT
    assert plan.conflict is ConflictKind.FOREIGN_REPO


def test_remoto_regrediu_da_conflito():
    """Alguém apagou releases no GitHub; o save local é mais novo que o índice."""
    marca = fp()
    plan = decide(
        local_present=True,
        local_fingerprint=marca,
        state=state(9, marca),
        remote=manifest(4),
        repo=REPO,
    )
    assert plan.action is SyncAction.CONFLICT
    assert plan.conflict is ConflictKind.REMOTE_REWOUND


# --------------------------------------------------------------------------- #
# Detecção de mudança
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "mudado",
    [
        fp(files=1001),
        fp(size=500_001),
        fp(mtime=1_770_000_100.0),
    ],
    ids=["contagem", "tamanho", "mtime"],
)
def test_qualquer_eixo_da_impressao_digital_marca_mudanca(mudado):
    assert mudado.differs_from(fp())


def test_arredondamento_ao_gravar_o_estado_nao_conta_como_mudanca():
    """`to_json` grava o mtime com três casas; a tolerância cobre só isso.

    Ela é apertada de propósito: cada fração de segundo de folga é uma janela em
    que uma sessão curta passaria por 'nada mudou' e não seria publicada.
    """
    assert not fp(mtime=1_770_000_000.0004).differs_from(fp(mtime=1_770_000_000.0))


def test_meio_segundo_de_diferenca_ja_conta_como_mudanca():
    assert fp(mtime=1_770_000_000.5).differs_from(fp(mtime=1_770_000_000.0))


def test_sem_referencia_tudo_conta_como_mudado():
    assert fp().differs_from(None)


# --------------------------------------------------------------------------- #
# Nomes de versão e tag
# --------------------------------------------------------------------------- #


def test_primeira_versao_e_um():
    assert next_version(None) == 1
    assert next_version(manifest(11)) == 12


def test_tag_de_resgate_higieniza_o_autor():
    assert orphan_tag(6, "joão silva/2") == "orphan-v6-jo-o-silva-2"
    assert orphan_tag(6, "!!!") == "orphan-v6-anon"
