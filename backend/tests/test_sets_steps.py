"""Переходы версий набора в базе (A402): ревизия `0005` заменяет функцию `check_set_frozen()` —
версия идёт только вперёд: черновик → активна → в архиве, архивная — конечная; активная версия
встроенного набора в архив не уходит. Сырые команды — своим соединением, каждая отдельно: набор
«Входящий клиент» и его версии ставят сырые вставки в транзакции с откатом. Откат на `0004` —
подпроцессом `alembic`: тело функции снова `0004`; голова цепочки возвращается в `finally`."""

# Голова после подъёма — `dbtools.HEAD`; что это `0005`, держит текст «только вперёд» в теле
# функции. Сосед «своя активная → в архив» и сверка событий триггеров — сверх строки A402
# (L53; «события триггеров те же» спеки).

from __future__ import annotations

import importlib.util

import asyncpg
import dbtools
import pytest
from dbtools import version
from test_sets_models import FROZEN, connect, fetch, frozen, rows_of

#: Отказ триггера: код `restrict_violation`, ограничение, текст.
STEPS = (
    "23001",
    "check_set_frozen",
    "версия набора идёт только вперёд: черновик → активна → в архиве — правка идёт новым"
    " черновиком",
)
BUILTIN = (
    "23001",
    "check_set_frozen",
    "встроенный набор не правится и не уходит в архив — сделайте копию",
)
#: «Входящий клиент» в архиве: версия 1 (id 10, `91`) опубликована и ушла в архив — теми
#: командами, что пропускает триггер.
IN_ARCHIVE = (
    "INSERT INTO check_sets (id, name, kind) VALUES (10, 'Входящий клиент', 'custom')",
    "INSERT INTO check_set_versions (id, set_id, number, status) VALUES (10, 10, 1, 'draft')",
    "INSERT INTO check_set_items VALUES (10, '91', 'check')",
    "UPDATE check_set_versions SET status = 'active', published_at = now() WHERE id = 10",
    "UPDATE check_set_versions SET status = 'archived', archived_at = now() WHERE id = 10",
)
#: Версия 1 в архиве, черновик 2 (id 11, `92`), активной нет.
WITH_DRAFT = (
    *IN_ARCHIVE,
    "INSERT INTO check_set_versions (id, set_id, number, status) VALUES (11, 10, 2, 'draft')",
    "INSERT INTO check_set_items VALUES (11, '92', 'check')",
)
#: Версия 1 в архиве, 2 активна, черновика нет: без `0005` возврат активной в черновик назвала бы
#: только проверка дат, а не ещё и индекс одного черновика (L182).
ACTIVE = (
    *WITH_DRAFT,
    "UPDATE check_set_versions SET status = 'active', published_at = now() WHERE id = 11",
)
BACK = "UPDATE check_set_versions SET status = 'active', archived_at = NULL WHERE id = 10"
#: Сырая команда и её итог — строка статуса или (ограничение, текст) отказа; в комментарии — что
#: сказала бы база без `0005`: отказ функции идёт раньше индекса и проверки дат.
CASES: dict[str, tuple[tuple[str, ...], str, object]] = {
    # без `0005` проходит: активной нет (проба второй проверяющей на Ч2.2)
    "archived-to-active-without-active": (IN_ARCHIVE, BACK, STEPS),
    # без `0005` — `uq_check_set_versions_active`
    "archived-to-active-beside-active": (ACTIVE, BACK, STEPS),
    # без `0005` — `ck_check_set_versions_dates`: у черновика осталась `published_at`
    "active-to-draft-by-status": (
        ACTIVE,
        "UPDATE check_set_versions SET status = 'draft' WHERE id = 11",
        STEPS,
    ),
    # без `0005` проходит
    "archive-date-of-archived": (
        ACTIVE,
        "UPDATE check_set_versions SET archived_at = archived_at - interval '1 day' WHERE id = 10",
        STEPS,
    ),
    # без `0005` проходит: обе даты есть
    "draft-to-archived": (
        WITH_DRAFT,
        "UPDATE check_set_versions SET status = 'archived', published_at = now(),"
        " archived_at = now() WHERE id = 11",
        STEPS,
    ),
    # без `0005` проходит
    "builtin-active-to-archived": (
        ACTIVE,
        "UPDATE check_set_versions SET status = 'archived', archived_at = now()"
        " WHERE set_id = (SELECT id FROM check_sets WHERE kind = 'all_checks')",
        BUILTIN,
    ),
    "draft-to-active": (
        WITH_DRAFT,
        "UPDATE check_set_versions SET status = 'active', published_at = now() WHERE id = 11",
        "UPDATE 1",
    ),
    # черновик удаляется: строки, затем версия (порчи S3, S4 — удаление не судил ни один случай)
    "draft-deleted": (
        WITH_DRAFT,
        "DELETE FROM check_set_items WHERE version_id = 11;"
        " DELETE FROM check_set_versions WHERE id = 11",
        "DELETE 1",
    ),
    # годный сосед встроенного (L53): своя активная в архив уходит
    "active-to-archived": (
        ACTIVE,
        "UPDATE check_set_versions SET status = 'archived', archived_at = now() WHERE id = 11",
        "UPDATE 1",
    ),
}


async def attempt(setup: tuple[str, ...], statement: str) -> tuple[object, bool]:
    """`setup` в транзакции с откатом, затем `statement` в точке сохранения: итог — строка статуса
    или (код, ограничение, текст) отказа любого ограничения базы, а не только триггера, — и те же ли
    после него строки наборов, версий и состава."""
    conn = await connect()
    outer = conn.transaction()
    await outer.start()
    try:
        for step in setup:
            await conn.execute(step)
        before = await rows_of(conn)
        try:
            async with conn.transaction():
                done: object = await conn.execute(statement)
        except asyncpg.IntegrityConstraintViolationError as refused:
            done = (refused.sqlstate, refused.constraint_name, str(refused))
        return done, await rows_of(conn) == before
    finally:
        await outer.rollback()
        await conn.close()


@pytest.mark.parametrize(("setup", "statement", "expected"), list(CASES.values()), ids=list(CASES))
async def test_a402_a_version_goes_only_forward_by_raw_commands(
    setup: tuple[str, ...], statement: str, expected: object
) -> None:
    """A402: сырыми командами, каждая отдельно — переходы назад и вбок: отказ `check_set_frozen`
    «только вперёд» раньше индекса и проверки дат; встроенный в архив — свой отказ; данные
    прежние. Публикация черновика и архив своей активной — проходят."""
    assert await attempt(setup, statement) == (expected, isinstance(expected, tuple))


BODY = "SELECT pg_get_functiondef('check_set_frozen'::regproc)"
#: Отказ `0004` опубликованной версии: в `0005` он остаётся у строк состава.
FROZEN_0004 = "опубликованная версия набора не меняется — правка идёт черновиком"
#: Куски отказов `0005`, а не отказы целиком: текст в теле функции может быть склеен из литералов.
FORWARD = "только вперёд"
NOT_ARCHIVED = "не уходит в архив"
#: События триггеров наборов: `0005` меняет только функцию.
EVENTS = (
    "SELECT tgname, tgtype, tgfoid::regproc::text FROM pg_trigger WHERE NOT tgisinternal"
    " AND tgname LIKE 'check_set%' ORDER BY tgname"
)


def source_0004() -> str:
    """Тело функции ревизии `0004` между `$$` — им же должен стать откат `0005` (L175)."""
    path = dbtools.BACKEND / "migrations" / "versions" / "0004_check_sets.py"
    spec = importlib.util.spec_from_file_location("revision_0004", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.FROZEN).split("$$")[1]


async def body() -> str:
    conn = await connect()
    try:
        found: str = await conn.fetchval(BODY)
        return found
    finally:
        await conn.close()


async def test_a402_downgrade_to_0004_brings_back_its_function() -> None:
    """A402: откат на `0004` — тело функции снова `0004` целиком, функция и три триггера на месте;
    снова `upgrade head` — снова `0005`, события триггеров те же; голова — в `finally`."""
    try:
        down = dbtools.alembic("downgrade", "0004")
        old_head, old_body, old_objects = await version(), await body(), await frozen()
        old_events = await fetch(EVENTS)
        up = dbtools.alembic("upgrade", "head")
        new_head, new_body, new_objects = await version(), await body(), await frozen()
        new_events = await fetch(EVENTS)
    finally:
        await dbtools.prepare()
    runs = {"вниз": down, "снова вверх": up}
    assert {what: run.returncode for what, run in runs.items() if run.returncode} == {}
    pieces = (FROZEN_0004, FORWARD, NOT_ARCHIVED)
    old = (
        old_head,
        [piece in old_body for piece in pieces],
        old_objects,
        source_0004() in old_body,
    )
    assert old == ("0004", [True, False, False], FROZEN, True)
    new = (new_head, [piece in new_body for piece in pieces[1:]], new_objects, new_events)
    assert new == (dbtools.HEAD, [True, True], FROZEN, old_events)
