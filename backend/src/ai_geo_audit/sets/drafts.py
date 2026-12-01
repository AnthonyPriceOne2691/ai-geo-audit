"""Черновики наборов (Ч2.2б, A323, A324, A326, A328, A329, A332): создание, сохранение и удаление
черновика — каждая функция одной транзакцией через `writes.write`; набор рождается черновиком
(1, 0). Сохранение и удаление — по знаку правки; исход без записи — с версией из знака."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import delete, insert, update
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.sets.models import CheckSet, CheckSetItem, CheckSetVersion, SetKind, VersionStatus
from ai_geo_audit.sets.publication import UNCHANGED
from ai_geo_audit.sets.service import SetRefusedError
from ai_geo_audit.sets.validation import (
    IN_ARCHIVE,
    NO_DRAFT,
    checked_description,
    checked_models,
    checked_sign,
    clean_name,
    codes_in,
    composition,
    custom_set,
    free_name,
    signed_draft,
    versions_of,
)
from ai_geo_audit.sets.writes import Outcome, write

CREATED = "создан: черновик 1"
SAVED = "сохранён: черновик {}, сохранений {}"
DISCARDED = "черновик {} удалён"
WHOLE = "набор удалён целиком"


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


async def save_draft(
    session: AsyncSession,
    set_id: int,
    *,
    expected: tuple[int, int],
    codes: Sequence[str],
    platform_models: str | None = None,
) -> Outcome:
    """Черновик целиком: есть — состав и модели заменяются, `saves` + 1; нет — новый max + 1 со
    знаком активной; тот же состав множеством и модели — без записи; набор в архиве — отказ."""

    async def work(session: AsyncSession) -> Outcome:
        sign = checked_sign(expected)
        await custom_set(session, set_id)
        found = await versions_of(session, set_id)
        if found.active is None and found.archived:
            raise SetRefusedError(IN_ARCHIVE)
        if found.draft is not None:
            base = signed_draft(found.draft, sign)
        elif found.active is not None and (found.active.id, found.active.saves) == sign:
            base = found.active
        else:
            raise SetRefusedError(NO_DRAFT)
        models = (
            base.platform_models if platform_models is None else checked_models(platform_models)
        )
        items = await composition(session, codes)
        same = {code for code, _ in items} == await codes_in(session, base.id)
        if same and models == base.platform_models:
            return Outcome(set_id, base.id, base.number, base.saves, UNCHANGED, False)
        if base is found.draft:
            version_id, number, saves = base.id, base.number, base.saves + 1
            await session.execute(delete(CheckSetItem).where(CheckSetItem.version_id == version_id))
            await session.execute(
                update(CheckSetVersion)
                .where(CheckSetVersion.id == version_id)
                .values(saves=saves, platform_models=models)
            )
        else:
            number, saves = found.top + 1, 0
            draft = insert(CheckSetVersion).values(
                set_id=set_id, number=number, status=VersionStatus.DRAFT, platform_models=models
            )
            version_id = (await session.execute(draft.returning(CheckSetVersion.id))).scalar_one()
        rows = [{"version_id": version_id, "code": code, "kind": kind} for code, kind in items]
        await session.execute(insert(CheckSetItem), rows)
        return Outcome(set_id, version_id, number, saves, SAVED.format(number, saves), True)

    return await write(session, work)


async def discard_draft(
    session: AsyncSession, set_id: int, *, expected: tuple[int, int]
) -> Outcome:
    """Черновик по знаку — сначала строки, затем версия; набор без публикаций — целиком."""

    async def work(session: AsyncSession) -> Outcome:
        sign = checked_sign(expected)
        await custom_set(session, set_id)
        found = await versions_of(session, set_id)
        draft = signed_draft(found.draft, sign)
        await session.execute(delete(CheckSetItem).where(CheckSetItem.version_id == draft.id))
        await session.execute(delete(CheckSetVersion).where(CheckSetVersion.id == draft.id))
        if found.active is None and not found.archived:
            await session.execute(delete(CheckSet).where(CheckSet.id == set_id))
            return Outcome(None, None, None, None, WHOLE, True)
        words = DISCARDED.format(draft.number)
        return Outcome(set_id, draft.id, draft.number, draft.saves, words, True)

    return await write(session, work)
