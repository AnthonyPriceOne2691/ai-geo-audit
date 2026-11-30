"""Черновики наборов (Ч2.2б, A323, A324): создание, сохранение и удаление черновика — каждая
функция одной транзакцией через `writes.write`; набор рождается черновиком (1, 0)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.sets.models import CheckSet, CheckSetItem, CheckSetVersion, SetKind, VersionStatus
from ai_geo_audit.sets.validation import (
    checked_description,
    checked_models,
    clean_name,
    composition,
    free_name,
)
from ai_geo_audit.sets.writes import Outcome, write

CREATED = "создан: черновик 1"


async def create_set(
    session: AsyncSession,
    *,
    name: str,
    description: str = "",
    codes: Sequence[str],
    platform_models: str = "base",
) -> Outcome:
    """Набор и черновик (1, 0) с составом: имя, описание, модели и коды — по проверкам записи."""

    async def work(session: AsyncSession) -> Outcome:
        clean = clean_name(name)
        text = checked_description(description)
        models = checked_models(platform_models)
        items = await composition(session, codes)
        await free_name(session, clean)
        new_set = insert(CheckSet).values(name=clean, description=text, kind=SetKind.CUSTOM)
        set_id = await session.scalar(new_set.returning(CheckSet.id))
        draft = insert(CheckSetVersion).values(
            set_id=set_id, number=1, status=VersionStatus.DRAFT, platform_models=models
        )
        version_id = await session.scalar(draft.returning(CheckSetVersion.id))
        rows = [{"version_id": version_id, "code": code, "kind": kind} for code, kind in items]
        await session.execute(insert(CheckSetItem), rows)
        return Outcome(set_id, version_id, 1, 0, CREATED, True)

    return await write(session, work)
