"""Создание набора, описание и чтение словами (A323, A324, A335, A339; A403 — замок и сбой на
фиксации у `create_set`): `create_set`, `set_description` и `describe` — каждый в своей сессии на
настоящих фиксациях. Редакции справочника и наборы до вызова ставят сырые вставки с фиксацией;
после теста оснастка возвращает базу после ревизии. Замок `CHECK_SETS` держит соединение теста,
ожидание видно в `pg_locks`. Тексты — литералами спеки (L36), не константами кода."""

# Сверх строк примеров (L53, проба 5, L176): соседи A324, «STRASSE», CRLF, id 999, повтор после
# замка, прямые тесты обёртки `writes.write`.

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import dbtools
import pytest
from reference_sample import SAMPLE, SAMPLE2, insert_all
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_sets_builtin import HOLDERS, fetch_one, holding
from test_sets_models import connect

from ai_geo_audit.reference import store
from ai_geo_audit.sets import describe, drafts, publication, service, writes
from ai_geo_audit.sets.models import CheckSet, CheckSetVersion
from ai_geo_audit.storage import locks

MP = pytest.MonkeyPatch
NAME = "Входящий клиент"
ALL_CHECKS = "Все проверки"
FOUR = ["91", "92", "visibility_score", "answer_mention"]
THREE = ["91", "92", "93"]
#: Справочник: редакция 1 из Ф активна; редакция 2 из Ф2 активна на архивной 1.
R1 = [{"rows": SAMPLE, "number": 1}]
R2 = [{"rows": SAMPLE, "number": 1, "status": "archived"}, {"rows": SAMPLE2, "number": 2}]
PUBLISH = "UPDATE check_set_versions SET status = 'active', published_at = now() WHERE id = $1"
ARCHIVE = "UPDATE check_set_versions SET status = 'archived', archived_at = now() WHERE id = $1"
#: Строки наборов, версий и состава с `xmin`: его меняет любая запись строки — «без записи» видно и
#: при тех же значениях.
ROWS = [
    f"SELECT *, xmin::text FROM {table} ORDER BY 1, 2"
    for table in ("check_sets", "check_set_versions", "check_set_items")
]
IDS = (
    "SELECT s.id, v.id FROM check_sets s JOIN check_set_versions v ON v.set_id = s.id"
    " WHERE s.name = $1 ORDER BY v.id"
)
NAMES = "SELECT name FROM check_sets WHERE kind = 'custom' ORDER BY id"
#: Версия сырой вставкой: номер, статус, сохранений, коды проверок.
Version = tuple[int, str, int, list[str]]

CREATED = "создан: черновик 1"
TAKEN = "имя занято: {} — выберите другое имя"
LONG = "описание — до 1000 знаков — сократите описание"
NOT_LOADED = "справочник не загружен — загрузка: python -m ai_geo_audit.reference"
NO_SET = "набора с id 999 нет — перечитайте наборы"


async def fetch(query: str, *args: object) -> list[tuple[Any, ...]]:
    conn = await connect()
    try:
        return [tuple(row) for row in await conn.fetch(query, *args)]
    finally:
        await conn.close()


async def snapshot() -> list[list[tuple[Any, ...]]]:
    conn = await connect()
    try:
        return [[tuple(row) for row in await conn.fetch(query)] for query in ROWS]
    finally:
        await conn.close()


async def raw_set(name: str, *versions: Version, description: str = "") -> int:
    """Свой набор `name` и его версии сырыми вставками с фиксацией: черновик, затем, если нужно,
    публикация и архив — теми командами, что пропускает триггер; id набора."""
    conn = await connect()
    try:
        new = "INSERT INTO check_sets (name, kind, description) VALUES ($1, 'custom', $2)"
        set_id: int = await conn.fetchval(new + " RETURNING id", name, description)
        draft = (
            "INSERT INTO check_set_versions (set_id, number, status, saves)"
            " VALUES ($1, $2, 'draft', $3) RETURNING id"
        )
        for number, status, saves, codes in versions:
            version = await conn.fetchval(draft, set_id, number, saves)
            # «код:вид» — строка вида не по каталогу; без вида — проверка
            rows = [(version, *f"{code}:check".split(":")[:2]) for code in codes]
            await conn.executemany("INSERT INTO check_set_items VALUES ($1, $2, $3)", rows)
            if status != "draft":
                await conn.execute(PUBLISH, version)
            if status == "archived":
                await conn.execute(ARCHIVE, version)
        return set_id
    finally:
        await conn.close()


async def ids_of(name: str) -> tuple[int, list[int]]:
    """Id набора по имени и id его версий по порядку."""
    found = await fetch(IDS, name)
    return found[0][0], [version for _, version in found]


async def call[T](
    engine: AsyncEngine, work: Callable[[AsyncSession], Awaitable[T]]
) -> tuple[T | str, bool, int]:
    """`work` в своей сессии: исход или текст отказа наборов, затем — пока сессия открыта — в
    транзакции ли она и сколько соединений держат замок `CHECK_SETS`."""
    async with AsyncSession(engine, expire_on_commit=False) as session:
        try:
            done: T | str = await work(session)
        except service.SetRefusedError as refused:
            done = str(refused)
        key = locks.CHECK_SETS
        holders = await fetch_one(HOLDERS, key >> 32, key & 0xFFFFFFFF)
        return done, session.in_transaction(), holders


def create(**changes: Any) -> Callable[[AsyncSession], Awaitable[writes.Outcome]]:
    """`create_set` годного набора «Входящий клиент» с правками `changes`."""
    kw: dict[str, Any] = {"name": NAME, "codes": FOUR} | changes
    return lambda session: drafts.create_set(session, **kw)


def read(set_id: int) -> Callable[[AsyncSession], Awaitable[describe.Description]]:
    return lambda session: describe.describe(session, set_id)


def change(set_id: int, description: str) -> Callable[[AsyncSession], Awaitable[writes.Outcome]]:
    return lambda session: publication.set_description(session, set_id, description=description)


def view(version_id: int, status: str, words: str) -> describe.VersionView:
    """Версия 1 с `saves` 0 словами: `words` — пять фраз через «; » в порядке полей."""
    return describe.VersionView(version_id, 1, 0, status, *words.split("; "))


def said(done: object) -> object:
    """Исход — словами и признаком «записано»; отказ — его текстом."""
    return (done.words, done.written) if isinstance(done, writes.Outcome) else done


#: Свои наборы и версии: имя, описание, номер, сохранений, статус, модели, строки состава.
DRAFTS = (
    "SELECT s.name, s.description, v.number, v.saves, v.status, v.platform_models,"
    " array_agg(i.code || ' ' || i.kind ORDER BY i.code)"
    " FROM check_sets s JOIN check_set_versions v ON v.set_id = s.id"
    " LEFT JOIN check_set_items i ON i.version_id = v.id"
    " WHERE s.kind = 'custom' GROUP BY s.id, v.id ORDER BY s.id, v.id"
)
FOUR_ITEMS = ["91 check", "92 check", "answer_mention answer", "visibility_score metric"]
DRAFT_WORDS = (
    "проверок 2 из 6; метрик 1 из 11; проверок выдачи 1 из 7; блок AI-видимости — частично;"
    " модели платформ — базовый"
)
OWN_WORDS = (
    "проверок 3 из 7; метрик 0 из 11; проверок выдачи 0 из 7; блок AI-видимости — нет в наборе;"
    " модели платформ — базовый"
)
ALL_WORDS = (
    "проверок 7 из 7; метрик 11 из 11; проверок выдачи 7 из 7; блок AI-видимости — целиком;"
    " модели платформ — базовый"
)


async def test_a323_create_set_writes_draft_1_under_the_trimmed_name(
    committed: AsyncEngine,
) -> None:
    """A323: `create_set` с пробелами по краям имени — «создан: черновик 1», черновик (1, 0) по
    видам кодов, модели `base`; `describe` — черновик словами; после обоих вызовов сессия не в
    транзакции."""
    await insert_all(R1)
    done = await call(committed, create(name="  Входящий клиент  ", description=""))
    set_id, [version_id] = await ids_of(NAME)
    outcome = writes.Outcome(set_id, version_id, 1, 0, CREATED, True)
    row = (NAME, "", 1, 0, "draft", "base", FOUR_ITEMS)
    assert (done, await fetch(DRAFTS)) == ((outcome, False, 0), [row])
    expected = describe.Description(
        set_id, NAME, "", "custom", "черновик", (view(version_id, "draft", DRAFT_WORDS),)
    )
    assert await call(committed, read(set_id)) == (expected, False, 0)


#: Свободное имя: у отказов не по имени имя годное — случай ломает ровно одно (L182).
OTHER = "Повторный клиент"
#: Занятые имена A324: «Straße» — для свёртки регистра `casefold` (проба 5 шага 0, decisions).
OCCUPIED = (NAME, "Stra\u00dfe")
NAME_RULE = "имя набора — от 1 до 200 знаков без пробелов по краям — поправьте имя"
UNKNOWN = "кода {} нет ни в справочнике (редакция 1), ни в каталогах — уберите его из состава"
TWICE = "код 91 дважды — оставьте один"
REFUSALS: dict[str, tuple[dict[str, Any], str]] = {
    "name-empty": ({"name": ""}, NAME_RULE),
    "name-of-spaces": ({"name": "   "}, NAME_RULE),
    "name-201": ({"name": "и" * 201}, NAME_RULE),
    "name-in-other-case": ({"name": "входящий КЛИЕНТ"}, TAKEN.format(NAME)),
    "name-in-spaces": ({"name": " Входящий клиент "}, TAKEN.format(NAME)),
    "builtin-name-in-other-case": ({"name": "все проверки"}, TAKEN.format(ALL_CHECKS)),
    # `casefold`, а не `lower`: «ß» свёртка делает «ss» (сверх строки A324 — проба 5 шага 0)
    "name-casefold": ({"name": "STRASSE"}, TAKEN.format("Stra\u00dfe")),
    "description-1001": ({"description": "о" * 1001}, LONG),
    "no-codes": (
        {"codes": []},
        "в наборе нет ни одного кода — отметьте хотя бы одну проверку или метрику",
    ),
    # чужой код — рядом с годным `91`: назван только чужой
    "code-77": ({"codes": ["91", "77"]}, UNKNOWN.format("77")),
    "metric-magic": ({"codes": ["91", "magic_metric"]}, UNKNOWN.format("magic_metric")),
    "answer-magic": ({"codes": ["91", "answer_magic"]}, UNKNOWN.format("answer_magic")),
    "91-twice": ({"codes": ["91", "92", "91"]}, TWICE),
    "91-thrice": ({"codes": ["91", "91", "91"]}, TWICE),
    "models-cheap": (
        {"platform_models": "cheap"},
        "модели платформ — base или lite, а не cheap — выберите base или lite",
    ),
    # порядок причин — предложение: сначала коды вне справочника и каталогов, затем повторы — как
    # в строке A324 и как у `codes_of` Ч2.2 (сначала то, чего нет, по строке на каждую)
    "77-and-91-twice": ({"codes": ["77", "91", "91"]}, f"{UNKNOWN.format('77')}\n{TWICE}"),
    # два повтора — по второму появлению кода: сначала `92`, затем `91` (перепись `_repeated`)
    "92-91-twice": (
        {"codes": ["91", "92", "92", "91"]},
        f"код 92 дважды — оставьте один\n{TWICE}",
    ),
    # чужой код дважды — назван один раз и повтором (порча V12)
    "77-twice": ({"codes": ["77", "77"]}, f"{UNKNOWN.format('77')}\nкод 77 дважды — оставьте один"),
}


@pytest.mark.parametrize(("changes", "expected"), list(REFUSALS.values()), ids=list(REFUSALS))
async def test_a324_create_set_refuses_in_words_and_writes_nothing(
    committed: AsyncEngine, changes: dict[str, Any], expected: str
) -> None:
    """A324: `create_set` свободного имени с одной поломкой, каждый отдельно, и две причины разом —
    отказ словами; строк не прибавилось и ни одна не переписана, сессия не в транзакции, замок
    снят."""
    await insert_all(R1)
    for name in OCCUPIED:
        await raw_set(name, (1, "draft", 0, ["91"]))
    before = await snapshot()
    done = await call(committed, create(**({"name": OTHER} | changes)))
    assert (done, await snapshot()) == ((expected, False, 0), before)


WITHOUT_REFERENCE = {
    "with-checks": FOUR,
    "metrics-only": ["visibility_score", "share_of_voice"],
    # «при любом составе»: и пустой — справочник раньше (порча V7)
    "empty": [],
}


@pytest.mark.parametrize("codes", list(WITHOUT_REFERENCE.values()), ids=list(WITHOUT_REFERENCE))
async def test_a324_without_reference_create_set_is_refused_whatever_the_codes(
    committed: AsyncEngine, codes: list[str]
) -> None:
    """A324: без справочника — `NOT_LOADED` и у состава из одних метрик; строк не прибавилось."""
    before = await snapshot()
    done = await call(committed, create(codes=codes))
    assert (done, await snapshot()) == ((NOT_LOADED, False, 0), before)


#: 1000 знаков с переводами строк CRLF: `\r` в счёте, текст — как есть (decisions, L180).
CRLF = "о\r\n" * 333 + "о"
STORED = (
    "SELECT s.name, s.description, v.platform_models FROM check_sets s"
    " JOIN check_set_versions v ON v.set_id = s.id WHERE s.kind = 'custom'"
)
NEIGHBOURS: dict[str, tuple[dict[str, Any], tuple[str, str, str]]] = {
    "name-1": ({"name": "и"}, ("и", "", "base")),
    # длина — после обрезки краёв: 203 знака с пробелами, 200 без них
    "name-200-in-spaces": ({"name": " " + "и" * 200 + "  "}, ("и" * 200, "", "base")),
    # 200 «эсцет» — 200 знаков, свёрткой — 400: длина — до свёртки (L132)
    "name-200-sharp-s": ({"name": "\u00df" * 200}, ("\u00df" * 200, "", "base")),
    "name-tab-newline": ({"name": "\tи\n"}, ("и", "", "base")),
    "description-1000": ({"description": "о" * 1000}, (NAME, "о" * 1000, "base")),
    "description-crlf-1000": ({"description": CRLF}, (NAME, CRLF, "base")),
    "models-lite": ({"platform_models": "lite"}, (NAME, "", "lite")),
}


@pytest.mark.parametrize(("changes", "stored"), list(NEIGHBOURS.values()), ids=list(NEIGHBOURS))
async def test_a324_neighbours_of_the_refusals_are_written(
    committed: AsyncEngine, changes: dict[str, Any], stored: tuple[str, str, str]
) -> None:
    """A324: годные соседи отказов (L53) — имя 1 и 200 знаков после обрезки, описание 1000, с CRLF
    как есть, модели `lite` — «создан: черновик 1», поля — как в вызове."""
    await insert_all(R1)
    done, in_transaction, holders = await call(committed, create(**changes))
    found = (said(done), in_transaction, holders, await fetch(STORED))
    assert found == ((CREATED, True), False, 0, [stored])


async def test_a335_describe_counts_against_the_active_revision(committed: AsyncEngine) -> None:
    """A335: редакция 2 активна — `describe` своего набора из трёх проверок и встроенного: счёт по
    видам, блок и модели словами; сессия не в транзакции, замок снят."""
    await insert_all(R2)
    own = await raw_set(NAME, (1, "active", 0, THREE))
    (_, [own_version]), (builtin, [builtin_version]) = await ids_of(NAME), await ids_of(ALL_CHECKS)
    expected = [
        describe.Description(
            own, NAME, "", "custom", "активен", (view(own_version, "active", OWN_WORDS),)
        ),
        describe.Description(
            builtin,
            ALL_CHECKS,
            "",
            "all_checks",
            "активен",
            (view(builtin_version, "active", ALL_WORDS),),
        ),
    ]
    found = [await call(committed, read(set_id)) for set_id in (own, builtin)]
    assert found == [(description, False, 0) for description in expected]


IN_TRANSACTION = "чтение набора — с новой транзакции: закройте начатую и повторите"


async def test_a335_describe_refuses_without_reference_and_in_a_started_transaction(
    committed: AsyncEngine,
) -> None:
    """A335: без справочника — `NOT_LOADED` у своего и встроенного; id 999 — «набора с id 999 нет…»;
    в начатой транзакции — отказ до чтения, транзакция вызывающего не тронута."""
    own = await raw_set(NAME, (1, "active", 0, THREE))
    builtin, _ = await ids_of(ALL_CHECKS)
    without = [await call(committed, read(set_id)) for set_id in (own, builtin)]
    await insert_all(R2)
    missing = await call(committed, read(999))
    started = []
    async with AsyncSession(committed, expire_on_commit=False) as session:
        await session.execute(text("SELECT 1"))
        for set_id in (own, 999):
            with pytest.raises(service.SetRefusedError) as refused:
                await describe.describe(session, set_id)
            started.append((str(refused.value), session.in_transaction()))
    assert (without, missing) == ([(NOT_LOADED, False, 0)] * 2, (NO_SET, False, 0))
    assert started == [(IN_TRANSACTION, True)] * 2


async def test_a335_describe_counts_only_known_codes(committed: AsyncEngine) -> None:
    """A335 (сверх строки, порчи R4 и R5): сырые коды вне активной редакции и каталогов —
    проверка `96` и метрика `magic_metric` — в счёт не идут."""
    await insert_all(R2)
    own = await raw_set(NAME, (1, "active", 0, ["91", "92", "96", "magic_metric:metric"]))
    found, _, _ = await call(committed, read(own))
    assert found.versions[0][4:6] == ("проверок 2 из 7", "метрик 0 из 11")


OLD = "Для входящих лидов"
NEW = "Для лидов с сайта и из рекламы"
SAVED = "описание сохранено"
BUILTIN = "встроенный набор не правится и не уходит в архив — сделайте копию"
VERSIONS = "SELECT *, xmin::text FROM check_set_versions ORDER BY id"
DESCRIPTIONS = "SELECT id, description FROM check_sets ORDER BY id"
#: Чьё описание, новое описание, слова исхода или отказ, записано ли.
CHANGES: dict[str, tuple[str, str, str, bool]] = {
    "new": ("own", NEW, SAVED, True),
    "1001": ("own", "о" * 1001, LONG, False),
    # описание истории не имеет: у набора в архиве тоже правится
    "archived-set": ("archived", NEW, SAVED, True),
    "builtin": ("builtin", NEW, BUILTIN, False),
    # сверх строки A339 — ветка «нет набора» контракта
    "no-set": ("missing", NEW, NO_SET, False),
}


async def a339_sets() -> dict[str, int]:
    """«Входящий клиент»: активна (1, 0), черновик (2, 1), описание «Для входящих лидов»; набор в
    архиве — версия 1 архивная; встроенный; id 999 — набора нет."""
    own = await raw_set(
        NAME, (1, "active", 0, ["91"]), (2, "draft", 1, ["91", "92"]), description=OLD
    )
    archived = await raw_set("Входящий клиент — архив", (1, "archived", 0, ["91"]))
    builtin, _ = await ids_of(ALL_CHECKS)
    return {"own": own, "archived": archived, "builtin": builtin, "missing": 999}


@pytest.mark.parametrize(
    ("target", "description", "words", "written"), list(CHANGES.values()), ids=list(CHANGES)
)
async def test_a339_set_description_changes_only_the_description(
    committed: AsyncEngine, target: str, description: str, words: str, written: bool
) -> None:
    """A339: `set_description` — новое, 1001 знак, у набора в архиве, у встроенного, id 999: исход
    или отказ; версии и прочие описания прежние, сессия не в транзакции, замок снят."""
    await insert_all(R1)
    ids = await a339_sets()
    versions, descriptions = await fetch(VERSIONS), dict(await fetch(DESCRIPTIONS))
    done = await call(committed, change(ids[target], description))
    outcome = writes.Outcome(ids[target], None, None, None, words, True) if written else words
    after = descriptions | ({ids[target]: description} if written else {})
    found = (done, await fetch(VERSIONS), dict(await fetch(DESCRIPTIONS)))
    assert found == ((outcome, False, 0), versions, after)


async def test_a339_the_same_description_again_writes_nothing(committed: AsyncEngine) -> None:
    """A339: новое описание, затем тот же вызов повтором — «ничего не меняется», строки с `xmin` те
    же."""
    await insert_all(R1)
    set_id = (await a339_sets())["own"]
    first = await call(committed, change(set_id, NEW))
    written = await snapshot()
    again = await call(committed, change(set_id, NEW))
    saved = writes.Outcome(set_id, None, None, None, SAVED, True)
    same = writes.Outcome(set_id, None, None, None, "ничего не меняется", False)
    assert (first, again, await snapshot()) == ((saved, False, 0), (same, False, 0), written)


async def hold(session: AsyncSession, set_id: int) -> list[object]:
    """Набор и его версии в карте сессии после её фиксации: держит вызывающий, а не `work`."""
    async with session.begin():
        found: list[object] = [await session.get(CheckSet, set_id)]
        query = select(CheckSetVersion).where(CheckSetVersion.set_id == set_id)
        return found + list((await session.scalars(query)).all())


async def test_a335_a339_a_held_set_is_read_from_the_base(committed: AsyncEngine) -> None:
    """A335, A339 (сверх строк, находка приёмки): вызывающий держит набор и версии, другая сессия
    правит описание и `saves` черновика — `describe` отдаёт их из базы, а `set_description` прежнего
    описания при чужом в базе его пишет, а не «ничего не меняется»."""
    await insert_all(R1)
    set_id = (await a339_sets())["own"]
    async with AsyncSession(committed, expire_on_commit=False) as session:
        held = await hold(session, set_id)
        await fetch("UPDATE check_sets SET description = $1 WHERE id = $2", NEW, set_id)
        await fetch(
            "UPDATE check_set_versions SET saves = 2 WHERE set_id = $1 AND number = 2", set_id
        )
        seen = await describe.describe(session, set_id)
        held = await hold(session, set_id)
        await fetch("UPDATE check_sets SET description = $1 WHERE id = $2", OLD, set_id)
        done = await publication.set_description(session, set_id, description=NEW)
    saved = writes.Outcome(set_id, None, None, None, SAVED, True)
    found = (seen.description, seen.status, [v.saves for v in seen.versions], done, len(held))
    assert found == (NEW, "активен, есть черновик правки 2", [0, 2], saved, 3)
    assert await fetch("SELECT description FROM check_sets WHERE id = $1", set_id) == [(NEW,)]


async def test_a335_describe_reads_one_snapshot(committed: AsyncEngine, monkeypatch: MP) -> None:
    """A335 (сверх строк, порча R2): между чтением набора и версий другая сессия фиксирует `saves`
    черновика 2 — `describe` отдаёт прежний: всё — одним снимком `REPEATABLE READ`."""
    await insert_all(R1)
    set_id, real = (await a339_sets())["own"], describe.active_revision

    async def edited_meanwhile(session: AsyncSession) -> object:
        await fetch(
            "UPDATE check_set_versions SET saves = 5 WHERE set_id = $1 AND number = 2", set_id
        )
        return await real(session)

    monkeypatch.setattr(describe, "active_revision", edited_meanwhile)
    found, _, _ = await call(committed, read(set_id))
    assert [v.saves for v in found.versions] == [0, 1]


BUSY = "наборы сейчас пишет другая запись: ждали 1 с — повторите позже"
AT_COMMIT = "сбой на фиксации: RuntimeError — запись могла пройти; перечитайте набор перед повтором"


async def test_a403_create_set_gives_up_on_a_held_lock_after_the_limit(
    committed: AsyncEngine, monkeypatch: MP
) -> None:
    """A403: замок `CHECK_SETS` держит соединение теста, предел 1 с — «другая запись…» за 1–5 с,
    ожидание в `pg_locks`, ничего не записано; замок снят — тот же вызов пишет."""
    monkeypatch.setattr(service, "LOCK_WAIT_SECONDS", 1)
    await insert_all(R1)
    before = await snapshot()
    async with holding():
        started = time.monotonic()
        task = asyncio.create_task(call(committed, create()))
        waiting = await dbtools.lock_waiters(locks.CHECK_SETS)
        refused, in_transaction, _ = await task
        took = time.monotonic() - started
        assert (waiting, refused, in_transaction, await snapshot()) == (1, BUSY, False, before)
        assert 1 <= took < 5, f"отказ через {took:.1f} с"
    done, _, _ = await call(committed, create())
    assert (said(done), await fetch(NAMES)) == ((CREATED, True), [(NAME,)])


async def test_a403_a_failure_at_commit_says_the_write_may_have_passed(
    committed: AsyncEngine, monkeypatch: MP
) -> None:
    """A403: фиксация `create_set` проходит, затем бросок (подмена) — «сбой на фиксации…», набор
    есть; повтор — «имя занято…», набор один."""
    await insert_all(R1)
    real = AsyncSession.commit

    async def commit_then_fail(self: AsyncSession) -> None:
        await real(self)
        raise RuntimeError("подмена: сбой после фиксации")

    async with AsyncSession(committed, expire_on_commit=False) as session:
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", commit_then_fail)
            with pytest.raises(service.CommitFailedError) as failed:
                await drafts.create_set(session, name=NAME, codes=FOUR)
        assert (str(failed.value), session.in_transaction()) == (AT_COMMIT, False)
    written = await fetch(NAMES)
    again = await call(committed, create())
    assert (written, again, await fetch(NAMES)) == (
        [(NAME,)],
        (TAKEN.format(NAME), False, 0),
        [(NAME,)],
    )


INSERT = text("INSERT INTO check_sets (name, kind) VALUES ('Входящий клиент', 'custom')")
NO_WRITE = writes.Outcome(None, None, None, None, "ничего не меняется", False)
#: Чем кончается работа после своей записи — и что отдаёт обёртка: исход или (класс, текст).
ENDINGS: dict[str, tuple[BaseException | None, object]] = {
    "refusal": (service.SetRefusedError("проба: отказ"), ("SetRefusedError", "проба: отказ")),
    "not-loaded": (store.NotLoadedError(store.NOT_LOADED), ("SetRefusedError", NOT_LOADED)),
    "failure": (
        RuntimeError("подмена: сбой работы"),
        ("WriteFailedError", "сбой записи: RuntimeError — наборы не тронуты, повторите"),
    ),
    "nothing-to-write": (None, NO_WRITE),
}


def work_then(ending: BaseException | None) -> Callable[[AsyncSession], Awaitable[writes.Outcome]]:
    """Работа обёртки: пишет набор, затем бросает `ending` — или отдаёт исход «без записи»."""

    async def work(session: AsyncSession) -> writes.Outcome:
        await session.execute(INSERT)
        if ending is not None:
            raise ending
        return NO_WRITE

    return work


@pytest.mark.parametrize(("ending", "expected"), list(ENDINGS.values()), ids=list(ENDINGS))
async def test_a403_the_write_wrapper_rolls_back_what_the_work_wrote(
    committed: AsyncEngine, ending: BaseException | None, expected: object
) -> None:
    """A403 (обёртка записи, сверх строки примера): работа пишет набор, затем — отказ,
    `NotLoadedError`, сбой или исход «без записи»; всё — откат, отказы — словами обёртки."""
    before = await snapshot()
    async with AsyncSession(committed, expire_on_commit=False) as session:
        try:
            done: object = await writes.write(session, work_then(ending))
        except (service.SetRefusedError, service.WriteFailedError) as failed:
            done = (type(failed).__name__, str(failed))
        key = locks.CHECK_SETS
        holders = await fetch_one(HOLDERS, key >> 32, key & 0xFFFFFFFF)
        in_transaction = session.in_transaction()
    assert (done, in_transaction, holders, await snapshot()) == (expected, False, 0, before)


async def test_the_write_wrapper_refuses_in_a_started_transaction(committed: AsyncEngine) -> None:
    """Обёртка записи (сверх строк примеров, решение ведущей 2026-11-30): в начатой транзакции —
    отказ до замка; транзакция вызывающего со своей записью не тронута."""
    async with AsyncSession(committed, expire_on_commit=False) as session:
        await session.execute(INSERT)
        with pytest.raises(service.SetRefusedError) as refused:
            await writes.write(session, work_then(None))
        key = locks.CHECK_SETS
        holders = await fetch_one(HOLDERS, key >> 32, key & 0xFFFFFFFF)
        own = await session.scalar(
            text("SELECT count(*) FROM check_sets WHERE name = :n"), {"n": NAME}
        )
        state = (str(refused.value), session.in_transaction(), holders, own)
        await session.rollback()
    assert state == ("запись набора — с новой транзакции: закройте начатую и повторите", True, 0, 1)
    assert await fetch(NAMES) == []


async def test_a403_the_write_waits_10_seconds_at_most(committed: AsyncEngine) -> None:
    """A403 (сверх строки): без подмены предел ожидания записи — 10 с (README «Наборы проверок»)."""
    found: list[object] = []

    async def work(session: AsyncSession) -> writes.Outcome:
        found.append(await session.scalar(text("SELECT current_setting('lock_timeout')")))
        return NO_WRITE

    assert (await call(committed, lambda session: writes.write(session, work)), found) == (
        (NO_WRITE, False, 0),
        ["10s"],
    )
