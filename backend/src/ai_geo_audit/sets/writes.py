"""Запись наборов (Ч2.2б): одна обёртка для всех функций записи и исход записи значением.

Транзакция — своя, в сессии вызывающего (в начатой — отказ до замка); первыми запросами —
предел ожидания и замок `CHECK_SETS`
(`_lock` Ч2.2 приватным импортом: `sets/service.py` вне диффа по Р1, решение ведущей 2026-11-30).
Исход без записи и отказ — откат: сессия не в транзакции, замок снят. Код 55P03 на любом запросе
работы — тот же отказ, что у замка (проба 1 шага 0, decisions); справочник не загружен — отказ
`NOT_LOADED` Ч2.1б; иной сбой до фиксации — «наборы не тронуты»; сбой на фиксации — «запись могла
пройти». Тексты исключений базы и драйвера в отказы не идут (L57).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Final, NamedTuple

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.reference.store import NOT_LOADED, NotLoadedError
from ai_geo_audit.sets import service
from ai_geo_audit.sets.service import (
    BUSY,
    CommitFailedError,
    SetRefusedError,
    WriteFailedError,
    _lock,
)

_LOCK_NOT_AVAILABLE: Final = "55P03"
NOT_FRESH: Final = "запись набора — с новой транзакции: закройте начатую и повторите"


class Outcome(NamedTuple):
    """Исход записи: набор и версия, слова исхода, записано ли. `set_id` пуст — набор удалён."""

    set_id: int | None
    version_id: int | None
    number: int | None
    saves: int | None
    words: str
    written: bool


Work = Callable[[AsyncSession], Awaitable[Outcome]]


async def write(session: AsyncSession, work: Work) -> Outcome:
    """`work` — в одной транзакции под замком `CHECK_SETS`: записано — фиксация; без записи и
    отказ — откат; сбой — откат и отказ словами. В начатой транзакции — отказ: её не трогаем."""
    if session.in_transaction():
        raise SetRefusedError(NOT_FRESH)
    try:
        await _lock(session)
        outcome = await work(session)
    except SetRefusedError:
        await session.rollback()
        raise
    except NotLoadedError:
        await session.rollback()
        raise SetRefusedError(NOT_LOADED) from None
    except Exception as failure:
        await session.rollback()
        raise _refusal(failure) from failure
    if not outcome.written:
        await session.rollback()
        return outcome
    try:
        await session.commit()
    except Exception as failure:
        kind = type(failure).__name__
        message = (
            f"сбой на фиксации: {kind} — запись могла пройти; перечитайте набор перед повтором"
        )
        raise CommitFailedError(message) from failure
    return outcome


def _refusal(failure: Exception) -> SetRefusedError | WriteFailedError:
    """55P03 работы — отказ «другая запись» с пределом замка; иное — «наборы не тронуты»."""
    sqlstate = getattr(failure.orig, "sqlstate", None) if isinstance(failure, DBAPIError) else None
    if sqlstate == _LOCK_NOT_AVAILABLE:
        return SetRefusedError(BUSY.format(service.LOCK_WAIT_SECONDS))
    kind = type(failure).__name__
    return WriteFailedError(f"сбой записи: {kind} — наборы не тронуты, повторите")
