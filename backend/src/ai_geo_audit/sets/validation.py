"""Проверки записи наборов (Ч2.2б, A324, A331, A339): имя, описание, модели, состав, свой набор.

Отказы — словами с подсказкой «что делать» (L36), несколько причин состава — по строке на каждую.
Код проверки — из активной редакции справочника, коды метрик и проверок выдачи — из каталогов
Ч2.2; вид строки — по каталогу, остальное — проверка. Имя — без пробелов по краям, длина — до
свёртки регистра; занятое сверяется `casefold` (проба 5 шага 0, L132). Описание — как есть.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.reference.models import ReferenceCheck
from ai_geo_audit.reference.store import active_revision
from ai_geo_audit.sets.models import CheckSet, ItemKind, PlatformModels, SetKind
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
    seen: set[str] = set()
    repeated: dict[str, None] = {}
    for code in codes:
        if code in seen:
            repeated[code] = None
        seen.add(code)
    return list(repeated)
