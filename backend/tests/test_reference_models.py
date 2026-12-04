"""Таблицы справочника на настоящем Postgres (A300–A302, A407–A409, A413): ревизии `0003` и
`0007`, ограничения по имени, строки и пороги любой редакции под триггером `reference_frozen`,
условие частичного индекса модели против базы."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import asyncpg
import dbtools
import pytest
from dbtools import public_tables, refused_by, version
from reference_sample import SAMPLE, SAMPLE2, SAMPLE_V2, insert_revision
from sqlalchemy.ext.asyncio import AsyncEngine

from ai_geo_audit import schema
from ai_geo_audit.reference.models import ReferenceCheck, ReferenceParam, ReferenceRevision, Scope
from ai_geo_audit.storage.models import enum_drift

#: Таблицы справочника — по именам моделей: тест следит за моделями, а не за своим списком.
TABLES = {model.__tablename__ for model in (ReferenceRevision, ReferenceCheck, ReferenceParam)}
#: Функция и триггеры неизменности: в метаданных моделей их нет, их несёт только ревизия.
FROZEN_OBJECTS = (
    "SELECT 'функция ' || proname FROM pg_proc WHERE proname = 'reference_frozen' UNION ALL"
    " SELECT 'триггер ' || tgname FROM pg_trigger WHERE NOT tgisinternal"
    " AND tgname LIKE 'reference%'"
)
FROZEN = ["триггер reference_checks_frozen", "триггер reference_params_frozen"]
FROZEN += ["функция reference_frozen"]
FROZEN_TEXT = "строки редакции справочника не меняются — правка идёт новой редакцией"


async def frozen_objects() -> list[str]:
    conn = await asyncpg.connect(dbtools._raw(dbtools.own_url()))
    try:
        return sorted(row[0] for row in await conn.fetch(FROZEN_OBJECTS))
    finally:
        await conn.close()


async def test_a300_tables_and_trigger_come_with_0003_and_go_with_its_downgrade() -> None:
    """A300, A320, A402, A340, A407: `alembic upgrade head` с пустой схемы — голова цепочки
    (`dbtools.HEAD`: `0003` у Ч2.1, с Ч2.2 — `0004`, с Ч2.2б — `0005`, с Ч3.1 — `0006`, с
    Ч2.1в — `0007`), три таблицы, функция и два триггера неизменности; `alembic check` —
    модели против базы с флагами сверки — код 0; откат на ревизию до поставки (`0002`) убирает
    таблицы, функцию и триггеры; снова `upgrade head` — код 0 и всё на месте."""
    await dbtools.empty_schema(dbtools.own_url())
    try:
        up = dbtools.alembic("upgrade", "head")
        head, made, objects = await version(), await public_tables(), await frozen_objects()
        check = dbtools.alembic("check")
        down = dbtools.alembic("downgrade", "0002")
        left, left_objects = TABLES & await public_tables(), await frozen_objects()
        again = dbtools.alembic("upgrade", "head")
        made_again, objects_again = await public_tables(), await frozen_objects()
    finally:
        await dbtools.prepare()
    runs = {"вверх": up, "check": check, "вниз": down, "снова вверх": again}
    assert {what: run.returncode for what, run in runs.items() if run.returncode} == {}
    assert (head, made >= TABLES, objects) == (dbtools.HEAD, True, FROZEN)
    assert (left, left_objects) == (set(), [])
    assert (made_again >= TABLES, objects_again) == (True, FROZEN)


SHA = hashlib.sha256("Ф".encode()).hexdigest()
#: Годный заголовок редакции из файла: каждая проба меняет в нём своё.
REVISION: dict[str, Any] = {
    "id": 1,
    "number": 1,
    "status": "active",
    "source": "file",
    "file_sha256": SHA,
    "file_rows": 6,
    "source_date": date(2026, 11, 18),
    "reason": "проба",
}
EDIT = {"source": "edit", "file_sha256": None, "file_rows": None, "source_date": None, "reason": ""}
ARCHIVED = {"status": "archived", "archived_at": datetime(2026, 11, 26, tzinfo=UTC)}


def revisions(*changes: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Заголовки с id и номерами 1, 2…; у каждого — свои правки годного."""
    return [
        ("reference_revisions", REVISION | {"id": n, "number": n} | change)
        for n, change in enumerate(changes, 1)
    ]


REVISION_CASES = [
    ("second-active", [{}, {}], "uq_reference_revisions_active"),
    ("number-again", [ARCHIVED, {"number": 1}], "uq_reference_revisions_number"),
    ("number-0", [{"number": 0}], "ck_reference_revisions_number"),
    ("file-without-sha", [{"file_sha256": None}], "ck_reference_revisions_file"),
    ("sha-63", [{"file_sha256": SHA[:63]}], "ck_reference_revisions_file"),
    ("sha-65", [{"file_sha256": SHA + "0"}], "ck_reference_revisions_file"),
    ("sha-upper", [{"file_sha256": SHA.upper()}], "ck_reference_revisions_file"),
    ("edit-with-sha", [EDIT | {"file_sha256": SHA}], "ck_reference_revisions_file"),
    ("file-without-reason", [{"reason": ""}], "ck_reference_revisions_reason"),
    ("reason-501", [{"reason": "п" * 501}], "ck_reference_revisions_reason"),
    ("archived-without-time", [{"status": "archived"}], "ck_reference_revisions_archived_at"),
    ("file-without-rows", [{"file_rows": None}], "ck_reference_revisions_file"),
    ("file-without-date", [{"source_date": None}], "ck_reference_revisions_file"),
    ("edit-with-rows", [EDIT | {"file_rows": 6}], "ck_reference_revisions_file"),
    ("edit-with-date", [EDIT | {"source_date": date(2026, 11, 18)}], "ck_reference_revisions_file"),
    (
        "active-with-time",
        [{"archived_at": ARCHIVED["archived_at"]}],
        "ck_reference_revisions_archived_at",
    ),
    (
        "based-on-nothing",
        [{"based_on_id": 99}],
        "fk_reference_revisions_based_on_id_reference_revisions",
    ),
    ("file", [{}], None),
    ("edit", [EDIT], None),
    ("reason-500", [{"reason": "п" * 500}], None),
    ("archived-and-active", [ARCHIVED, {"based_on_id": 1}], None),
    ("two-archived", [ARCHIVED, ARCHIVED], None),
]


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [pytest.param(changes, name, id=case) for case, changes, name in REVISION_CASES],
)
async def test_a301_raw_revision_insert_is_refused_by_its_own_constraint(
    changes: list[dict[str, Any]], constraint: str | None
) -> None:
    """A301: сырые вставки заголовков редакций, каждая отдельно: вторая `active`, номер повтором,
    номер 0, файл без sha256, sha256 из 63 знаков и заглавными, правка с sha256, файл без причины,
    причина 501 знак, `archived` без `archived_at` — отказ базы по имени своего ограничения; каждое
    условие проверки и годные соседи (L53) — тоже здесь."""
    assert await refused_by(*revisions(*changes)) == constraint


#: Годная строка справочника и её порог: каждая проба меняет своё.
CHECK: dict[str, Any] = {
    "id": 1,
    "revision_id": 1,
    "position": 1,
    "code": "92",
    "block": "блок 92",
    "name": "проверка 92",
    "method": "rules",
    "coverage": "full",
    "norm": "норма 92",
    "error": "ошибка 92",
    "recommendation": "рекомендация 92",
    "importance": "important",
    "scope": "pages",
    "share_percent": Decimal("10"),
}
PARAM: dict[str, Any] = {
    "check_id": 1,
    "name": "max_seconds",
    "value": Decimal("3.25"),
    "min_value": Decimal("0.1"),
    "max_value": Decimal("60"),
    "unit": "s",
}
SECOND_CHECK = CHECK | {"id": 2, "position": 2, "code": "93"}
CHECK_CASES: list[tuple[str, dict[str, Any], str | None]] = [
    ("code-9a", {"code": "9a"}, "ck_reference_checks_code"),
    ("code-123", {"code": "123"}, "ck_reference_checks_code"),
    ("code-9.123", {"code": "9.123"}, "ck_reference_checks_code"),
    ("name-201", {"name": "и" * 201}, "ck_reference_checks_names"),
    ("name-empty", {"name": ""}, "ck_reference_checks_names"),
    ("block-201", {"block": "б" * 201}, "ck_reference_checks_names"),
    ("block-empty", {"block": ""}, "ck_reference_checks_names"),
    ("norm-empty", {"norm": ""}, "ck_reference_checks_texts"),
    ("norm-4001", {"norm": "н" * 4001}, "ck_reference_checks_texts"),
    ("error-empty", {"error": ""}, "ck_reference_checks_texts"),
    ("error-4001", {"error": "о" * 4001}, "ck_reference_checks_texts"),
    ("recommendation-empty", {"recommendation": ""}, "ck_reference_checks_texts"),
    ("recommendation-4001", {"recommendation": "р" * 4001}, "ck_reference_checks_texts"),
    ("method-magic", {"method": "magic"}, "ck_reference_checks_method"),
    ("coverage-maybe", {"coverage": "maybe"}, "ck_reference_checks_coverage"),
    ("importance-urgent", {"importance": "urgent"}, "ck_reference_checks_importance"),
    ("scope-everywhere", {"scope": "everywhere"}, "ck_reference_checks_scope"),
    ("share-at-site", {"scope": "site"}, "ck_reference_checks_share_scope"),
    ("pages-without-share", {"share_percent": None}, "ck_reference_checks_share_scope"),
    (
        "sample-without-share",
        {"scope": "sample", "share_percent": None},
        "ck_reference_checks_share_scope",
    ),
    ("share-0", {"share_percent": Decimal("0")}, "ck_reference_checks_share_range"),
    ("share-100.5", {"share_percent": Decimal("100.5")}, "ck_reference_checks_share_range"),
    (
        "revision-missing",
        {"revision_id": 99},
        "fk_reference_checks_revision_id_reference_revisions",
    ),
    ("code-9", {"code": "9"}, None),
    ("code-92.1", {"code": "92.1"}, None),
    ("names-200", {"name": "и" * 200, "block": "б" * 200}, None),
    ("texts-4000", {"norm": "н" * 4000, "error": "о" * 4000, "recommendation": "р" * 4000}, None),
    ("site-without-share", {"scope": "site", "share_percent": None}, None),
    ("share-100", {"share_percent": Decimal("100")}, None),
    ("share-0.01", {"share_percent": Decimal("0.01")}, None),
]
PARAM_CASES: list[tuple[str, dict[str, Any], str | None]] = [
    ("name-Max", {"name": "Max"}, "ck_reference_params_name"),
    ("name-digit-first", {"name": "1x"}, "ck_reference_params_name"),
    ("name-41", {"name": "a" * 41}, "ck_reference_params_name"),
    ("value-61", {"value": Decimal("61")}, "ck_reference_params_in_range"),
    ("value-0.05", {"value": Decimal("0.05")}, "ck_reference_params_in_range"),
    (
        "min-is-max",
        {"min_value": Decimal("3.25"), "max_value": Decimal("3.25")},
        "ck_reference_params_bounds",
    ),
    ("unit-furlong", {"unit": "furlong"}, "ck_reference_params_unit"),
    ("check-missing", {"check_id": 99}, "fk_reference_params_check_id_reference_checks"),
    ("name-40", {"name": "a" * 40}, None),
    ("name-with-digit", {"name": "p95_ms"}, None),
    ("value-60", {"value": Decimal("60")}, None),
    ("value-0.1", {"value": Decimal("0.1")}, None),
]
TWICE = [
    (
        "code-twice",
        ("reference_checks", SECOND_CHECK | {"code": "92"}),
        "uq_reference_checks_revision_id_code",
    ),
    (
        "position-twice",
        ("reference_checks", SECOND_CHECK | {"position": 1}),
        "uq_reference_checks_revision_id_position",
    ),
    ("param-twice", ("reference_params", PARAM), "uq_reference_params_check_id_name"),
    ("another-row-and-param", ("reference_checks", SECOND_CHECK), None),
]


def one_row(check: dict[str, Any], param: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Годная редакция с одной строкой и одним порогом — с правками строки и порога."""
    return [
        ("reference_revisions", REVISION),
        ("reference_checks", CHECK | check),
        ("reference_params", PARAM | param),
    ]


@pytest.mark.parametrize(
    ("inserts", "constraint"),
    [pytest.param(one_row(c, {}), name, id=f"row-{case}") for case, c, name in CHECK_CASES]
    + [pytest.param(one_row({}, p), name, id=f"param-{case}") for case, p, name in PARAM_CASES]
    + [pytest.param([*one_row({}, {}), more], name, id=case) for case, more, name in TWICE],
)
async def test_a301_raw_row_and_param_insert_is_refused_by_its_own_constraint(
    inserts: list[tuple[str, dict[str, Any]]], constraint: str | None
) -> None:
    """A301: сырые вставки строк и порогов, каждая отдельно: код `92` дважды в редакции, место
    повтором, код `9a`, имя 201 знак, пустая норма, норма 4001 знак, способ `magic`, охват `maybe`,
    важность `urgent`, область `everywhere`, доля у строки «сайт», «все страницы» без доли, доля 0 и
    100.5, порог `max_seconds` дважды у строки, имя порога `Max`, порог 61 при пределах 0.1–60,
    `min` = `max`, единица `furlong` — отказ базы по имени своего ограничения; каждое условие
    проверки и годные соседи (L53) — тоже здесь."""
    assert await refused_by(*inserts) == constraint


#: Правки строк и порогов сырыми командами; `$1` — id редакции.
CHANGES = {
    "update-param-92": (
        "UPDATE reference_params SET value = 3.5 WHERE check_id IN"
        " (SELECT id FROM reference_checks WHERE revision_id = $1 AND code = '92')"
    ),
    "update-norm-93": (
        "UPDATE reference_checks SET norm = 'другая' WHERE revision_id = $1 AND code = '93'"
    ),
    "delete-param-92": (
        "DELETE FROM reference_params WHERE check_id IN"
        " (SELECT id FROM reference_checks WHERE revision_id = $1 AND code = '92')"
    ),
    "delete-row-94": "DELETE FROM reference_checks WHERE revision_id = $1 AND code = '94'",
}
SNAPSHOT = (
    "SELECT c.revision_id, c.position, c.code, c.block, c.name, c.method, c.coverage, c.norm,"
    " c.error, c.recommendation, c.importance, c.scope, c.share_percent, p.name, p.value,"
    " p.min_value, p.max_value, p.unit FROM reference_checks c"
    " LEFT JOIN reference_params p ON p.check_id = c.id ORDER BY c.id, p.id"
)


@pytest.mark.parametrize("statement", list(CHANGES.values()), ids=list(CHANGES))
async def test_a302_rows_and_params_of_every_revision_do_not_change(statement: str) -> None:
    """A302: редакции 1 из Ф (`archived`) и 2 из Ф2 (`active`) — сырыми вставками помощника; в
    каждой сырой командой `UPDATE` порога `92`, `UPDATE` нормы `93`, `DELETE` порога `92`, `DELETE`
    строки `94` — отказ базы `reference_frozen` со своими словами; строки и пороги обеих редакций на
    месте, значения прежние."""
    conn = await asyncpg.connect(dbtools._raw(dbtools.own_url()))
    outer = conn.transaction()
    await outer.start()
    refusals = []
    try:
        first = await insert_revision(conn, SAMPLE, number=1, status="archived")
        second = await insert_revision(conn, SAMPLE2, number=2, based_on=first)
        before = [tuple(row) for row in await conn.fetch(SNAPSHOT)]
        for revision in (first, second):
            try:
                async with conn.transaction():
                    await conn.execute(statement, revision)
            except asyncpg.RestrictViolationError as refused:
                refusals.append((refused.constraint_name, str(refused)))
        after = [tuple(row) for row in await conn.fetch(SNAPSHOT)]
    finally:
        await outer.rollback()
        await conn.close()
    assert refusals == [("reference_frozen", FROZEN_TEXT)] * 2
    assert (len(before), after) == (13, before)


#: Области перечня модели с Ч2.1в — в порядке записи (A407).
FOUR = ["site", "pages", "sample", "priority"]
SCOPE_CHECK = (
    "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
    " WHERE conname = 'ck_reference_checks_scope'"
)


def quoted(expression: str) -> list[str]:
    """Значения в кавычках из выражения Postgres или SQLAlchemy — по порядку."""
    return re.findall(r"'([^']*)'", expression)


async def scope_values() -> list[str]:
    """Значения проверки области в базе."""
    conn = await asyncpg.connect(dbtools._raw(dbtools.own_url()))
    try:
        return quoted(await conn.fetchval(SCOPE_CHECK) or "")
    finally:
        await conn.close()


async def test_a407_priority_pages_come_with_0007_and_again_after_a_downgrade(
    engine: AsyncEngine,
) -> None:
    """A407: `alembic upgrade head` с пустой схемы — голова цепочки (`dbtools.HEAD`, с Ч2.1в —
    `0007`); сверка моделей с базой — `alembic check` и перечисления (A16) — расхождений нет;
    проверка области — четыре значения в порядке перечня модели; после отката на `0006` и снова
    `upgrade head` — снова четыре."""
    await dbtools.empty_schema(dbtools.own_url())
    try:
        up = dbtools.alembic("upgrade", "head")
        head, scopes = await version(), await scope_values()
        check = dbtools.alembic("check")
        async with engine.connect() as conn:
            drift = await enum_drift(conn, schema.metadata)
        down = dbtools.alembic("downgrade", "0006")
        again = dbtools.alembic("upgrade", "head")
        scopes_again = await scope_values()
    finally:
        await dbtools.prepare()
    runs = {"вверх": up, "check": check, "вниз": down, "снова вверх": again}
    assert {what: run.returncode for what, run in runs.items() if run.returncode} == {}
    assert ([scope.value for scope in Scope], head, scopes, drift) == (FOUR, dbtools.HEAD, FOUR, [])
    assert scopes_again == FOUR


async def test_the_downgrade_of_0007_brings_back_three_scopes() -> None:
    """Без номера примера, источник — In scope п. 3 спеки Ч2.1в: откат ревизии `0007` — снова три
    значения. С пустой схемы `upgrade head`, затем откат на `0006` — голова `0006`, проверка
    области — три прежних значения в прежнем порядке."""
    await dbtools.empty_schema(dbtools.own_url())
    try:
        runs = [dbtools.alembic("upgrade", "head"), dbtools.alembic("downgrade", "0006")]
        below = (await version(), await scope_values())
    finally:
        await dbtools.prepare()
    assert ([run.returncode for run in runs], below) == ([0, 0], ("0006", FOUR[:3]))


#: Строка справочника Ф2 Ч2.1в сырой вставкой: область и доля — каждая проба своё (A408).
V2_CHECK_CASES: list[tuple[str, dict[str, Any], str | None]] = [
    ("priority-share-30", {"scope": "priority", "share_percent": Decimal("30")}, None),
    (
        "everywhere-share-30",
        {"scope": "everywhere", "share_percent": Decimal("30")},
        "ck_reference_checks_scope",
    ),
    (
        "priority-without-share",
        {"scope": "priority", "share_percent": None},
        "ck_reference_checks_share_scope",
    ),
]


@pytest.mark.parametrize(
    ("check", "constraint"), [pytest.param(c, name, id=case) for case, c, name in V2_CHECK_CASES]
)
async def test_a408_a_raw_priority_row_is_judged_by_scope_and_share(
    check: dict[str, Any], constraint: str | None
) -> None:
    """A408: сырые вставки строки справочника, каждая отдельно: приоритетные страницы с долей 30 —
    принята; область `everywhere` с долей 30 — отказ `ck_reference_checks_scope`; приоритетные
    страницы без доли — `ck_reference_checks_share_scope`. Каждая ломает одну проверку: отказ идёт
    по первой по имени, вторую он бы спрятал (L182, L222)."""
    assert await refused_by(*one_row(check, {})) == constraint


SCOPE_ROWS = "SELECT scope, count(*) FROM reference_checks GROUP BY scope ORDER BY scope"


async def test_a409_the_downgrade_is_refused_while_a_priority_row_exists() -> None:
    """A409: в базе редакция из Ф2 Ч2.1в — две строки `priority`; `alembic downgrade 0006` — код не
    0, отказ базы на проверке области `ck_reference_checks_scope`; прогон — одна транзакция (A18):
    голова прежняя, строк по областям до и после поровну."""
    conn = await asyncpg.connect(dbtools._raw(dbtools.own_url()))
    try:
        await insert_revision(conn, SAMPLE_V2, number=1)
        before = [tuple(row) for row in await conn.fetch(SCOPE_ROWS)]
        down = dbtools.alembic("downgrade", "0006")
        head = await version()
        after = [tuple(row) for row in await conn.fetch(SCOPE_ROWS)]
    finally:
        await conn.close()
        await dbtools.prepare()
    assert (down.returncode != 0, "ck_reference_checks_scope" in down.stderr) == (True, True)
    assert (head, after, ("priority", 2) in before) == (dbtools.HEAD, before, True)


INDEX = "uq_reference_revisions_active"
INDEX_DEF = "SELECT pg_get_indexdef(oid) FROM pg_class WHERE relname = $1"


async def test_a413_the_active_revision_index_has_one_condition_in_model_and_database() -> None:
    """A413, сверх ТЗ — долг по путям `reference/models.py:133`: условие частичного индекса
    `uq_reference_revisions_active` у модели (`postgresql_where` в метаданных) и в базе после
    `upgrade head` (`pg_get_indexdef`) — статусы `active`, и там, и там. `alembic check` условие
    частичного индекса не сравнивает, а базу строит ревизия `0003`: модель разошлась бы молча."""
    (index,) = [i for i in schema.metadata.tables["reference_revisions"].indexes if i.name == INDEX]
    model = quoted(str(index.dialect_options["postgresql"]["where"]))
    conn = await asyncpg.connect(dbtools._raw(dbtools.own_url()))
    try:
        definition = await conn.fetchval(INDEX_DEF, INDEX)
    finally:
        await conn.close()
    assert (model, quoted(definition.split(" WHERE ", 1)[1])) == (["active"], ["active"])
