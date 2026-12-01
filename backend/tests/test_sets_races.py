"""Гонки записи наборов на двух соединениях (A330; A403 — 55P03 на `publish`). Замок `CHECK_SETS`
держит соединение теста, второй вызов пускается, когда первый уже ждёт в `pg_locks`. 55P03: сырое
соединение держит незафиксированную вставку строки черновика — публикация ждёт строку версии."""

# Исходы A330 стоят на очереди advisory-замка по приходу; `40P01` — сбой обёртки
# (`WriteFailedError`), и `gather` уронит тест.

from __future__ import annotations

import asyncio
import time
from typing import Any

import dbtools
import pytest
from reference_sample import insert_all
from sqlalchemy.ext.asyncio import AsyncEngine
from test_sets_builtin import holding
from test_sets_create import DRAFTS, FOUR_ITEMS, OTHER, R1, call, create, fetch, said, snapshot
from test_sets_drafts import ALREADY, CHANGED, PUBLISHED, SAVED, Work, act, arrange, version
from test_sets_models import connect

from ai_geo_audit.sets import service
from ai_geo_audit.storage import locks

BUSY = "наборы сейчас пишет другая запись: ждали 1 с — повторите позже"
#: Исходы словами и версии наборов после гонки (строки `DRAFTS`).
PUB2, SAVE30 = (PUBLISHED.format(2), True), (SAVED.format(3, 0), True)
SAVE22, TAKEN = (SAVED.format(2, 2), True), f"имя занято: {OTHER} — выберите другое имя"
V1, OLD = version(1, 0, "active", "base", "92"), version(1, 0, "archived", "base", "92")
V2, D2 = version(2, 1, "active", "base", "91", "92"), version(2, 1, "draft", "base", "91", "92")
D22, D3 = version(2, 2, "draft", "base", "91", "93"), version(3, 0, "draft", "base", "91", "93")
TWIN = (OTHER, "", 1, 0, "draft", "base", FOUR_ITEMS)


def step(what: str, set_id: int, v2: int) -> Work:
    """`publish` или `save_draft <коды>` со знаком (v2, 1); `create` — «Повторный клиент»."""
    op, *codes = what.split()
    if op == "create":
        return create(name=OTHER)
    return act(op, set_id, (v2, 1), **({"codes": codes} if codes else {}))


async def race(
    engine: AsyncEngine, first: Work, then: Work
) -> tuple[tuple[int, int], list[tuple[object, bool]]]:
    """Замок держит соединение теста; `first` ждёт его в `pg_locks`, затем `then` — тоже; замок
    снят: сколько ждали перед вторым и после него, исходы словами и в транзакции ли сессии."""
    async with holding():
        one = asyncio.create_task(call(engine, first))
        before = await dbtools.lock_waiters(locks.CHECK_SETS)
        two = asyncio.create_task(call(engine, then))
        after = await dbtools.lock_waiters(locks.CHECK_SETS, at_least=2)
    done = [(said(done), in_tx) for done, in_tx, _ in await asyncio.gather(one, two)]
    return (before, after), done


#: Первый и второй вызов, их исходы по порядку, версии после.
RACES: dict[str, tuple[str, str, list[object], list[tuple[Any, ...]]]] = {
    "two-publishes": ("publish", "publish", [PUB2, (ALREADY.format(2), False)], [OLD, V2]),
    "two-saves": ("save_draft 91 93", "save_draft 91 94", [SAVE22, CHANGED], [V1, D22]),
    "save-then-publish": ("save_draft 91 93", "publish", [SAVE22, CHANGED], [V1, D22]),
    # знак (v2, 1) после публикации — знак активной: сохранение заводит черновик 3
    "publish-then-save": ("publish", "save_draft 91 93", [PUB2, SAVE30], [OLD, V2, D3]),
    "two-creates": ("create", "create", [("создан: черновик 1", True), TAKEN], [V1, D2, TWIN]),
}


@pytest.mark.parametrize(("first", "then", "words", "rows"), list(RACES.values()), ids=list(RACES))
async def test_a330_two_writes_at_once_go_by_the_lock(
    committed: AsyncEngine, first: str, then: str, words: list[object], rows: list[Any]
) -> None:
    """A330: активна 1, черновик (2, 1); два вызова разом на двух соединениях — исходы по очереди
    замка, `40P01` нет ни разу; версии наборов после — по строке случая."""
    await insert_all(R1)
    set_id, v = await arrange("draft")
    waiting, done = await race(committed, step(first, set_id, v[2]), step(then, set_id, v[2]))
    found = (waiting, done, await fetch(DRAFTS))
    assert found == ((1, 2), [(said, False) for said in words], rows)


#: Сырая правка строки состава черновика 2 без фиксации: вставка читает версию `NEW`, удаление —
#: `OLD`; оба чтения в функции — под `FOR SHARE` (L223).
RAW_EDITS = {
    "insert": "INSERT INTO check_set_items VALUES ($1, '93', 'check')",
    "delete": "DELETE FROM check_set_items WHERE version_id = $1 AND code = '91'",
}


@pytest.mark.parametrize("statement", list(RAW_EDITS.values()), ids=list(RAW_EDITS))
async def test_a403_publish_gives_up_on_a_raw_edit_of_its_draft(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch, statement: str
) -> None:
    """A403: сырое соединение держит незафиксированную правку строки черновика 2, предел 1 с —
    `publish(expected=(v2, 1))` ждёт строку в `pg_locks`, через 1–5 с — «другая запись…»; строки
    те же (черновик 2 — черновик), сессия не в транзакции, замок снят."""
    monkeypatch.setattr(service, "LOCK_WAIT_SECONDS", 1)
    await insert_all(R1)
    set_id, v = await arrange("draft")
    before, editor = await snapshot(), await connect()
    try:
        await editor.transaction().start()
        await editor.execute(statement, v[2])
        started = time.monotonic()
        task = asyncio.create_task(call(committed, act("publish", set_id, (v[2], 1))))
        waiting = await dbtools.row_waiters()
        refused, took = await task, time.monotonic() - started
    finally:
        await editor.close()
    assert (waiting, refused, await snapshot()) == (1, (BUSY, False, 0), before)
    assert 1 <= took < 5, f"отказ через {took:.1f} с"
