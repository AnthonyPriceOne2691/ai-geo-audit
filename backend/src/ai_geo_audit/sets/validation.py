"""Проверки записи наборов (Ч2.2б, A324, A328, A331, A339): имя, описание, модели, состав, свой
набор, знак правки и версии набора под замком.

Отказы — словами с подсказкой «что делать» (L36), несколько причин состава — по строке на каждую.
Код проверки — из активной редакции справочника, коды метрик и проверок выдачи — из каталогов
Ч2.2; вид строки — по каталогу, остальное — проверка. Имя — без пробелов по краям, длина — до
свёртки регистра; занятое сверяется `casefold` (проба 5 шага 0, L132). Описание — как есть. Знак
правки — пара целых «id версии, сохранений»; версии и знак — из базы, не из карты сессии.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.reference.models import ReferenceCheck
from ai_geo_audit.reference.store import active_revision
from ai_geo_audit.sets.models import (
    CheckSet,
    CheckSetItem,
    CheckSetVersion,
    ItemKind,
    PlatformModels,
    SetKind,
    VersionStatus,
)
from ai_geo_audit.sets.service import ANSWER_CODES, METRIC_CODES, SetRefusedError

NAME: Final = "имя набора — от 1 до 200 знаков без пробелов по краям — поправьте имя"
NAME_TAKEN: Final = "имя занято: {} — выберите другое имя"
DESCRIPTION: Final = "описание — до 1000 знаков — сократите описание"
MODELS: Final = "модели платформ — base или lite, а не {} — выберите base или lite"
NO_CODES: Final = "в наборе нет ни одного кода — отметьте хотя бы одну проверку или метрику"
STRANGER: Final = (
    "кода {} нет ни в справочнике (редакция {}), ни в каталогах — уберите его из состава"
)
TWICE: Final = "код {} дважды — оставьте один"
NO_SET: Final = "набора с id {} нет — перечитайте наборы"
BUILTIN: Final = "встроенный набор не правится и не уходит в архив — сделайте копию"
IN_ARCHIVE: Final = "набор в архиве — сделайте копию"
NOT_A_SIGN: Final = "знак правки — нужно точное число: id версии и сохранений — перечитайте набор"
CHANGED: Final = "черновик изменён после того, как вы его видели — перечитайте набор"
OTHER_DRAFT: Final = "есть черновик правки {} — перечитайте набор"
NO_DRAFT: Final = "черновика нет — перечитайте набор"
NAME_LIMIT: Final = 200
DESCRIPTION_LIMIT: Final = 1000


def clean_name(name: str) -> str:
    """Имя без пробелов по краям, 1–200 знаков — иначе отказ."""
    clean = name.strip()
    if not 1 <= len(clean) <= NAME_LIMIT:
        raise SetRefusedError(NAME)
    return clean


def checked_description(description: str) -> str:
    """Описание как есть, до 1000 знаков — иначе отказ."""
    if len(description) > DESCRIPTION_LIMIT:
        raise SetRefusedError(DESCRIPTION)
    return description


def checked_models(models: str) -> PlatformModels:
    """Вариант моделей — `base` или `lite`, иначе отказ."""
    if models not in set(PlatformModels):
        raise SetRefusedError(MODELS.format(models))
    return PlatformModels(models)


async def free_name(session: AsyncSession, name: str) -> None:
    """Имя не занято ни одним набором без учёта регистра — иначе отказ с занятым именем."""
    folded = name.casefold()
    for taken in (await session.scalars(select(CheckSet.name))).all():
        if taken.casefold() == folded:
            raise SetRefusedError(NAME_TAKEN.format(taken))


async def composition(session: AsyncSession, codes: Sequence[str]) -> list[tuple[str, ItemKind]]:
    """Строки состава по коду: вид — по каталогу, проверка — из активной редакции. Нет кодов,
    чужой код, повтор — отказ, все причины — по строке. Нет справочника — `NotLoadedError`."""
    revision = await active_revision(session)
    rows = select(ReferenceCheck.code).where(ReferenceCheck.revision_id == revision.id)
    checks = set((await session.scalars(rows)).all())
    if not codes:
        raise SetRefusedError(NO_CODES)
    strangers = [STRANGER.format(code, revision.number) for code in _unknown(codes, checks)]
    twice = [TWICE.format(code) for code in _repeated(codes)]
    if strangers or twice:
        raise SetRefusedError("\n".join(strangers + twice))
    return [(code, _kind(code)) for code in codes]


async def custom_set(session: AsyncSession, set_id: int) -> CheckSet:
    """Свой набор для записи — из базы, не из карты сессии: нет набора — отказ по id, встроенный —
    отказ."""
    found = await session.get(CheckSet, set_id, populate_existing=True)
    if found is None:
        raise SetRefusedError(NO_SET.format(set_id))
    if found.kind == SetKind.ALL_CHECKS:
        raise SetRefusedError(BUILTIN)
    return found


def _kind(code: str) -> ItemKind:
    if code in METRIC_CODES:
        return ItemKind.METRIC
    if code in ANSWER_CODES:
        return ItemKind.ANSWER
    return ItemKind.CHECK


def _unknown(codes: Sequence[str], checks: set[str]) -> list[str]:
    known = checks | set(METRIC_CODES) | set(ANSWER_CODES)
    return list(dict.fromkeys(code for code in codes if code not in known))


def _repeated(codes: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(code for index, code in enumerate(codes) if code in codes[:index]))


def checked_sign(expected: tuple[int, int]) -> tuple[int, int]:
    """Знак правки — пара двух целых, не булевых и не дробных (как у правки справочника Ч2.1б)."""
    if not isinstance(expected, tuple | list) or len(expected) != 2:
        raise SetRefusedError(NOT_A_SIGN)
    if any(type(part) is not int for part in expected):
        raise SetRefusedError(NOT_A_SIGN)
    return expected[0], expected[1]


class Versions(NamedTuple):
    """Версии набора под замком — из базы: активная, черновик, последняя архивная, старший номер."""

    active: CheckSetVersion | None
    draft: CheckSetVersion | None
    archived: CheckSetVersion | None
    top: int


async def versions_of(session: AsyncSession, set_id: int) -> Versions:
    """Версии набора из базы, не из карты сессии: удержанный объект прячет чужое сохранение."""
    query = select(CheckSetVersion).where(CheckSetVersion.set_id == set_id)
    query = query.execution_options(populate_existing=True).order_by(CheckSetVersion.number)
    found = (await session.scalars(query)).all()
    by_status = {version.status: version for version in found}
    return Versions(
        by_status.get(VersionStatus.ACTIVE),
        by_status.get(VersionStatus.DRAFT),
        by_status.get(VersionStatus.ARCHIVED),
        max((version.number for version in found), default=0),
    )


def signed_draft(draft: CheckSetVersion | None, sign: tuple[int, int]) -> CheckSetVersion:
    """Черновик по знаку: нет черновика, чужой id, другие `saves` — отказ словами."""
    if draft is None:
        raise SetRefusedError(NO_DRAFT)
    if draft.id != sign[0]:
        raise SetRefusedError(OTHER_DRAFT.format(draft.number))
    if draft.saves != sign[1]:
        raise SetRefusedError(CHANGED)
    return draft


async def codes_in(session: AsyncSession, version_id: int) -> set[str]:
    """Коды состава версии множеством."""
    query = select(CheckSetItem.code).where(CheckSetItem.version_id == version_id)
    return set((await session.scalars(query)).all())
