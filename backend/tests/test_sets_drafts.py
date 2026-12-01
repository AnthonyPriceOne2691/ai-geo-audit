"""Черновик и публикация набора (A325–A329, A332, A336; A331 — набор в архиве и встроенный, без
`archive_set`) — каждый вызов из своей сессии вне транзакции, на настоящих фиксациях; справочник —
`insert_all`, наборы — сырые вставки (`raw_set`). Тексты — литералами спеки (L36)."""

# РЕШЕНО 1: исход «без записи» и «черновик N удалён» — с версией, что назвал знак (id, номер,
#   `saves` до вызова) — решение ведущей 2026-11-30 после черновика (контракт среза 2).
# РЕШЕНО 2: текст отказа булеву и нецелому знаку — слово ведущей 2026-11-30 (образец Ч2.1б
#   «<что> — нужно точное число»). РЕШЕНО 3: архив судится раньше знака — строка A331: знак
#   (v2, 1) архивной версии — «набор в архиве», а не «черновика нет»; набор в архиве — активной
#   нет, архивные есть, черновик ни при чём (контракт).
# Сверх строк (L53): соседи A329 с моделями, A332 — `save_draft` знаком удалённого и повтор,
# A328 — знак из базы, а не из карты сессии (`hold`, приёмка среза 1); модели не названы — прежние
# не по умолчанию; проверки состава у `save_draft` и `publish`; сырой черновик набора в архиве.

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, cast

import pytest
from reference_sample import insert_all
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_sets_create import (
    DRAFTS,
    NAME,
    R1,
    call,
    fetch,
    hold,
    ids_of,
    raw_set,
    read,
    said,
    snapshot,
)
from test_sets_models import raw

from ai_geo_audit.sets import describe, drafts, publication, service, writes

Work = Callable[[AsyncSession], Awaitable[writes.Outcome]]
Sign = Any
Signer = Callable[[dict[int, int]], Sign]
#: Версии «Входящего клиента» по случаю: номер, статус, сохранений, коды проверок.
SETS: dict[str, tuple[tuple[int, str, int, list[str]], ...]] = {
    "draft": ((1, "active", 0, ["92"]), (2, "draft", 1, ["91", "92"])),
    "active": ((1, "active", 0, ["91", "92"]),),
    "only-draft": ((1, "draft", 0, ["91"]),),
    "archived": ((1, "archived", 0, ["91"]), (2, "archived", 1, ["91", "92"])),
    # сырой черновик у набора в архиве: функциями так не бывает (`archive_set` с черновиком — отказ)
    "archived-draft": ((1, "archived", 0, ["91"]), (2, "draft", 0, ["92"])),
    # черновик с кодом `95` сырой вставкой: его нет в редакции 1
    "stranger": ((1, "active", 0, ["92"]), (2, "draft", 1, ["91", "95"])),
    "strangers": ((1, "active", 0, ["92"]), (2, "draft", 1, ["99", "98", "97", "96", "95"])),
    # модели черновика — `lite` (сырой правкой в `arrange`), активной — `base`
    "draft-lite": ((1, "active", 0, ["92"]), (2, "draft", 1, ["91", "92"])),
}
#: «Черновик 2 удалён, другой завёл новый черновик 2»: номер и `saves` те же, id другой; состав —
#: копией строк версии 1 (`92`), не `91` вызова: исход не держится за порядок проверок.
REBORN = (
    "DELETE FROM check_set_items WHERE version_id = {v2}",
    "DELETE FROM check_set_versions WHERE id = {v2}",
    "INSERT INTO check_set_versions (set_id, number, status, saves) VALUES ({s}, 2, 'draft', 1)",
    "INSERT INTO check_set_items SELECT n.id, i.code, i.kind FROM check_set_items i"
    " JOIN check_set_versions n ON n.set_id = {s} AND n.number = 2 WHERE i.version_id = {v1}",
)
SAVED = "сохранён: черновик {}, сохранений {}"
PUBLISHED = "опубликован: версия {}"
ALREADY = "уже опубликован: версия {}"
UNCHANGED = "ничего не меняется"
CHANGED = "черновик изменён после того, как вы его видели — перечитайте набор"
OTHER_DRAFT = "есть черновик правки {} — перечитайте набор"
NO_DRAFT = "черновика нет — перечитайте набор"
NOT_A_SIGN = "знак правки — нужно точное число: id версии и сохранений — перечитайте набор"
IN_ARCHIVE = "набор в архиве — сделайте копию"
STRANGER = "кода {} нет ни в справочнике (редакция 1), ни в каталогах — уберите его из состава"
BUILTIN = "встроенный набор не правится и не уходит в архив — сделайте копию"
FAILED = "сбой записи: RuntimeError — наборы не тронуты, повторите"
BASE, LITE = "модели платформ — базовый", "модели платформ — с экономией"
#: `describe` набора с одной активной версией 1 из одной проверки.
LONE = ("активен", [(1, "проверок 1 из 6", BASE)])
#: A327: версия 1 без статуса и `archived_at` (строки состава — третья часть `snapshot`); даты.
V1 = "SELECT id, set_id, number, saves, platform_models, created_at, published_at FROM"
V1 += " check_set_versions WHERE id = $1"
TIMES = "SELECT status, saves, published_at, archived_at FROM check_set_versions"
TIMES += " WHERE set_id = $1 ORDER BY number"
STATUS = text("SELECT status FROM check_set_versions WHERE id = :id")


async def arrange(setup: str, name: str = NAME) -> tuple[int, dict[int, int]]:
    """Набор случая (`builtin` — встроенный) и id его версий по номеру; 3 — id, которого у набора
    нет. `reborn` — набор `draft`, затем черновик 2 заведён заново: id — прежние."""
    if setup != "builtin":
        await raw_set(name, *SETS.get(setup, SETS["draft"]))
    set_id, versions = await ids_of("Все проверки" if setup == "builtin" else name)
    v = dict(enumerate(versions, 1)) | {3: 999}
    if setup == "reborn":
        await raw(*(step.format(s=set_id, v1=v[1], v2=v[2]) for step in REBORN))
    if setup == "draft-lite":
        await raw(f"UPDATE check_set_versions SET platform_models = 'lite' WHERE id = {v[2]}")
    return set_id, v


#: Функции записи по имени — ссылкой, что раскрывается при вызове: нет функции — краснеет тест, а не
#: сбор файла; гейт мёртвого кода видит вызов по имени.
OPS: dict[str, Callable[[], Callable[..., Awaitable[writes.Outcome]]]] = {
    "save_draft": lambda: drafts.save_draft,
    "discard_draft": lambda: drafts.discard_draft,
    "publish": lambda: publication.publish,
}


def act(op: str, set_id: int, expected: Sign, **kw: Any) -> Work:
    """Функция записи `op` набора `set_id` со знаком `expected`; `save_draft` без `codes` — `91`."""
    kw = {"codes": ["91"]} | kw if op == "save_draft" else kw
    return lambda session: OPS[op]()(session, set_id, expected=expected, **kw)


def version(number: int, saves: int, status: str, models: str, *codes: str) -> tuple[Any, ...]:
    """Строка `DRAFTS` версии «Входящего клиента»: коды — проверки."""
    return (NAME, "", number, saves, status, models, [f"{code} check" for code in codes])


async def seen(engine: AsyncEngine, set_id: int) -> tuple[str, list[tuple[int, str, str]]]:
    """`describe` коротко: статус набора и версии — номер, счёт проверок, модели словами."""
    found = cast(describe.Description, (await call(engine, read(set_id)))[0])
    return found.status, [(view.number, view.checks, view.models) for view in found.versions]


async def test_a325_publish_and_the_repeat(committed: AsyncEngine) -> None:
    """A325: черновик (1, 0), `publish(expected=(v1, 0))` — «опубликован: версия 1», «активен»;
    повтор (знак списком) — «уже опубликован: версия 1», строки с `xmin` те же."""
    await insert_all(R1)
    set_id, v = await arrange("only-draft")
    first = await call(committed, act("publish", set_id, (v[1], 0)))
    written = await snapshot()
    again = await call(committed, act("publish", set_id, [v[1], 0]))  # знак списком — пара
    done = writes.Outcome(set_id, v[1], 1, 0, PUBLISHED.format(1), True)
    same = done._replace(words=ALREADY.format(1), written=False)
    assert (first, again, await snapshot()) == ((done, False, 0), (same, False, 0), written)
    found = (await fetch(DRAFTS), await seen(committed, set_id))
    assert found == ([version(1, 0, "active", "base", "91")], LONE)


async def test_a326_save_draft_starts_and_replaces_draft_2(committed: AsyncEngine) -> None:
    """A326: у активной (1, 0) `save_draft` заводит черновик (2, 0) — три проверки, модели
    активной; второй со знаком (v2, 0) — (2, 1): `91`, `93`, `lite`; модели словами у обеих."""
    await insert_all(R1)
    set_id, v = await arrange("active")
    first = await call(committed, act("save_draft", set_id, (v[1], 0), codes=["91", "92", "93"]))
    (_, [_, v2]), middle = await ids_of(NAME), await seen(committed, set_id)
    lite = act("save_draft", set_id, (v2, 0), codes=["91", "93"], platform_models="lite")
    second = await call(committed, lite)
    done = writes.Outcome(set_id, v2, 2, 0, SAVED.format(2, 0), True)
    replaced = done._replace(saves=1, words=SAVED.format(2, 1))
    assert (first, second) == ((done, False, 0), (replaced, False, 0))
    one, status = version(1, 0, "active", "base", "91", "92"), "активен, есть черновик правки 2"
    assert middle == (status, [(1, "проверок 2 из 6", BASE), (2, "проверок 3 из 6", BASE)])
    assert (await fetch(DRAFTS), await seen(committed, set_id)) == (
        [one, version(2, 1, "draft", "lite", "91", "93")],
        (status, [(1, "проверок 2 из 6", BASE), (2, "проверок 2 из 6", LITE)]),
    )


async def test_a327_publish_archives_version_1_at_once(committed: AsyncEngine) -> None:
    """A327: `publish(expected=(v2, 1))` — версия 2 `active` с `saves` 1, версия 1 `archived`; её
    `archived_at` — `published_at` версии 2, время — UTC; снимок версии 1 и строки состава — как
    до неё; повтор — «уже опубликован» с версией знака (2, 1)."""
    await insert_all(R1)
    set_id, v = await arrange("draft")
    before = (await fetch(V1, v[1]), (await snapshot())[2])
    done, _, _ = await call(committed, act("publish", set_id, (v[2], 1)))
    again, _, _ = await call(committed, act("publish", set_id, (v[2], 1)))
    (old, _, _, archived_at), (new, saves, published_at, none) = await fetch(TIMES, set_id)
    assert done == writes.Outcome(set_id, v[2], 2, 1, PUBLISHED.format(2), True)
    assert (again, published_at.utcoffset()) == (
        done._replace(words=ALREADY.format(2), written=False),
        timedelta(0),
    )
    assert (old, new, saves, none, archived_at) == ("archived", "active", 1, None, published_at)
    assert (await fetch(V1, v[1]), (await snapshot())[2]) == before


#: Набор, функция, знак по id версий (3 — id, которого у набора нет), отказ.
REFUSED: dict[str, tuple[str, str, Signer, str]] = {
    "save-v2-0": ("draft", "save_draft", lambda v: (v[2], 0), CHANGED),
    "publish-v2-0": ("draft", "publish", lambda v: (v[2], 0), CHANGED),
    "publish-v3-0": ("draft", "publish", lambda v: (v[3], 0), OTHER_DRAFT.format(2)),
    "save-v1-0": ("draft", "save_draft", lambda v: (v[1], 0), OTHER_DRAFT.format(2)),
    # старый знак нового черновика 2: номер и `saves` те же, id другой
    "reborn-publish-v2-1": ("reborn", "publish", lambda v: (v[2], 1), OTHER_DRAFT.format(2)),
    "reborn-save-v2-1": ("reborn", "save_draft", lambda v: (v[2], 1), OTHER_DRAFT.format(2)),
    # булево и нецелое числом равны верному знаку (v2, 1): отказ — только по типу (L131, L182)
    "publish-saves-true": ("draft", "publish", lambda v: (v[2], True), NOT_A_SIGN),
    "save-saves-true": ("draft", "save_draft", lambda v: (v[2], True), NOT_A_SIGN),
    "publish-id-float": ("draft", "publish", lambda v: (float(v[2]), 1), NOT_A_SIGN),
    "save-saves-float": ("draft", "save_draft", lambda v: (v[2], 1.0), NOT_A_SIGN),
    # не пара — тот же отказ, а не «сбой записи: TypeError» (сверх строки)
    "discard-one-number": ("draft", "discard_draft", lambda v: v[2], NOT_A_SIGN),
    "discard-triple": ("draft", "discard_draft", lambda v: (v[2], 1, 0), NOT_A_SIGN),
    # A331: набор в архиве и встроенный (`archive_set` — срез 3)
    "archived-save": ("archived", "save_draft", lambda v: (v[2], 1), IN_ARCHIVE),
    "archived-publish-v3-0": ("archived", "publish", lambda v: (v[3], 0), NO_DRAFT),
    "archived-draft-save": ("archived-draft", "save_draft", lambda v: (v[2], 0), IN_ARCHIVE),
    # проверки состава у `publish` — сверка черновика с активной редакцией (контракт)
    "publish-stranger": ("stranger", "publish", lambda v: (v[2], 1), STRANGER.format("95")),
    # черновика нет, знак не активной: `saves` другие (v1, 1) и id чужой при тех же `saves` (v3, 0)
    "active-save-v1-1": ("active", "save_draft", lambda v: (v[1], 1), NO_DRAFT),
    "active-publish-v1-1": ("active", "publish", lambda v: (v[1], 1), NO_DRAFT),
    "active-save-v3-0": ("active", "save_draft", lambda v: (v[3], 0), NO_DRAFT),
    "active-publish-v3-0": ("active", "publish", lambda v: (v[3], 0), NO_DRAFT),
    # знак активной при черновике и чужой знак у удаления, в том числе ABA
    "publish-v1-0": ("draft", "publish", lambda v: (v[1], 0), OTHER_DRAFT.format(2)),
    "discard-v1-0": ("draft", "discard_draft", lambda v: (v[1], 0), OTHER_DRAFT.format(2)),
    "reborn-discard-v2-1": ("reborn", "discard_draft", lambda v: (v[2], 1), OTHER_DRAFT.format(2)),
    # чужие коды — по порядку кода, а не множества: пять, чтобы порядок множества не совпал
    "publish-strangers": (
        "strangers",
        "publish",
        lambda v: (v[2], 1),
        "\n".join(STRANGER.format(code) for code in ("95", "96", "97", "98", "99")),
    ),
    "builtin-save": ("builtin", "save_draft", lambda v: (v[1], 0), BUILTIN),
    "builtin-discard": ("builtin", "discard_draft", lambda v: (v[1], 0), BUILTIN),
    "builtin-publish": ("builtin", "publish", lambda v: (v[1], 0), BUILTIN),
}


@pytest.mark.parametrize(("setup", "op", "sign", "said"), list(REFUSED.values()), ids=list(REFUSED))
async def test_a328_a_stale_or_foreign_sign_is_refused(
    committed: AsyncEngine, setup: str, op: str, sign: Signer, said: str
) -> None:
    """A328, A331: знак с другими `saves`, чужой id, нецелый знак, набор в архиве, встроенный —
    отказ словами; строки с `xmin` те же, сессия не в транзакции, замок снят."""
    await insert_all(R1)
    set_id, v = await arrange(setup)
    before = await snapshot()
    done = await call(committed, act(op, set_id, sign(v)))
    assert (done, await snapshot()) == ((said, False, 0), before)


async def test_a328_the_sign_is_read_from_the_base(committed: AsyncEngine) -> None:
    """A328 (сверх строк, по приёмке среза 1): вызывающий держит черновик (2, 1) (`hold`), другая
    сессия сырой правкой ставит `saves` 2 — (v2, 1) — «черновик изменён…», (v2, 2) — пишет."""
    await insert_all(R1)
    found: list[object] = []
    for saves, name in ((1, NAME), (2, "Повторный клиент")):
        set_id, v = await arrange("draft", name)
        async with AsyncSession(committed, expire_on_commit=False) as session:
            held = await hold(session, set_id)
            await fetch("UPDATE check_set_versions SET saves = 2 WHERE id = $1", v[2])
            try:
                found.append(await act("save_draft", set_id, (v[2], saves))(session))
            except service.SetRefusedError as refused:
                found.append(str(refused))
            found.append(len(held))
    # исход второго — набора «Повторный клиент», последнего в цикле
    saved = writes.Outcome(set_id, v[2], 2, 3, SAVED.format(2, 3), True)
    assert found == [CHANGED, 3, saved, 3]


#: Набор, модели вызова (None — не названы), исход: номер, `saves`, слова, записано. Знак — у
#: черновика (2, 1), без черновика — активной (1, 0); состав `92`, `91` — тот же множеством.
SAME: dict[str, tuple[str, str | None, tuple[int, int, str, bool]]] = {
    "draft": ("draft", "base", (2, 1, UNCHANGED, False)),
    "draft-models-kept": ("draft", None, (2, 1, UNCHANGED, False)),
    # модели не названы — черновика `lite`, а не активной `base`: то же — без записи
    "draft-lite-kept": ("draft-lite", None, (2, 1, UNCHANGED, False)),
    "no-draft": ("active", "base", (1, 0, UNCHANGED, False)),
    # годные соседи (L53): тот же состав, другие модели — запись; без черновика и без моделей — A326
    "draft-lite": ("draft", "lite", (2, 2, SAVED.format(2, 2), True)),
    "no-draft-lite": ("active", "lite", (2, 0, SAVED.format(2, 0), True)),
}


@pytest.mark.parametrize(("setup", "models", "end"), list(SAME.values()), ids=list(SAME))
async def test_a329_the_same_save_writes_nothing(
    committed: AsyncEngine, setup: str, models: str | None, end: tuple[int, int, str, bool]
) -> None:
    """A329: тот же состав в другом порядке и те же модели — у черновика и у набора без черновика
    со знаком активной — «ничего не меняется», строки те же; другие модели — запись."""
    await insert_all(R1)
    set_id, v = await arrange(setup)
    before, sign = await snapshot(), (v[2], 1) if setup.startswith("draft") else (v[1], 0)
    kw = {} if models is None else {"platform_models": models}
    done = await call(committed, act("save_draft", set_id, sign, codes=["92", "91"], **kw))
    (_, versions), (number, saves, words, written) = await ids_of(NAME), end
    expected = writes.Outcome(set_id, versions[number - 1], number, saves, words, written)
    assert (done, await snapshot() == before) == ((expected, False, 0), not written)


#: Проверки состава и моделей у `save_draft` — те же тексты, что у `create_set` (спека, «Проверки
#: состава»; A324): знак верный (v2, 1), ломается одно; без проверки каждый случай записал бы.
COMPOSITION: dict[str, tuple[dict[str, Any], str]] = {
    "code-77": ({"codes": ["91", "77"]}, STRANGER.format("77")),
    "91-twice": ({"codes": ["91", "92", "91"]}, "код 91 дважды — оставьте один"),
    "no-codes": (
        {"codes": []},
        "в наборе нет ни одного кода — отметьте хотя бы одну проверку или метрику",
    ),
    "models-cheap": (
        {"platform_models": "cheap"},
        "модели платформ — base или lite, а не cheap — выберите base или lite",
    ),
}


@pytest.mark.parametrize(("changes", "refusal"), list(COMPOSITION.values()), ids=list(COMPOSITION))
async def test_a324_save_draft_checks_the_composition_as_create_set_does(
    committed: AsyncEngine, changes: dict[str, Any], refusal: str
) -> None:
    """A324 (сверх строк, L53): проверки состава при `save_draft` — чужой код, повтор, пустой
    состав, модели вне двух — отказ словами `create_set`; строки с `xmin` те же, сессия не в
    транзакции."""
    await insert_all(R1)
    set_id, v = await arrange("draft")
    before = await snapshot()
    done = await call(committed, act("save_draft", set_id, (v[2], 1), **changes))
    assert (done, await snapshot()) == ((refusal, False, 0), before)


async def test_a326_models_not_named_stay_as_they_were(committed: AsyncEngine) -> None:
    """A326 (сверх строки, L53): модели не названы — прежние: черновика, а без него — активной
    (спека, «Операции»). У строки A326 модели активной — `base`, умолчание: подмену умолчанием она
    не видит. Черновик `lite` (1, 0): сохранение — (1, 1) `lite`; публикация; сохранение знаком
    активной — черновик (2, 0) `lite`; тот же состав без моделей — «ничего не меняется»."""
    await insert_all(R1)
    set_id, v = await arrange("only-draft")
    await raw(f"UPDATE check_set_versions SET platform_models = 'lite' WHERE id = {v[1]}")
    steps = (
        act("save_draft", set_id, (v[1], 0), codes=["91", "93"]),
        act("publish", set_id, (v[1], 1)),
        act("save_draft", set_id, (v[1], 1), codes=["91"]),
    )
    done = [said((await call(committed, work))[0]) for work in steps]
    _, [_, v2] = await ids_of(NAME)
    again, _, _ = await call(committed, act("save_draft", set_id, (v2, 0), codes=["91"]))
    words = [(SAVED.format(1, 1), True), (PUBLISHED.format(1), True), (SAVED.format(2, 0), True)]
    assert (done, said(again)) == (words, (UNCHANGED, False))
    rows = [version(1, 1, "active", "lite", "91", "93"), version(2, 0, "draft", "lite", "91")]
    assert await fetch(DRAFTS) == rows


async def test_a332_discard_draft_and_a_never_published_set(committed: AsyncEngine) -> None:
    """A332: (v2, 0) — «черновик изменён…»; (v2, 1) — «черновик 2 удалён», «активен»; повтор и
    `save_draft` — «черновика нет…». Только черновик — «набор удалён целиком»: `describe` и повтор —
    «набора с id N нет…», строки набора нет."""
    await insert_all(R1)
    (set_id, v), (lone, w) = await arrange("draft"), await arrange("only-draft", "Повторный клиент")
    before = await snapshot()
    stale = await call(committed, act("discard_draft", set_id, (v[2], 0)))
    assert (stale, await snapshot()) == ((CHANGED, False, 0), before)
    ops = ("discard_draft", "discard_draft", "save_draft")
    done = [await call(committed, act(op, set_id, (v[2], 1))) for op in ops]
    deleted = writes.Outcome(set_id, v[2], 2, 1, "черновик 2 удалён", True)
    assert done == [(deleted, False, 0), (NO_DRAFT, False, 0), (NO_DRAFT, False, 0)]
    discard = act("discard_draft", lone, (w[1], 0))
    whole = [await call(committed, work) for work in (discard, read(lone), discard)]
    gone = (f"набора с id {lone} нет — перечитайте наборы", False, 0)
    removed = (writes.Outcome(None, None, None, None, "набор удалён целиком", True), False, 0)
    left = await fetch("SELECT id FROM check_sets WHERE id = $1", lone)
    assert (whole, left) == ([removed, gone, gone], [])
    found = (await fetch(DRAFTS), await seen(committed, set_id))
    assert found == ([version(1, 0, "active", "base", "92")], LONE)


async def test_a336_a_failed_activation_rolls_back(
    committed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A336: активация черновика падает после архива версии 1 (подмена `_activate`) — «сбой
    записи…», откат: строки те же, сессия не в транзакции; следующий `publish` — версия 2."""
    await insert_all(R1)
    set_id, v = await arrange("draft")
    before, publish = await snapshot(), act("publish", set_id, (v[2], 1))
    archived: list[tuple[int, str]] = []

    async def activation_fails(session: AsyncSession, version_id: int) -> None:
        archived.append((version_id, await session.scalar(STATUS, {"id": v[1]})))
        raise RuntimeError("подмена: сбой активации")

    async with AsyncSession(committed, expire_on_commit=False) as session:
        with monkeypatch.context() as patch, pytest.raises(service.WriteFailedError) as failed:
            patch.setattr(publication, "_activate", activation_fails)
            await publish(session)
        found = (str(failed.value), session.in_transaction(), archived)
    assert (found, await snapshot()) == ((FAILED, False, [(v[2], "archived")]), before)
    done, _, _ = await call(committed, publish)
    assert done == writes.Outcome(set_id, v[2], 2, 1, PUBLISHED.format(2), True)
