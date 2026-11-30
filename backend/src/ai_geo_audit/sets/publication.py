"""Публикация, архив и описание наборов (Ч2.2б, A339) — каждая функция одной транзакцией через
`writes.write`. Описание правится на месте, без версии и без знака: истории у него нет."""

from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.sets.models import CheckSet
from ai_geo_audit.sets.validation import checked_description, custom_set
from ai_geo_audit.sets.writes import Outcome, write

DESCRIBED = "описание сохранено"
UNCHANGED = "ничего не меняется"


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
