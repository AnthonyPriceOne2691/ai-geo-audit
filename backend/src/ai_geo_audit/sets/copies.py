"""Копия набора (Ч2.2б, A333) из опубликованной версии одной транзакцией через `writes.write`;
копия встроенного — снимок `codes_of` активной редакции. Рождение набора `new_set` — общее с
`create_set`, лежит здесь по доле порч: в `drafts.py` доля 3/4 вышла бы за 1000 с (decisions)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.reference.store import active_revision
from ai_geo_audit.sets.models import CheckSet, CheckSetItem, CheckSetVersion, SetKind, VersionStatus
from ai_geo_audit.sets.service import NO_VERSION, SetRefusedError, codes_of
from ai_geo_audit.sets.validation import clean_name, composition, free_name
from ai_geo_audit.sets.writes import Outcome, write

COPIED: Final = "скопирован: черновик 1"
UNPUBLISHED: Final = (
    "копируется опубликованная версия — опубликуйте черновик или возьмите активную версию"
)
#: Версия и её набор — столбцами, а не объектами: удержанный вызывающим объект прячет чужую правку;
#: состав встроенного — `codes_of` (его вид, имя и статус неизменны).
_SOURCE: Final = select(
    CheckSetVersion.status, CheckSetVersion.platform_models, CheckSet.kind, CheckSet.description
).join_from(CheckSetVersion, CheckSet)


async def new_set(
    session: AsyncSession,
    name: str,
    description: str,
    models: str,
    items: Sequence[tuple[str, str]],
    words: str,
) -> Outcome:
    """Набор и черновик (1, 0) с составом `items` под замком записи — у `create_set` и
    `copy_set`: имя занято без учёта регистра — отказ."""
    await free_name(session, name)
    new = insert(CheckSet).values(name=name, description=description, kind=SetKind.CUSTOM)
    set_id = await session.scalar(new.returning(CheckSet.id))
    draft = insert(CheckSetVersion).values(
        set_id=set_id, number=1, status=VersionStatus.DRAFT, platform_models=models
    )
    version_id = await session.scalar(draft.returning(CheckSetVersion.id))
    rows = [{"version_id": version_id, "code": code, "kind": kind} for code, kind in items]
    await session.execute(insert(CheckSetItem), rows)
    return Outcome(set_id, version_id, 1, 0, words, True)


async def copy_set(session: AsyncSession, version_id: int, *, name: str) -> Outcome:
    """Набор `name` и черновик (1, 0) с составом и моделями версии `version_id`, описание — её
    набора; имя — по правилам `create_set`; нет версии и черновик — отказ."""

    async def work(session: AsyncSession) -> Outcome:
        clean = clean_name(name)
        query = _SOURCE.where(CheckSetVersion.id == version_id)
        found = (await session.execute(query)).first()
        if found is None:
            raise SetRefusedError(NO_VERSION.format(version_id))
        status, models, kind, description = found
        if status == VersionStatus.DRAFT:
            raise SetRefusedError(UNPUBLISHED)
        if kind == SetKind.ALL_CHECKS:
            revision = await active_revision(session)
            items = await composition(session, await codes_of(session, version_id, revision.id))
        else:
            rows = select(CheckSetItem.code, CheckSetItem.kind)
            rows = rows.where(CheckSetItem.version_id == version_id)
            items = [(code, kind) for code, kind in (await session.execute(rows)).all()]
        return await new_set(session, clean, description, models, items, COPIED)

    return await write(session, work)
