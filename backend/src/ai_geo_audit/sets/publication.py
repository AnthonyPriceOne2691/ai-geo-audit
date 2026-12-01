"""Публикация, архив и описание наборов (Ч2.2б, A325, A327, A336, A339) — каждая функция одной
транзакцией через `writes.write`. Публикация — по знаку черновика, два шага одной транзакции;
повтор — по знаку активной, без записи. Описание правится на месте, без версии и без знака:
истории у него нет."""

from __future__ import annotations

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.sets.models import CheckSet, CheckSetVersion, VersionStatus
from ai_geo_audit.sets.validation import (
    checked_description,
    checked_sign,
    codes_in,
    composition,
    custom_set,
    signed_draft,
    versions_of,
)
from ai_geo_audit.sets.writes import Outcome, write

DESCRIBED = "описание сохранено"
UNCHANGED = "ничего не меняется"
PUBLISHED = "опубликован: версия {}"
ALREADY = "уже опубликован: версия {}"


async def set_description(session: AsyncSession, set_id: int, *, description: str) -> Outcome:
    """Новое описание своего набора; то же — без записи; встроенный и нет набора — отказ."""

    async def work(session: AsyncSession) -> Outcome:
        text = checked_description(description)
        owner = await custom_set(session, set_id)
        if owner.description == text:
            return Outcome(set_id, None, None, None, UNCHANGED, False)
        await session.execute(
            update(CheckSet).where(CheckSet.id == set_id).values(description=text)
        )
        return Outcome(set_id, None, None, None, DESCRIBED, True)

    return await write(session, work)


async def publish(session: AsyncSession, set_id: int, *, expected: tuple[int, int]) -> Outcome:
    """Два шага одной транзакции: прежняя активная — в архив, затем черновик — в активные; даты —
    `now()` одной транзакции. Знак активной без черновика — «уже опубликован», без записи."""

    async def work(session: AsyncSession) -> Outcome:
        sign = checked_sign(expected)
        await custom_set(session, set_id)
        found = await versions_of(session, set_id)
        active = found.active
        if found.draft is None and active is not None and (active.id, active.saves) == sign:
            words = ALREADY.format(active.number)
            return Outcome(set_id, active.id, active.number, active.saves, words, False)
        draft = signed_draft(found.draft, sign)
        await composition(session, sorted(await codes_in(session, draft.id)))
        if active is not None:
            await session.execute(
                update(CheckSetVersion)
                .where(CheckSetVersion.id == active.id)
                .values(status=VersionStatus.ARCHIVED, archived_at=func.now())
            )
        await _activate(session, draft.id)
        words = PUBLISHED.format(draft.number)
        return Outcome(set_id, draft.id, draft.number, draft.saves, words, True)

    return await write(session, work)


async def _activate(session: AsyncSession, version_id: int) -> None:
    """Шаг 2 публикации: черновик — в активные (частичный индекс одной активной)."""
    await session.execute(
        update(CheckSetVersion)
        .where(CheckSetVersion.id == version_id)
        .values(status=VersionStatus.ACTIVE, published_at=func.now())
    )
