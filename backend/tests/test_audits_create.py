"""Создание аудита (A348–A350, A363, A365, A368, A369; отказы версии и редакции — A349):
`create_audit` в своей сессии на настоящих фиксациях. Справочник, наборы и пары до вызова ставят
сырые вставки и `put_setting` с фиксацией; последовательности редакций и версий сдвинуты — id ≠
номер (L250); счётчик аудитов ставится на 1 — номер аудита есть порядок создания в чистой
таблице, а откатные вставки `refused_by` (A352, A353) счётчик тратят. После каждого вызова — в
транзакции ли сессия и сколько соединений держат `AUDIT_START` (`run`, как `call` Ч2.2б).
Тексты — литералами спеки (L36); домен П — кодами (L128)."""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

import pytest
from reference_sample import SAMPLE, SAMPLE2, insert_all, insert_revision
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_audits_domain import CANON, WORD
from test_sets_builtin import HOLDERS, fetch_one
from test_sets_create import NAME, R1, fetch, ids_of, raw_set
from test_sets_models import connect

from ai_geo_audit.audits import create
from ai_geo_audit.audits.domain import AuditRefusedError
from ai_geo_audit.audits.models import Audit
from ai_geo_audit.sets import publication, service
from ai_geo_audit.sets.models import CheckSetVersion
from ai_geo_audit.settings import values
from ai_geo_audit.storage import locks

SHOWN = f"{WORD}.example"
#: П — годные параметры: домен `приклад.example`, одна страница — его корень.
P: dict[str, Any] = {
    "domain": SHOWN,
    "language": "uk",
    "country": "UA",
    "mode": "economy",
    "priority_pages": [f"https://{SHOWN}/"],
}
PAIRS = [["UA", "uk"], ["UA", "en"], ["PL", "uk"], ["PL", "pl"]]
#: Состав v1 «Входящего»: проверки, метрика и проверка выдачи — `код:вид`, как у `raw_set`.
FOUR = ["91", "92", "visibility_score:metric", "answer_mention:answer"]
#: Редакции и версии — сдвиг (id ≠ номер, L250); счётчик аудитов — с 1: его тратят откаты.
SHIFT = (
    "SELECT setval(pg_get_serial_sequence('reference_revisions', 'id'), 40),"
    " setval(pg_get_serial_sequence('check_set_versions', 'id'), 70),"
    " setval(pg_get_serial_sequence('audits', 'id'), 1, false)"
)
ARCHIVE_REVISION = (
    "UPDATE reference_revisions SET status = 'archived', archived_at = now() WHERE id = $1"
)
AUDITS = (
    "SELECT id, domain, language, country, mode, page_limit, priority_pages, queries, competitors,"
    " check_set_version_id, reference_revision_id, status FROM audits ORDER BY id"
)
REVISIONS = "SELECT id FROM reference_revisions ORDER BY number"
#: Исход значением: номер, статус, слова, записан ли.
Done = tuple[int, str, str, bool]
Said = Done | tuple[str, str] | str

CREATED = "создан: № {}, в очереди"
SAME = "такой же аудит уже идёт: № 1, {}, " + SHOWN
NOT_ACTIVE = (
    "набор «Входящий клиент», версия {} уже не активна — перечитайте наборы и выберите набор снова"
)
OFF_CATALOG = (
    "код метрики или проверки выдачи вне каталога сервиса — опубликуйте версию набора без него"
    " или возьмите встроенный"
)


def created(number: int) -> Done:
    return (number, "queued", CREATED.format(number), True)


async def execute(query: str, *args: object) -> None:
    conn = await connect()
    try:
        await conn.execute(query, *args)
    finally:
        await conn.close()


async def pairs(engine: AsyncEngine, value: object = PAIRS) -> None:
    """Пары настройки «Страны и языки аудита» записью `put_setting` с фиксацией."""
    async with AsyncSession(engine) as session:
        await values.put_setting(session, "audit_locales", value)
        await session.commit()


async def arrange(
    engine: AsyncEngine, revisions: list[dict[str, Any]] = R1, *, locales: bool = True
) -> int:
    """Последовательности (`SHIFT`), редакции `revisions`, пары и «Входящий» с активной v1 из
    FOUR — id v1."""
    await execute(SHIFT)
    await insert_all(revisions)
    if locales:
        await pairs(engine)
    await raw_set(NAME, (1, "active", 0, FOUR))
    return (await ids_of(NAME))[1][0]


async def builtin() -> int:
    """Id версии встроенного набора — его заводит очистка оснастки."""
    return (await ids_of("Все проверки"))[1][0]


async def next_revision(rows: list[dict[str, Any]], number: int) -> int:
    """Активная редакция — в архив, после неё редакция `number` из `rows` — сырыми командами одной
    транзакции; id новой."""
    conn = await connect()
    try:
        before = await conn.fetchval("SELECT id FROM reference_revisions WHERE status = 'active'")
        async with conn.transaction():
            await conn.execute(ARCHIVE_REVISION, before)
            return await insert_revision(conn, rows, number=number, based_on=before)
    finally:
        await conn.close()


async def second(set_id: int, codes: list[str]) -> int:
    """Черновик версии 2 «Входящего» сырой вставкой — id; `код:вид`, как у `raw_set`."""
    conn = await connect()
    try:
        draft = "INSERT INTO check_set_versions (set_id, number, status) VALUES ($1, 2, 'draft')"
        version: int = await conn.fetchval(draft + " RETURNING id", set_id)
        rows = [(version, *f"{code}:check".split(":")[:2]) for code in codes]
        await conn.executemany("INSERT INTO check_set_items VALUES ($1, $2, $3)", rows)
        return version
    finally:
        await conn.close()


async def publish(engine: AsyncEngine, set_id: int, version_id: int) -> None:
    """Черновик `version_id` — в активные публикацией Ч2.2б: прежняя активная — в архив."""
    async with AsyncSession(engine) as session:
        await publication.publish(session, set_id, expected=(version_id, 0))


async def holders() -> int:
    key = locks.AUDIT_START
    return await fetch_one(HOLDERS, key >> 32, key & 0xFFFFFFFF)


async def count() -> int:
    return await fetch_one("SELECT count(*) FROM audits")


async def attempt(session: AsyncSession, version_id: object, **changes: Any) -> Said:
    """`create_audit(П с правками)`: исход — кортежем, отказ — текстом, сбой — классом и текстом."""
    try:
        done = await create.create_audit(session, P | changes, set_version_id=version_id)
    except AuditRefusedError as refused:
        return str(refused)
    except (create.AuditWriteError, create.AuditCommitError) as failed:
        return (type(failed).__name__, str(failed))
    return (done.number, str(done.status), done.words, done.written)


async def run(engine: AsyncEngine, version_id: object, **changes: Any) -> tuple[Said, bool, int]:
    """`attempt` в своей сессии, затем — пока сессия открыта — в транзакции ли она и держатели
    `AUDIT_START`."""
    async with AsyncSession(engine, expire_on_commit=False) as session:
        said = await attempt(session, version_id, **changes)
        return said, session.in_transaction(), await holders()


async def codes_of_audits(engine: AsyncEngine) -> list[tuple[int, int, list[str]]]:
    """Версия, редакция и `codes_of` их пары у каждого аудита по номеру."""
    found = await fetch(
        "SELECT check_set_version_id, reference_revision_id FROM audits ORDER BY id"
    )
    async with AsyncSession(engine) as session:
        return [(v, r, await service.codes_of(session, v, r)) for v, r in found]


async def test_a348_creates_a_queued_audit_with_the_active_revision_and_version(
    committed: AsyncEngine,
) -> None:
    """A348: `create_audit(П, set_version_id=v1)` — «создан: № 1, в очереди»; записаны канон
    домена, `uk`, `UA`, `economy`, лимит 2000, страница `/`, запросы и конкуренты пусты; редакция —
    id редакции 1, версия — `v1` (id ≠ номер); `created_at` с поясом UTC; `codes_of` пары — `91`,
    `92`, `visibility_score`, `answer_mention`."""
    v1 = await arrange(committed)
    said = await run(committed, v1)
    [(r1,)] = await fetch(REVISIONS)
    [(_, _, codes)] = await codes_of_audits(committed)
    async with AsyncSession(committed) as session:
        audit = await session.get(Audit, 1)
        offset = audit.created_at.utcoffset() if audit else None
    assert (said, v1 != 1, r1 != 1, offset) == ((created(1), False, 0), True, True, timedelta(0))
    assert await fetch(AUDITS) == [
        (1, CANON, "uk", "UA", "economy", 2000, ["/"], [], [], v1, r1, "queued")
    ]
    assert codes == ["91", "92", "visibility_score", "answer_mention"]


async def test_a348_audits_keep_the_revision_and_version_they_were_created_with(
    committed: AsyncEngine,
) -> None:
    """A348: № 1 по П с `v1` и № 2 со страной `PL` и встроенным при редакции 1; затем редакция 2
    из Ф2 и версия 2 «Входящего» с `91`, `92`, `93`; затем № 3 с языком `en` и встроенным, № 4 со
    страной `PL`, языком `pl` и `v2`. У № 1 и № 2 — прежние редакция и версия, `codes_of` их пар —
    те же списки (у № 2 нет `95`), `v1` — `archived`; № 3 — редакция 2, у встроенного `95` есть;
    № 4 — редакция 2 и `v2`."""
    v1 = await arrange(committed)
    set_id, own = (await ids_of(NAME))[0], await builtin()
    made = [await run(committed, v1), await run(committed, own, country="PL")]
    kept = await codes_of_audits(committed)
    await next_revision(SAMPLE2, 2)
    v2 = await second(set_id, ["91", "92", "93"])
    await publish(committed, set_id, v2)
    made += [
        await run(committed, own, language="en"),
        await run(committed, v2, country="PL", language="pl"),
    ]
    found = await codes_of_audits(committed)
    r1, r2 = [revision for (revision,) in await fetch(REVISIONS)]
    versions = await fetch("SELECT id, status FROM check_set_versions WHERE set_id = $1", set_id)
    assert made == [(created(n), False, 0) for n in (1, 2, 3, 4)]
    assert (found[:2], sorted(versions)) == (kept, [(v1, "archived"), (v2, "active")])
    assert [pair[:2] for pair in found] == [(v1, r1), (own, r1), (own, r2), (v2, r2)]
    assert ("95" in found[1][2], "95" in found[2][2]) == (False, True)


async def test_a348_every_column_is_written_as_given(committed: AsyncEngine) -> None:
    """A348: у каждой колонки не умолчание и своё значение — домен `example.org`, `pl`, `PL`,
    `urgent`, лимит 10 000, две страницы, два запроса и два конкурента не по алфавиту, встроенный
    набор — «создан: № 1, в очереди»; строка `audits` сырым запросом — каждая колонка своим
    значением, как дано, статус `queued`."""
    await arrange(committed)
    own = await builtin()
    given = {
        "domain": "example.org",
        "language": "pl",
        "country": "PL",
        "mode": "urgent",
        "page_limit": 10000,
        "priority_pages": ["https://example.org/b", "https://example.org/a"],
        "queries": ["запрос 2", "запрос 1"],
        "competitors": ["Бренд Б", "Бренд А"],
    }
    said = await run(committed, own, **given)
    [(r1,)] = await fetch(REVISIONS)
    assert said == (created(1), False, 0)
    assert await fetch(AUDITS) == [
        (
            1,
            "example.org",
            "pl",
            "PL",
            "urgent",
            10000,
            ["/b", "/a"],
            ["запрос 2", "запрос 1"],
            ["Бренд Б", "Бренд А"],
            own,
            r1,
            "queued",
        )
    ]


A349 = {
    "not-loaded": "справочник не загружен — загрузка: python -m ai_geo_audit.reference",
    "draft": (
        "набор «Входящий клиент», версия 2 — черновик, аудиту не годится: опубликуйте его или"
        " возьмите активную версию"
    ),
    "stale-object": NOT_ACTIVE.format(1),
    "archived-set": NOT_ACTIVE.format(1),
    "no-version": "версии набора с id 999 нет — перечитайте наборы",
    "id-true": "версия набора не выбрана — выберите набор",
    "id-text": "версия набора не выбрана — выберите набор",
}


@pytest.mark.parametrize("case", list(A349))
async def test_a349_refusals_of_the_revision_and_the_version(
    committed: AsyncEngine, case: str
) -> None:
    """A349, каждый отдельно: справочник не загружен; `v2` — черновик; `v1` после публикации `v2`,
    когда объект `v1` с прежним статусом держит сессия создателя; «Входящий» в архиве
    (`archive_set`) — его последняя версия; версия 999; `set_version_id` — `True` и `"5"`. Отказ
    текстом спеки, аудитов 0, сессия не в транзакции, держателей 0."""
    v1 = await arrange(committed, [] if case == "not-loaded" else R1)
    set_id = (await ids_of(NAME))[0]
    version: object = {"no-version": 999, "id-true": True, "id-text": "5"}.get(case, v1)
    async with AsyncSession(committed, expire_on_commit=False) as session:
        held = await session.get(CheckSetVersion, v1)
        await session.commit()
        if case == "draft":
            version = await second(set_id, ["91"])
        if case == "stale-object":
            await publish(committed, set_id, await second(set_id, ["91"]))
        if case == "archived-set":
            async with AsyncSession(committed) as other:
                await publication.archive_set(other, set_id, expected_active=1)
        said = await attempt(session, version)
        outcome = (said, session.in_transaction(), await holders())
    assert (held is not None, outcome, await count()) == (True, (A349[case], False, 0), 0)


@pytest.mark.parametrize("status", ["queued", "running", "paused"])
async def test_a350_the_same_unfinished_audit_is_found_without_a_write(
    committed: AsyncEngine, status: str
) -> None:
    """A350: № 1 по П, затем сырой командой — «в работе» или «на паузе» (каждый отдельно, с чистой
    таблицы). П снова и П с режимом `urgent`, другой страницей и встроенным — без записи: «такой же
    аудит уже идёт: № 1, <статус>, приклад.example», номер 1 и статус найденного; П с языком `en`,
    со страной `PL`, с доменом `example.org` — «создан: № 2», «№ 3», «№ 4»."""
    v1 = await arrange(committed)
    first = await run(committed, v1)
    await execute("UPDATE audits SET status = $1 WHERE id = 1", status)
    other = {"mode": "urgent", "priority_pages": [f"https://{SHOWN}/b"]}
    found = [
        await run(committed, v1),
        await run(committed, await builtin(), **other),
        await run(committed, v1, language="en"),
        await run(committed, v1, country="PL"),
        await run(committed, v1, domain="example.org", priority_pages=["https://example.org/"]),
    ]
    words = {"queued": "в очереди", "running": "в работе", "paused": "на паузе"}[status]
    same = ((1, status, SAME.format(words), False), False, 0)
    assert first == (created(1), False, 0)
    assert found == [same, same, *((created(n), False, 0) for n in (2, 3, 4))]
    assert await count() == 4


@pytest.mark.parametrize("status", ["review", "done", "cancelled", "failed"])
async def test_a350_waiting_and_finished_audits_do_not_hold_the_same(
    committed: AsyncEngine, status: str
) -> None:
    """A350, каждый отдельно: № 1 «ждёт подтверждения», «готов», «отменён», «остановлен сбоем»
    (сырой командой); П снова — «создан: № 2, в очереди»."""
    v1 = await arrange(committed)
    await run(committed, v1)
    await execute("UPDATE audits SET status = $1 WHERE id = 1", status)
    assert await run(committed, v1) == (created(2), False, 0)


async def test_a350_the_found_status_comes_from_the_base(committed: AsyncEngine) -> None:
    """A350: № 1 «в очереди» прочитан сессией создателя (`session.get`, объект — в переменной
    теста) и фиксацией закрыт; сырой командой № 1 — «на паузе»; в той же сессии П снова — без
    записи «такой же аудит уже идёт: № 1, на паузе, приклад.example»: статус из базы."""
    v1 = await arrange(committed)
    async with AsyncSession(committed, expire_on_commit=False) as session:
        first = await attempt(session, v1)
        held = await session.get(Audit, 1)
        await session.commit()
        await execute("UPDATE audits SET status = 'paused' WHERE id = 1")
        again = await attempt(session, v1)
    assert (first, held is not None) == (created(1), True)
    assert again == (1, "paused", SAME.format("на паузе"), False)


async def test_a350_the_version_is_read_before_the_same_audit(committed: AsyncEngine) -> None:
    """A350: № 1 по П с `v1`; опубликована версия 2 «Входящего»; П с `v1` снова — «набор «Входящий
    клиент», версия 1 уже не активна…», а не «такой же»: версия читается раньше поиска; аудит
    один."""
    v1 = await arrange(committed)
    first = await run(committed, v1)
    set_id = (await ids_of(NAME))[0]
    await publish(committed, set_id, await second(set_id, ["91"]))
    again = await run(committed, v1)
    assert (first, again, await count()) == (
        (created(1), False, 0),
        (NOT_ACTIVE.format(1), False, 0),
        1,
    )


async def test_a363_a_failure_before_the_commit_creates_nothing(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A363: вставка прошла, затем бросок до фиксации (подмена) — «сбой записи: RuntimeError —
    аудит не создан, повторите», аудитов 0; следующий `create_audit(П)` — «создан: № 2, в
    очереди»: тройка свободна, счётчик откат не возвращает."""
    v1 = await arrange(committed)
    original = create.insert_audit

    async def inserted_then_failed(*args: Any) -> Any:
        await original(*args)
        raise RuntimeError("подмена: сбой после вставки")

    with monkeypatch.context() as patch:
        patch.setattr(create, "insert_audit", inserted_then_failed)
        failed = await run(committed, v1)
    left = await count()
    again = await run(committed, v1)
    written = ("AuditWriteError", "сбой записи: RuntimeError — аудит не создан, повторите")
    assert (failed, left, again) == ((written, False, 0), 0, (created(2), False, 0))


async def test_a363_a_failure_inside_the_commit_says_the_audit_may_exist(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A363: фиксация на сервере прошла, затем бросок внутри фиксации сессии — подмена `do_commit`
    диалекта: сессия остаётся в транзакции, её закрывает `rollback()` создания. «Сбой на фиксации:
    RuntimeError — аудит мог быть создан; перечитайте аудиты перед повтором», № 1 есть, сессия не
    в транзакции; повтор — без записи «такой же аудит уже идёт: № 1, в очереди, приклад.example»."""
    v1 = await arrange(committed)
    dialect = committed.sync_engine.dialect
    real = dialect.do_commit

    def committed_then_failed(dbapi_connection: Any) -> None:
        real(dbapi_connection)
        raise RuntimeError("подмена: сбой после фиксации")

    with monkeypatch.context() as patch:
        patch.setattr(dialect, "do_commit", committed_then_failed)
        failed = await run(committed, v1)
    left = await count()
    again = await run(committed, v1)
    at_commit = (
        "AuditCommitError",
        "сбой на фиксации: RuntimeError — аудит мог быть создан; перечитайте аудиты перед повтором",
    )
    assert (failed, left) == ((at_commit, False, 0), 1)
    assert again == ((1, "queued", SAME.format("в очереди"), False), False, 0)


async def test_a365_an_unfit_locales_setting_is_refused_in_words(
    committed: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    """A365: в настройке «Страны и языки аудита» значение `"x"` сырой вставкой — «список стран и
    языков в настройках не годится — его поправит Админ в настройках»; запись ERROR
    `setting-invalid` от `current`; аудитов 0."""
    v1 = await arrange(committed, locales=False)
    raw = "INSERT INTO setting_versions (name, version, value) VALUES ($1, 1, $2::jsonb)"
    await execute(raw, "audit_locales", json.dumps("x"))
    caplog.set_level(logging.ERROR, logger="ai_geo_audit.settings")
    said = await run(committed, v1)
    records = [r for r in caplog.records if r.name == "ai_geo_audit.settings"]
    events = [(r.levelname, getattr(r, "event", None)) for r in records]
    refusal = "список стран и языков в настройках не годится — его поправит Админ в настройках"
    assert (said, events, await count()) == (
        (refusal, False, 0),
        [("ERROR", "setting-invalid")],
        0,
    )


L95 = "кода 95 нет в редакции 3 — возьмите редакцию, где он есть"
NO_METRIC = "метрики visibility_score нет в каталоге — уберите её из набора черновиком"
NO_ANSWER = "проверки выдачи answer_mention нет в каталоге — уберите её из набора черновиком"
OTHER_REVISION = "опубликуйте версию набора под редакцию 3 или возьмите встроенный"


async def test_a368_a_version_off_the_active_revision_is_refused_with_its_codes(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A368: редакция 1 из Ф; редакция 2 из Ф2; опубликована версия 2 «Входящего» с `91`, `95` и
    `visibility_score`; затем редакция 2 — в архив сырой командой, после неё редакция 3 из Ф без
    `95` — сырой вставкой. `create_audit(П, v2)` — отказ двумя строками: строка `codes_of` как есть
    и «опубликуйте версию набора под редакцию 3…»; при каталоге метрик без `visibility_score` —
    четыре строки в порядке строк `codes_of`; аудитов 0; со встроенным — «создан: № 1» на
    редакции 3."""
    await arrange(committed)
    set_id = (await ids_of(NAME))[0]
    await next_revision(SAMPLE2, 2)
    v2 = await second(set_id, ["91", "95", "visibility_score:metric"])
    await publish(committed, set_id, v2)
    r3 = await next_revision(SAMPLE, 3)
    off_revision = await run(committed, v2)
    trimmed = tuple(code for code in service.METRIC_CODES if code != "visibility_score")
    monkeypatch.setattr(service, "METRIC_CODES", trimmed)
    both = await run(committed, v2)
    left = await count()
    own = await run(committed, await builtin())
    revisions = await fetch("SELECT reference_revision_id FROM audits")
    assert off_revision == ("\n".join([L95, OTHER_REVISION]), False, 0)
    assert both == ("\n".join([L95, NO_METRIC, OTHER_REVISION, OFF_CATALOG]), False, 0)
    assert (left, own, revisions) == (0, (created(1), False, 0), [(r3,)])


@pytest.mark.parametrize(
    ("catalog", "code", "line"),
    [
        ("METRIC_CODES", "visibility_score", NO_METRIC),
        ("ANSWER_CODES", "answer_mention", NO_ANSWER),
    ],
    ids=["metric", "answer"],
)
async def test_a368_a_version_off_the_catalogs_is_refused_with_its_codes(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch, catalog: str, code: str, line: str
) -> None:
    """A368, каждый отдельно: каталог метрик без `visibility_score` или проверок выдачи без
    `answer_mention` — подмена каталога `service`; `create_audit(П)` с `v1` — отказ двумя
    строками: строка `codes_of` и «код метрики или проверки выдачи вне каталога сервиса…»; аудитов
    0; со встроенным — «создан: № 1, в очереди»."""
    v1 = await arrange(committed)
    kept = tuple(found for found in getattr(service, catalog) if found != code)
    monkeypatch.setattr(service, catalog, kept)
    refused = await run(committed, v1)
    left = await count()
    own = await run(committed, await builtin())
    assert (refused, left, own) == (
        ("\n".join([line, OFF_CATALOG]), False, 0),
        0,
        (created(1), False, 0),
    )


async def test_a369_locales_come_from_the_setting(committed: AsyncEngine) -> None:
    """A369: настройка «Страны и языки аудита» без записей — `current` отдаёт пустой список: «список
    стран и языков пуст — его задаёт Админ в настройках»; затем записаны пары, П со страной `DE` —
    «страна не из списка настроек — выберите страну из списка»; аудитов 0."""
    v1 = await arrange(committed, locales=False)
    empty = await run(committed, v1)
    await pairs(committed)
    other = await run(committed, v1, country="DE")
    assert (empty, other, await count()) == (
        ("список стран и языков пуст — его задаёт Админ в настройках", False, 0),
        ("страна не из списка настроек — выберите страну из списка", False, 0),
        0,
    )
