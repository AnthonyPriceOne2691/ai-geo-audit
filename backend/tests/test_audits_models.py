"""Таблица аудитов на настоящем Postgres (A340, A352, A353): ревизия `0006` и откат на `0005`,
правила моделей, частичный уникальный индекс «такого же», ограничения по имени с обеих сторон
каждой границы.

Строки ставят сырые вставки в транзакции с откатом (`refused_by`): свои набор, его активная версия
и редакция справочника — с id 10; аудит меняет в годной строке одно поле (L182)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import asyncpg
import dbtools
import pytest
from dbtools import public_tables, refused_by, version
from sqlalchemy.ext.asyncio import AsyncEngine

from ai_geo_audit import schema
from ai_geo_audit.audits.models import ACTIVE, WORDS, Audit, AuditStatus
from ai_geo_audit.storage import locks, models

BODY = "SELECT pg_get_functiondef('check_set_frozen'::regproc)"
INDEX = "SELECT pg_get_indexdef('uq_audits_active_target'::regclass)"
PUBLISHED = datetime(2026, 12, 3, 9, tzinfo=UTC)
#: Годные набор, его активная версия и редакция справочника.
BASE: tuple[tuple[str, dict[str, Any]], ...] = (
    ("check_sets", {"id": 10, "name": "Входящий клиент", "kind": "custom"}),
    (
        "check_set_versions",
        {"id": 10, "set_id": 10, "number": 1, "status": "active", "published_at": PUBLISHED},
    ),
    ("reference_revisions", {"id": 10, "number": 1, "status": "active", "source": "edit"}),
)
#: Годная строка аудита: канон домена, путь страницы, своя версия и редакция.
AUDIT: dict[str, Any] = {
    "domain": "example.org",
    "language": "uk",
    "country": "UA",
    "mode": "economy",
    "priority_pages": ["/"],
    "check_set_version_id": 10,
    "reference_revision_id": 10,
}


def audit(**changes: Any) -> tuple[str, dict[str, Any]]:
    return ("audits", AUDIT | changes)


async def fetchval(query: str) -> Any:
    conn = await asyncpg.connect(dbtools._raw(dbtools.own_url()))
    try:
        return await conn.fetchval(query)
    finally:
        await conn.close()


async def test_a340_audits_come_with_0006_and_go_with_its_downgrade() -> None:
    """A340: `alembic upgrade head` с пустой схемы — голова `dbtools.HEAD`, таблица `audits`;
    `alembic check` — модели против базы с флагами сверки — код 0; откат на `0005` снимает таблицу,
    тело `check_set_frozen()` после него — то же, что на голове (`pg_get_functiondef`); снова
    `upgrade head` — код 0, таблица на месте. Голова — в `finally`."""
    await dbtools.empty_schema(dbtools.own_url())
    try:
        up = dbtools.alembic("upgrade", "head")
        head, made, body = await version(), await public_tables(), await fetchval(BODY)
        check = dbtools.alembic("check")
        down = dbtools.alembic("downgrade", "0005")
        down_head, left, down_body = await version(), await public_tables(), await fetchval(BODY)
        again = dbtools.alembic("upgrade", "head")
        made_again = await public_tables()
    finally:
        await dbtools.prepare()
    runs = {"вверх": up, "check": check, "вниз": down, "снова вверх": again}
    assert {what: run.returncode for what, run in runs.items() if run.returncode} == {}
    assert (head, "audits" in made, "audits" in made_again) == (dbtools.HEAD, True, True)
    assert (down_head, "audits" in left, down_body) == ("0005", False, body)


async def test_a340_audit_model_is_in_schema_and_follows_the_rules(engine: AsyncEngine) -> None:
    """A340: модель аудита — в `schema.py`; правила моделей (A15) и сверка перечислений с базой
    (A16) по `schema.py` — нарушений 0; ключ `AUDIT_START` — в реестре замков, ключи различны
    (A19)."""
    assert Audit.__tablename__ in schema.metadata.tables
    assert models.model_problems(schema.metadata) == []
    async with engine.connect() as conn:
        assert await models.enum_drift(conn, schema.metadata) == []
    keys = list(locks.REGISTRY.values())
    assert (locks.REGISTRY["audit_start"], len(set(keys))) == (locks.AUDIT_START, len(keys))


SAME_TARGET: list[tuple[str, dict[str, Any], dict[str, Any], str | None]] = [
    ("same-running", {"status": "running"}, {}, "uq_audits_active_target"),
    ("same-review", {"status": "review"}, {}, None),
    ("other-domain", {"status": "running"}, {"domain": "example.net"}, None),
    ("other-language", {"status": "running"}, {"language": "en"}, None),
    ("other-country", {"status": "running"}, {"country": "PL"}, None),
]


@pytest.mark.parametrize(
    ("first", "second", "constraint"),
    [case[1:] for case in SAME_TARGET],
    ids=[case[0] for case in SAME_TARGET],
)
async def test_a352_second_audit_of_the_same_target_is_refused_by_the_index(
    first: dict[str, Any], second: dict[str, Any], constraint: str | None
) -> None:
    """A352: сырая вставка второго аудита «в очереди» с тем же доменом, языком и страной при № 1
    «в работе» — `uq_audits_active_target`; при № 1 `review` — проходит; другой домен, другой язык,
    другая страна — каждая отдельно — проходят (L252)."""
    assert await refused_by(*BASE, audit(**first), audit(**second)) == constraint


async def test_a352_index_condition_is_the_code_constant_and_words_are_the_spec_table() -> None:
    """A352: статусы в условии `uq_audits_active_target` из базы — ровно константа кода `ACTIVE`,
    кортежем (L251): `queued`, `running`, `paused`; слова семи статусов — ровно таблица спеки."""
    found = re.findall(r"'([^']*)'", (await fetchval(INDEX)).split(" WHERE ", 1)[1])
    expected = ["queued", "running", "paused"]
    assert (type(ACTIVE), found, [str(status) for status in ACTIVE]) == (tuple, expected, expected)
    assert set(WORDS) == set(AuditStatus)
    assert {str(status): word for status, word in WORDS.items()} == {
        "queued": "в очереди",
        "running": "в работе",
        "paused": "на паузе",
        "review": "ждёт подтверждения",
        "done": "готов",
        "cancelled": "отменён",
        "failed": "остановлен сбоем",
    }


async def test_the_model_index_condition_is_the_one_in_the_base() -> None:
    """Сверх строк примеров (находка второй проверяющей 2026-12-03): статусы условия частичного
    индекса «такого же» у модели — `postgresql_where` индекса `uq_audits_active_target` таблицы
    `audits` в метаданных — те же и в том же порядке, что в базе после `upgrade head`
    (`pg_get_indexdef`): `alembic check` условие частичного индекса не сравнивает, а базу строит
    ревизия."""
    indexes = Audit.metadata.tables["audits"].indexes
    [index] = [i for i in indexes if i.name == "uq_audits_active_target"]
    model = re.findall(r"'([^']*)'", str(index.dialect_options["postgresql"]["where"]))
    base = re.findall(r"'([^']*)'", (await fetchval(INDEX)).split(" WHERE ", 1)[1])
    expected = ["queued", "running", "paused"]
    assert (model, base) == (expected, expected)


def pages(count: int) -> list[str]:
    return [f"/{n}" for n in range(count)]


BOUNDS: list[tuple[str, dict[str, Any], str | None]] = [
    ("limit-499", {"page_limit": 499}, "ck_audits_page_limit"),
    ("limit-1500", {"page_limit": 1500}, "ck_audits_page_limit"),
    ("limit-10001", {"page_limit": 10001}, "ck_audits_page_limit"),
    ("pages-0", {"priority_pages": []}, "ck_audits_priority_pages"),
    ("pages-11", {"priority_pages": pages(11)}, "ck_audits_priority_pages"),
    ("competitors-6", {"competitors": pages(6)}, "ck_audits_competitors"),
    ("queries-101", {"queries": pages(101)}, "ck_audits_queries"),
    ("status-lost", {"status": "lost"}, "ck_audits_status"),
    ("mode-fast", {"mode": "fast"}, "ck_audits_mode"),
    ("domain-upper", {"domain": "Example.org"}, "ck_audits_domain"),
    ("domain-2", {"domain": "ab"}, "ck_audits_domain"),
    ("domain-254", {"domain": "a" * 254}, "ck_audits_domain"),
    ("language-UK", {"language": "UK"}, "ck_audits_language"),
    ("language-u", {"language": "u"}, "ck_audits_language"),
    ("language-ukr", {"language": "ukr"}, "ck_audits_language"),
    ("country-ua", {"country": "ua"}, "ck_audits_country"),
    ("country-U", {"country": "U"}, "ck_audits_country"),
    ("country-UAA", {"country": "UAA"}, "ck_audits_country"),
    (
        "no-version",
        {"check_set_version_id": 999},
        "fk_audits_check_set_version_id_check_set_versions",
    ),
    (
        "no-revision",
        {"reference_revision_id": 999},
        "fk_audits_reference_revision_id_reference_revisions",
    ),
    ("limit-500", {"page_limit": 500}, None),
    ("limit-2000", {"page_limit": 2000}, None),
    ("limit-10000", {"page_limit": 10000}, None),
    ("pages-1", {"priority_pages": pages(1)}, None),
    ("pages-10", {"priority_pages": pages(10)}, None),
    ("competitors-5", {"competitors": pages(5)}, None),
    ("queries-100", {"queries": pages(100)}, None),
    ("domain-3", {"domain": "a.b"}, None),
    ("domain-253", {"domain": "a" * 253}, None),
]


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [case[1:] for case in BOUNDS],
    ids=[case[0] for case in BOUNDS],
)
async def test_a353_raw_audit_insert_is_refused_by_its_own_constraint(
    changes: dict[str, Any], constraint: str | None
) -> None:
    """A353: сырая вставка аудита, где сломано одно поле, — отказ по имени своего ограничения: лимит
    499, 1500, 10001; ни одной и 11 страниц; 6 конкурентов; 101 запрос; статус `lost`; режим
    `fast`; домен с заглавной, 2 и 254 знака; язык и страна не той формы; версии и редакции нет.
    Соседние годные — лимит 500, 2000, 10 000; 1 и 10 страниц; 5 конкурентов; 100 запросов; домен
    3 и 253 знака — проходят (L225)."""
    assert await refused_by(*BASE, audit(**changes)) == constraint
