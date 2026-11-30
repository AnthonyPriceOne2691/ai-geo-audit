"""Набор словами (Ч2.2б, A323, A335): статус, версии и счёт по видам кодов — одним снимком.

Своя транзакция только чтения `REPEATABLE READ` — уровень ставится первым запросом: в начатой
транзакции — отказ. Версии — активная и черновик, у набора в архиве — последняя архивная; метрики и
проверки выдачи — только коды каталогов, как у `ai_block`; «из M» — активная редакция.
"""

from __future__ import annotations

from typing import Final, NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.reference.models import ReferenceCheck
from ai_geo_audit.reference.store import NOT_LOADED, NotLoadedError, active_revision
from ai_geo_audit.sets.models import (
    CheckSet,
    CheckSetItem,
    CheckSetVersion,
    ItemKind,
    PlatformModels,
    SetKind,
    VersionStatus,
)
from ai_geo_audit.sets.service import ANSWER_CODES, METRIC_CODES, SetRefusedError, ai_block
from ai_geo_audit.sets.validation import NO_SET

NOT_FRESH: Final = "чтение набора — с новой транзакции: закройте начатую и повторите"
MODELS: Final = {
    PlatformModels.BASE: "модели платформ — базовый",
    PlatformModels.LITE: "модели платформ — с экономией",
}
_SNAPSHOT: Final = {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}


class VersionView(NamedTuple):
    version_id: int
    number: int
    saves: int
    status: str
    checks: str
    metrics: str
    answers: str
    block: str
    models: str


class Description(NamedTuple):
    set_id: int
    name: str
    description: str
    kind: str
    status: str
    versions: tuple[VersionView, ...]


async def describe(session: AsyncSession, set_id: int) -> Description:
    """Набор словами одним снимком; нет набора, нет справочника, начатая транзакция — отказ."""
    if session.in_transaction():
        raise SetRefusedError(NOT_FRESH)
    await session.connection(execution_options=_SNAPSHOT)
    try:
        return await _read(session, set_id)
    except NotLoadedError:
        raise SetRefusedError(NOT_LOADED) from None
    finally:
        await session.rollback()


async def _read(session: AsyncSession, set_id: int) -> Description:
    # набор и версии — из базы, не из карты сессии: удержанный объект прячет чужую правку
    owner = await session.get(CheckSet, set_id, populate_existing=True)
    if owner is None:
        raise SetRefusedError(NO_SET.format(set_id))
    revision = await active_revision(session)
    rows = select(ReferenceCheck.code).where(ReferenceCheck.revision_id == revision.id)
    checks = set((await session.scalars(rows)).all())
    query = select(CheckSetVersion).where(CheckSetVersion.set_id == set_id)
    query = query.execution_options(populate_existing=True).order_by(CheckSetVersion.number)
    versions = (await session.scalars(query)).all()
    active = [v for v in versions if v.status == VersionStatus.ACTIVE]
    drafts = [v for v in versions if v.status == VersionStatus.DRAFT]
    archived = [v for v in versions if v.status == VersionStatus.ARCHIVED]
    shown = active + drafts or archived[-1:]
    views = tuple([await _view(session, owner, version, checks) for version in shown])
    status = _status(active, drafts, archived)
    return Description(owner.id, owner.name, owner.description, owner.kind.value, status, views)


def _status(
    active: list[CheckSetVersion], drafts: list[CheckSetVersion], archived: list[CheckSetVersion]
) -> str:
    if active:
        return f"активен, есть черновик правки {drafts[0].number}" if drafts else "активен"
    return "в архиве" if archived else "черновик"


async def _view(
    session: AsyncSession, owner: CheckSet, version: CheckSetVersion, checks: set[str]
) -> VersionView:
    if owner.kind == SetKind.ALL_CHECKS:
        counts = (len(checks), len(METRIC_CODES), len(ANSWER_CODES))
    else:
        codes = await _codes(session, version.id)
        counts = (
            len(codes[ItemKind.CHECK] & checks),
            len(codes[ItemKind.METRIC] & set(METRIC_CODES)),
            len(codes[ItemKind.ANSWER] & set(ANSWER_CODES)),
        )
    block = await ai_block(session, version.id)
    return VersionView(
        version.id,
        version.number,
        version.saves,
        version.status.value,
        f"проверок {counts[0]} из {len(checks)}",
        f"метрик {counts[1]} из {len(METRIC_CODES)}",
        f"проверок выдачи {counts[2]} из {len(ANSWER_CODES)}",
        f"блок AI-видимости — {block}",
        MODELS[version.platform_models],
    )


async def _codes(session: AsyncSession, version_id: int) -> dict[ItemKind, set[str]]:
    query = select(CheckSetItem.kind, CheckSetItem.code).where(
        CheckSetItem.version_id == version_id
    )
    found: dict[ItemKind, set[str]] = {kind: set() for kind in ItemKind}
    for kind, code in (await session.execute(query)).all():
        found[kind].add(code)
    return found
