"""Создание аудита на двух соединениях (A351, A364, A366): замок `AUDIT_START` или строку версии
держит соединение теста, ожидание видно в `pg_locks` (`lock_waiters`, `row_waiters`); предел
ожидания в тестах — 1 с подменой `LOCK_WAIT_SECONDS`, боевой `10s` — своим случаем. Где замок
держит соединение теста, оно и есть единственный держатель после вызова."""

# Сверх строк примеров (пробы 4d и 4e шага 0, decisions): строки версии и её набора вторым
# соединением, пока создание держит версию, — последние два теста файла, без номера примера.

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import dbtools
import pytest
from asyncpg.transaction import Transaction
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_audits_create import NOT_ACTIVE, SAME, arrange, attempt, count, created, holders, run
from test_sets_create import ARCHIVE, fetch
from test_sets_models import connect

from ai_geo_audit.audits import create
from ai_geo_audit.storage import build_engine, locks

BUSY = "аудиты сейчас пишет другая запись: ждали 1 с — повторите позже"


@contextlib.asynccontextmanager
async def holding() -> AsyncIterator[None]:
    """Соединение теста держит замок `AUDIT_START` в своей транзакции; на выходе — снимает."""
    conn = await connect()
    try:
        lock = conn.transaction()
        await lock.start()
        await conn.execute("SELECT pg_advisory_xact_lock($1)", locks.AUDIT_START)
        try:
            yield
        finally:
            await lock.rollback()
    finally:
        await conn.close()


@contextlib.asynccontextmanager
async def editing(version_id: int) -> AsyncIterator[Transaction]:
    """Сырое соединение держит незафиксированную правку строки версии: `active` → `archived` с
    `archived_at = now()`; фиксирует или откатывает её тест, закрытие соединения откатывает
    незаконченную."""
    editor = await connect()
    try:
        edit = editor.transaction()
        await edit.start()
        await editor.execute(ARCHIVE, version_id)
        yield edit
    finally:
        await editor.close()


@contextlib.asynccontextmanager
async def paused_at_insert(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncio.Event]:
    """Создание доходит до точки вставки и ждёт выхода из блока: транзакция открыта, замок взят,
    строка версии прочитана `FOR SHARE`."""
    release, reached = asyncio.Event(), asyncio.Event()
    original = create.insert_audit

    async def paused(*args: Any) -> Any:
        reached.set()
        await release.wait()
        return await original(*args)

    with monkeypatch.context() as patch:
        patch.setattr(create, "insert_audit", paused)
        try:
            yield reached
        finally:
            release.set()


async def test_a351_two_creations_at_once_make_one_audit(committed: AsyncEngine) -> None:
    """A351: два `create_audit(П)` на двух соединениях ждут замок `AUDIT_START`, который держит
    соединение теста, — оба видны в `pg_locks`; замок снят — один «создан: № 1, в очереди», второй
    без записи «такой же аудит уже идёт: № 1, в очереди, приклад.example» значением, без
    исключения; строка одна, держателей после — 0."""
    v1 = await arrange(committed)
    async with holding():
        one = asyncio.create_task(run(committed, v1))
        first = await dbtools.lock_waiters(locks.AUDIT_START)
        two = asyncio.create_task(run(committed, v1))
        both = await dbtools.lock_waiters(locks.AUDIT_START, at_least=2)
    done = sorted([(said, open_) for said, open_, _ in await asyncio.gather(one, two)], key=str)
    same = (1, "queued", SAME.format("в очереди"), False)
    assert ((first, both), done) == ((1, 2), sorted([(created(1), False), (same, False)], key=str))
    assert (await count(), await holders()) == (1, 0)


async def test_a351_the_lock_does_not_stay_with_a_pooled_connection(committed: AsyncEngine) -> None:
    """A351: движок с пулом в одно соединение — `create_audit(П)` «создан: № 1, в очереди»;
    соединение вернулось в пул — держателей `AUDIT_START` 0: замок транзакционный."""
    v1 = await arrange(committed)
    pooled = build_engine("test", url=dbtools.own_url(), pool_size=1)
    try:
        said, open_, _ = await run(pooled, v1)
        left = await holders()
    finally:
        await pooled.dispose()
    assert (said, open_, left) == (created(1), False, 0)


async def test_a364_a_started_transaction_is_refused_before_the_lock(
    committed: AsyncEngine,
) -> None:
    """A364: `create_audit(П)` в начатой транзакции, где вызывающий уже вставил свою строку, —
    «создание аудита — с новой транзакции: закройте начатую и повторите» до замка: держателей 0,
    строка вызывающего цела, его транзакция открыта."""
    v1 = await arrange(committed)
    own = "SELECT count(*) FROM check_sets WHERE name = 'Свой набор'"
    async with AsyncSession(committed) as session:
        await session.execute(
            text("INSERT INTO check_sets (name, kind) VALUES ('Свой набор', 'custom')")
        )
        said = await attempt(session, v1)
        state = (session.in_transaction(), await holders(), await session.scalar(text(own)))
        await session.rollback()
    refusal = "создание аудита — с новой транзакции: закройте начатую и повторите"
    assert (said, state, await count()) == (refusal, (True, 0, 1), 0)


async def test_a364_a_held_lock_gives_up_after_the_limit(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A364: замок `AUDIT_START` держит соединение теста дольше предела (в тесте 1 с) — «аудиты
    сейчас пишет другая запись: ждали 1 с — повторите позже» не раньше 1 с и не позже 5 с,
    ожидание видно в `pg_locks`, аудитов 0; держатель — одно соединение теста."""
    monkeypatch.setattr(create, "LOCK_WAIT_SECONDS", 1)
    v1 = await arrange(committed)
    async with holding():
        started = time.monotonic()
        task = asyncio.create_task(run(committed, v1))
        waiting = await dbtools.lock_waiters(locks.AUDIT_START)
        said = await task
        took = time.monotonic() - started
    assert (said, waiting, 1 <= took <= 5, await count()) == ((BUSY, False, 1), 1, True, 0)


async def test_a364_the_limit_is_ten_seconds_on_the_server(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A364: без подмены предела `current_setting('lock_timeout')` внутри транзакции создания (на
    точке вставки) — `10s`."""
    v1 = await arrange(committed)
    seen: list[str] = []
    original = create.insert_audit

    async def spy(session: AsyncSession, *args: Any) -> Any:
        seen.append(await session.scalar(text("SELECT current_setting('lock_timeout')")))
        return await original(session, *args)

    monkeypatch.setattr(create, "insert_audit", spy)
    assert (await run(committed, v1), seen) == ((created(1), False, 0), ["10s"])


async def test_a364_an_edited_version_row_gives_up_after_the_limit(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A364: сырое соединение держит незафиксированную правку строки `v1` дольше предела (в тесте
    1 с) — «аудиты сейчас пишет другая запись: ждали 1 с — повторите позже» не раньше 1 с и не
    позже 5 с, ожидание строки видно в `pg_locks`, аудитов 0, сессия не в транзакции; после отката
    правки `v1` — активна."""
    monkeypatch.setattr(create, "LOCK_WAIT_SECONDS", 1)
    v1 = await arrange(committed)
    async with editing(v1) as edit:
        started = time.monotonic()
        task = asyncio.create_task(run(committed, v1))
        waiting = await dbtools.row_waiters()
        said = await task
        took = time.monotonic() - started
        await edit.rollback()
    status = await fetch("SELECT status FROM check_set_versions WHERE id = $1", v1)
    assert (said, waiting, 1 <= took <= 5) == ((BUSY, False, 0), 1, True)
    assert (await count(), status) == (0, [("active",)])


async def test_a364_input_is_refused_before_the_lock(committed: AsyncEngine) -> None:
    """A364: замок `AUDIT_START` держит соединение теста; `create_audit` с П, где домен пуст, —
    «укажите домен» сразу, отказом Ч3.1а до запроса к базе: ждущих `AUDIT_START` 0, сессия
    соединения не брала (`after_begin` не было)."""
    v1 = await arrange(committed)
    begun: list[object] = []
    async with AsyncSession(committed) as session:
        event.listen(session.sync_session, "after_begin", lambda *args: begun.append(args))
        async with holding():
            said = await attempt(session, v1, domain="")
            waiting = await dbtools.lock_waiters(locks.AUDIT_START, timeout=0)
    assert (said, waiting, begun) == ("укажите домен", 0, [])


@pytest.mark.parametrize("finish", ["commit", "rollback"])
async def test_a366_creation_reads_the_version_after_an_edit_of_its_row(
    committed: AsyncEngine, finish: str
) -> None:
    """A366: сырое соединение держит незафиксированную правку строки `v1` (`active` →
    `archived`); `create_audit(П, set_version_id=v1)` ждёт строку — виден в `pg_locks`. Правка
    фиксируется — «набор «Входящий клиент», версия 1 уже не активна…», аудитов 0; откатывается —
    «создан: № 1, в очереди» с `v1`."""
    v1 = await arrange(committed)
    async with editing(v1) as edit:
        task = asyncio.create_task(run(committed, v1))
        waiting = await dbtools.row_waiters()
        await (edit.commit() if finish == "commit" else edit.rollback())
        said = await task
    rows = await fetch("SELECT check_set_version_id FROM audits")
    expected = {
        "commit": ((NOT_ACTIVE.format(1), False, 0), []),
        "rollback": ((created(1), False, 0), [(v1,)]),
    }
    assert (waiting, (said, rows)) == (1, expected[finish])


async def while_creating(
    committed: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    version_id: int,
    probes: list[tuple[str, int]],
) -> tuple[list[str], object]:
    """Пока создание стоит у точки вставки, второе соединение берёт строки запросами `NOWAIT`,
    каждым в своей транзакции: «прошло» или «55P03»; затем — исход создания (`run`)."""
    found: list[str] = []
    async with paused_at_insert(monkeypatch) as reached:
        creating = asyncio.create_task(run(committed, version_id))
        await asyncio.wait_for(reached.wait(), 5)
        other = await connect()
        try:
            for query, row_id in probes:
                try:
                    async with other.transaction():
                        await other.fetch(query, row_id)
                    found.append("прошло")
                except asyncpg.LockNotAvailableError:
                    found.append("55P03")
        finally:
            await other.close()
    return found, await creating


async def test_readers_of_the_version_row_pass_while_the_creation_holds_it(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Сверх строк примеров (проба 4e шага 0): пока создание стоит у точки вставки, второе
    соединение берёт строку версии `FOR SHARE NOWAIT` — проходит, а `FOR NO KEY UPDATE NOWAIT` —
    55P03: создание держит строку чтением, правку она ждёт. Затем создание — «создан: № 1»."""
    v1 = await arrange(committed)
    query = "SELECT id FROM check_set_versions WHERE id = $1 "
    probes = [(query + "FOR SHARE NOWAIT", v1), (query + "FOR NO KEY UPDATE NOWAIT", v1)]
    found = await while_creating(committed, monkeypatch, v1, probes)
    assert found == (["прошло", "55P03"], (created(1), False, 0))


async def test_the_set_row_stays_free_while_the_creation_holds_its_version(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Сверх строк примеров (проба 4d шага 0): пока создание стоит у точки вставки, второе
    соединение берёт строку набора этой версии `FOR NO KEY UPDATE NOWAIT` — проходит: выборка
    версии с набором запирает только строку версии (`OF check_set_versions`), правка описания
    набора создание не ждёт. Затем создание — «создан: № 1»."""
    v1 = await arrange(committed)
    [(set_id,)] = await fetch("SELECT set_id FROM check_set_versions WHERE id = $1", v1)
    probe = ("SELECT id FROM check_sets WHERE id = $1 FOR NO KEY UPDATE NOWAIT", set_id)
    found = await while_creating(committed, monkeypatch, v1, [probe])
    assert found == (["прошло"], (created(1), False, 0))


LIMIT = "SELECT pg_backend_pid(), current_setting('lock_timeout')"


async def pooled_limit(engine: AsyncEngine) -> tuple[object, ...]:
    """Процесс базы и предел ожидания замков у соединения пула — своей сессией."""
    async with AsyncSession(engine) as session:
        return tuple((await session.execute(text(LIMIT))).one())


async def test_the_lock_limit_does_not_stay_on_a_pooled_connection(committed: AsyncEngine) -> None:
    """Сверх строк примеров (находка второй проверяющей 2026-12-03): движок с пулом в одно
    соединение — после «создан: № 1» предел ожидания замков у соединения пула тот же, что до
    создания, и процесс базы тот же: `10s` создание ставит только своей транзакции, соединение
    уходит в пул с прежним пределом."""
    v1 = await arrange(committed)
    pooled = build_engine("test", url=dbtools.own_url(), pool_size=1)
    try:
        before = await pooled_limit(pooled)
        said = await run(pooled, v1)
        after = await pooled_limit(pooled)
    finally:
        await pooled.dispose()
    assert (said, after) == ((created(1), False, 0), before)
