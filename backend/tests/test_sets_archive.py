"""Архив и копия набора (A331 — `archive_set`, `describe` и `codes_of` набора в архиве, встроенный;
A333 — `copy_set`): вызов из своей сессии вне транзакции, на фиксациях; наборы — сырые вставки,
тексты — литералами (L36)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from reference_sample import SAMPLE, insert_all
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_sets_codes import SIX, codes
from test_sets_create import (
    ARCHIVE,
    DRAFT_WORDS,
    NAME,
    NOT_LOADED,
    OLD,
    PUBLISH,
    R1,
    call,
    hold,
    ids_of,
    raw_set,
    read,
    said,
    snapshot,
)
from test_sets_create import fetch as fetch_args
from test_sets_drafts import BUILTIN, arrange
from test_sets_models import ANSWERS, METRICS, fetch, raw

from ai_geo_audit.sets import describe, publication, writes

#: «Входящий клиент» активен (2, 1) после архивной 1; `with-draft` — и черновик (3, 0).
TWO = (
    (1, "archived", 0, ["91"]),
    (2, "active", 1, ["91", "92", "visibility_score:metric", "answer_mention:answer"]),
)
OWN = {"two": TWO, "with-draft": (*TWO, (3, "draft", 0, ["93"]))}
ARCHIVED, ALREADY = "в архиве", "уже в архиве"
HAS_DRAFT = "у набора есть черновик правки {} — опубликуйте или удалите его"
NOT_A_NUMBER = "знак правки — нужно точное число: номер активной версии — перечитайте набор"


async def given(setup: str) -> int:
    """Id набора случая: `two` и `with-draft` — свои, `missing` — 999, прочие — `arrange`."""
    if setup in OWN:
        return await raw_set(NAME, *OWN[setup])
    return 999 if setup == "missing" else (await arrange(setup))[0]


def archive(set_id: int, number: Any) -> Callable[[AsyncSession], Awaitable[writes.Outcome]]:
    return lambda session: publication.archive_set(session, set_id, expected_active=number)


async def test_a331_archive_set_by_the_number_of_the_active(committed: AsyncEngine) -> None:
    """A331: активна (2, 1) — `describe` активного: одна версия 2; знак 2 — «в архиве»: `describe` —
    последняя архивная 2 своим счётом, `codes_of` — её коды; повтор со знаком 1 — «уже в архиве» с
    версией 2, строки с `xmin` те же."""
    await insert_all(R1)
    set_id = await given("two")
    _, [_, v2] = await ids_of(NAME)
    active, _, _ = await call(committed, read(set_id))
    done = await call(committed, archive(set_id, 2))
    written = await snapshot()
    again = await call(committed, archive(set_id, 1))
    outcome = writes.Outcome(set_id, v2, 2, 1, ARCHIVED, True)
    same = outcome._replace(words=ALREADY, written=False)
    assert (done, again, await snapshot()) == ((outcome, False, 0), (same, False, 0), written)
    assert (active.status, [view.version_id for view in active.versions]) == ("активен", [v2])
    found, _, _ = await call(committed, read(set_id))
    view = describe.VersionView(v2, 2, 1, "archived", *DRAFT_WORDS.split("; "))
    [(revision,)] = await fetch("SELECT id FROM reference_revisions")
    in_archive = (found.status, found.versions, await codes(committed, v2, revision))
    assert in_archive == (ARCHIVED, (view,), ["91", "92", "visibility_score", "answer_mention"])


#: Набор случая, номер активной в знаке, отказ — или исход без записи словами и признаком.
STAYS: dict[str, tuple[str, Any, object]] = {
    "other-active": ("two", 1, "активна уже версия 2 — перечитайте набор"),
    "above-active": ("two", 3, "активна уже версия 2 — перечитайте набор"),
    "with-draft": ("with-draft", 2, HAS_DRAFT.format(3)),
    "with-draft-number-1": ("with-draft", 1, HAS_DRAFT.format(3)),
    "builtin": ("builtin", 1, BUILTIN),
    # набор в архиве — «уже» при любом номере; только черновик — отказ черновику (решение ведущей)
    "archived": ("archived", 1, (ALREADY, False)),
    "only-draft": ("only-draft", 1, HAS_DRAFT.format(1)),
    "missing": ("missing", 1, "набора с id 999 нет — перечитайте наборы"),
    # знак — точное число, текст про номер (решение ведущей): булево и нецелое равны номеру
    "sign-true": ("active", True, NOT_A_NUMBER),
    "sign-float": ("two", 2.0, NOT_A_NUMBER),
}


@pytest.mark.parametrize(("setup", "number", "end"), list(STAYS.values()), ids=list(STAYS))
async def test_a331_archive_set_refuses_or_writes_nothing(
    committed: AsyncEngine, setup: str, number: Any, end: object
) -> None:
    """A331: знак не активной, черновик (3, 0), встроенный, набор в архиве — отказ или «уже в
    архиве»; строки с `xmin` те же, сессия не в транзакции, замок снят."""
    await insert_all(R1)
    set_id = await given(setup)
    before = await snapshot()
    done, in_transaction, holders = await call(committed, archive(set_id, number))
    assert (said(done), in_transaction, holders, await snapshot()) == (end, False, 0, before)


async def test_a331_describe_shows_the_top_archived_number(committed: AsyncEngine) -> None:
    """A331 (сверх строки; выжившие порчи `describe` — `order_by`, `archived[-1:]`, слова статуса):
    архивные версии вставлены не по номерам — 2, 3, 1 — «в архиве», одна версия — 3; `archive_set`
    — «уже в архиве» с той же версией 3."""
    await insert_all(R1)
    versions = ((2, "archived", 1, ["91"]), (3, "archived", 2, ["91", "93"]))
    set_id = await raw_set(NAME, *versions, (1, "archived", 0, ["92"]))
    _, [_, v3, _] = await ids_of(NAME)
    found, _, _ = await call(committed, read(set_id))
    shown = [(view.version_id, view.number, view.saves, view.checks) for view in found.versions]
    done, _, _ = await call(committed, archive(set_id, 1))
    already = writes.Outcome(set_id, v3, 3, 2, ALREADY, False)
    assert (found.status, shown, done) == (ARCHIVED, [(v3, 3, 2, "проверок 2 из 6")], already)


COPY, OTHER, ALL_CHECKS = "Входящий клиент — копия", "Повторный клиент", "Все проверки"
ROW = (
    "SELECT s.kind, s.description, v.number, v.saves, v.status, v.platform_models"
    " FROM check_sets s JOIN check_set_versions v ON v.set_id = s.id WHERE s.id = $1"
)
ITEMS = "SELECT code, kind FROM check_set_items WHERE version_id = $1"
#: Версия 1 «Входящего клиента» — проверка, метрика и проверка выдачи («код:вид» `raw_set`).
SOURCE = ["91", "visibility_score:metric", "answer_mention:answer"]
V1_ITEMS = sorted(tuple(f"{code}:check".split(":")[:2]) for code in SOURCE)
KINDS = {"check": SIX, "metric": [m[0] for m in METRICS], "answer": [a[0] for a in ANSWERS]}
ALL_ITEMS = sorted((code, kind) for kind, codes in KINDS.items() for code in codes)


async def sources() -> dict[Any, int]:
    """Id версий: `v1` — «Входящий клиент» в архиве, описание OLD, версия 1 `lite`; `draft` —
    черновик (1, 0) «Повторного клиента»; `builtin` — версия встроенного; 999 — версии нет."""
    await raw_set(NAME, (1, "draft", 0, SOURCE), description=OLD)
    await raw_set(OTHER, (1, "draft", 0, ["92"]))
    (_, [v1]), (_, [draft]), (_, [builtin]) = [await ids_of(n) for n in (NAME, OTHER, ALL_CHECKS)]
    lite = f"UPDATE check_set_versions SET platform_models = 'lite' WHERE id = {v1}"
    await raw(lite, *(step.replace("$1", str(v1)) for step in (PUBLISH, ARCHIVE)))
    return {
        "v1": v1,
        "v1-bare": v1,
        "draft": draft,
        "builtin": builtin,
        "builtin-bare": builtin,
        "builtin-r2": builtin,
        999: 999,
    }


def copy_of(version_id: int, name: str) -> Callable[[AsyncSession], Awaitable[writes.Outcome]]:
    """`copy_set` — модулем при вызове: нет модуля — краснеет тест, а не сбор файла (L199)."""
    from ai_geo_audit.sets import copies

    return lambda session: copies.copy_set(session, version_id, name=name)


#: Источник, имя копии, строка копии `ROW` и её состав.
COPIES: dict[str, tuple[str, str, tuple[Any, ...], list[Any]]] = {
    "archived-v1": ("v1", COPY, ("custom", OLD, 1, 0, "draft", "lite"), V1_ITEMS),
    # своя версия — без справочника: состав не сверяется (спека, «Проверки состава»)
    "own-without-reference": ("v1-bare", COPY, ("custom", OLD, 1, 0, "draft", "lite"), V1_ITEMS),
    "builtin-revision-2": (
        "builtin-r2",
        f"{ALL_CHECKS} — копия",
        ("custom", "", 1, 0, "draft", "base"),
        ALL_ITEMS,
    ),
    "builtin": (
        "builtin",
        f"{ALL_CHECKS} — копия",
        ("custom", "", 1, 0, "draft", "base"),
        ALL_ITEMS,
    ),
}


@pytest.mark.parametrize(("source", "name", "row", "items"), list(COPIES.values()), ids=[*COPIES])
async def test_a333_copy_set_starts_draft_1_of_a_published_version(
    committed: AsyncEngine, source: str, name: str, row: tuple[Any, ...], items: list[Any]
) -> None:
    """A333: архивная версия 1 — «скопирован: черновик 1», черновик (1, 0) с её составом, моделями
    и описанием источника, и без справочника; встроенный при редакции 1 — 6 + 11 + 7 строк, и при
    одной редакции с номером 2 и id 41 (сдвиг последовательности) — редакция по id, не по номеру."""
    if source.endswith("-r2"):
        await fetch_args("SELECT setval(pg_get_serial_sequence('reference_revisions', 'id'), 40)")
    if not str(source).endswith("-bare"):
        await insert_all([{"rows": SAMPLE, "number": 2}] if source.endswith("-r2") else R1)
    ids = await sources()
    done = await call(committed, copy_of(ids[source], name))
    set_id, [version_id] = await ids_of(name)
    outcome = writes.Outcome(set_id, version_id, 1, 0, "скопирован: черновик 1", True)
    found = (done, await fetch_args(ROW, set_id), sorted(await fetch_args(ITEMS, version_id)))
    assert found == ((outcome, False, 0), [row], items)
    if source.endswith("-r2"):
        assert await fetch_args("SELECT id, number FROM reference_revisions") == [(41, 2)]


UNPUBLISHED = "копируется опубликованная версия — опубликуйте черновик или возьмите активную версию"
#: Имя в вызове, источник, отказ; занятое — без учёта регистра и пробелов по краям.
COPY_REFUSED: dict[str, tuple[str, Any, str]] = {
    "name-taken": (" входящий КЛИЕНТ ", "v1", "имя занято: Входящий клиент — выберите другое имя"),
    "draft": (COPY, "draft", UNPUBLISHED),
    "no-version": (COPY, 999, "версии набора с id 999 нет — перечитайте наборы"),
    "name-201": (
        "и" * 201,
        "v1",
        "имя набора — от 1 до 200 знаков без пробелов по краям — поправьте имя",
    ),
    # копия встроенного без справочника — снимок `codes_of` не из чего (сверх строки)
    "builtin-without-reference": (COPY, "builtin-bare", NOT_LOADED),
}


@pytest.mark.parametrize(
    ("name", "source", "end"), list(COPY_REFUSED.values()), ids=list(COPY_REFUSED)
)
async def test_a333_copy_refusals(committed: AsyncEngine, name: str, source: Any, end: str) -> None:
    """A333: занятое имя, имя длиннее 200, копия черновика, версии с id 999 нет — отказ словами;
    строки с `xmin` те же, сессия не в транзакции, замок снят."""
    if not str(source).endswith("-bare"):
        await insert_all(R1)
    ids = await sources()
    before = await snapshot()
    done = await call(committed, copy_of(ids[source], name))
    assert (done, await snapshot()) == ((end, False, 0), before)


async def test_a333_the_copy_reads_its_source_from_the_base(committed: AsyncEngine) -> None:
    """A333 (сверх строки): вызывающий держит набор-источник (`hold`), другая сессия правит описание
    — у копии описание из базы, а не удержанное."""
    await insert_all(R1)
    ids = await sources()
    set_id, _ = await ids_of(NAME)
    async with AsyncSession(committed, expire_on_commit=False) as session:
        held = await hold(session, set_id)
        await fetch_args("UPDATE check_sets SET description = 'новое' WHERE id = $1", set_id)
        done = await copy_of(ids["v1"], COPY)(session)
    copy_id, _ = await ids_of(COPY)
    stored = await fetch_args("SELECT description FROM check_sets WHERE id = $1", copy_id)
    assert (done.words, len(held), stored) == ("скопирован: черновик 1", 2, [("новое",)])
