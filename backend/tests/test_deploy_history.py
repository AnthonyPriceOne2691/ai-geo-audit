"""Скрипт выката, история выкатов `deploy.py up` (Ч1.6в-2б, срез 1): A420 — строка «выкат» в конце
удачного `up`; A421 — «отказ» и «обрыв» после первого изменения, прежний выкат во всех отказах;
A422 — строгое чтение истории первым шагом; A187, строки 4–5 — команда вернуть дерево на прежний
SHA; A190, вторая строка — строка истории «отказ». Машина — подставной исполнитель с записями
пробы (`deploy_records`); без Docker и без сети."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import server_values, tool
from test_deploy_raise import FIRST, copies, listed, stack_ctx
from test_deploy_stack import LIST_ROLES, LOOK
from test_deploy_up import (
    BACKEND,
    END,
    GOOD,
    NO_PREVIOUS,
    PINNED,
    TAGGED,
    UNTOUCHED,
    WEB,
    rows,
    up,
)

#: Прежний выкат в истории — SHA и образы по дайджесту, вида строк «пишет выкат».
OLD = "e5f6" * 10
OLD_IMAGES = {
    "backend": "ghcr.io/example-owner/ai-geo-audit-backend@sha256:" + "11" * 32,
    "web": "ghcr.io/example-owner/ai-geo-audit-web@sha256:" + "22" * 32,
}
PREVIOUS = f"прежний выкат — {OLD[:12]}; вернуть дерево — git checkout --detach {OLD}"
UNKNOWN = "прежний выкат — неизвестен: история не прочитана"
TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
#: Отказ разового migrate с копией (A190, вторая строка): что сделано и строка отказа.
DONE = LIST_ROLES.split("; ")
WHY = f"разовый migrate: код 1 — api не пересоздан, копия на месте; {LOOK}"


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return stack_ctx(tmp_path, monkeypatch)


def history(ctx: Any) -> Path:
    return ctx.paths.backups / "history.jsonl"


def canon(record: dict[str, Any]) -> str:
    """Каноническая запись строки истории (спека, In scope): JSON с этими параметрами и `\\n`."""
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def deployed(sha: str = OLD, copy: str | None = None) -> dict[str, Any]:
    return {
        "time": "2026-12-01T10:00:00Z",
        "outcome": "выкат",
        "sha": sha,
        "backend": OLD_IMAGES["backend"],
        "web": OLD_IMAGES["web"],
        "copy": copy,
        "revision": "0003",
    }


def refused(sha: str = OLD, outcome: str = "отказ") -> dict[str, Any]:
    return {
        "time": "2026-12-01T11:00:00Z",
        "outcome": outcome,
        "sha": sha,
        "done": ["строки образов в файле сервера"],
        "why": "разовый migrate: код 1",
    }


def seed(ctx: Any, *records: dict[str, Any], raw: bytes | None = None, mode: int = 0o600) -> bytes:
    """История до `up`: канонические строки записей или сырые байты; корень копий — 700."""
    ctx.paths.backups.mkdir(mode=0o700, exist_ok=True)
    data = raw if raw is not None else "".join(canon(r) for r in records).encode()
    history(ctx).write_bytes(data)
    history(ctx).chmod(mode)
    return data


def lines(ctx: Any) -> list[dict[str, Any]]:
    """Строки истории после `up`: каждая — каноническая запись своих полей."""
    text = history(ctx).read_text(encoding="utf-8") if history(ctx).is_file() else ""
    parsed = [json.loads(row) for row in text.splitlines()]
    assert text == "".join(canon(row) for row in parsed)
    return parsed


#: Сбой записи истории и его вид в выводе: ошибка ОС — только имя (текст несёт путь), свой отказ —
#: его словами.
WRITE_FAILURES = [
    pytest.param(PermissionError(13, "отказ ОС (выдумано)"), "PermissionError", id="os"),
    pytest.param(
        tool.RefusedError("корень копий — не каталог (выдумано)"),
        "корень копий — не каталог (выдумано)",
        id="refused",
    ),
]


def failing_write(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    """Запись истории отказывает (`error`); прочие записи — как были."""
    real = tool.Files.write

    def write(self: Any, path: Path, data: bytes, *, mode: int = 0o600) -> None:
        if Path(path).name == "history.jsonl":
            raise error
        real(self, path, data, mode=mode)

    monkeypatch.setattr(tool.Files, "write", write)


def test_a420_deploy_line_written_last_in_the_canonical_form(ctx: Any) -> None:
    """A420: удачный `up` последним шагом пишет строку «выкат» — время UTC, SHA, строки образов, как
    в файле сервера, каталог копии на момент выката; файл 600, вывод — прежний."""
    code, log = up(ctx, *GOOD)
    assert code == 0
    found_rows = lines(ctx)
    assert len(found_rows) == 1
    row = found_rows[0]
    assert TIME_RE.fullmatch(row.pop("time"))
    names = listed(copies(ctx))
    assert row == {
        "outcome": "выкат",
        "sha": rec.SHA,
        "backend": PINNED["backend"],
        "web": PINNED["web"],
        "copy": names[0],
        "revision": "0003",
    }
    assert stat.S_IMODE(history(ctx).stat().st_mode) == 0o600
    assert rows(log)[-2:] == [END, "итог: ок"]


def test_a420_first_deploy_makes_the_backups_root_700_and_copy_null(ctx: Any) -> None:
    """A420, первый выкат на чистой машине: корня копий нет — запись истории заводит его с
    правами 700; копии нет — `copy` пусто (`null`)."""
    ctx.runner.become(rec.server_machine())
    ctx.runner.volumes = []
    assert not ctx.paths.backups.exists()
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert FIRST in rows(log)
    found_rows = lines(ctx)
    assert len(found_rows) == 1
    row = found_rows[0]
    assert row["copy"] is None and row["outcome"] == "выкат"
    assert stat.S_IMODE(ctx.paths.backups.stat().st_mode) == 0o700


def test_a420_prior_lines_kept_byte_for_byte(ctx: Any) -> None:
    """A420: прежние строки — побайтно, новая — в конце; строки всех трёх исходов скрипт читает
    обратно своим разбором — и «обрыв» (находка третьей 2026-12-02)."""
    broke = {**refused(outcome="обрыв"), "why": "обрыв"}
    before = seed(ctx, deployed(), refused(), broke)
    code, _log = up(ctx, *GOOD)
    assert code == 0
    after = history(ctx).read_bytes()
    assert after.startswith(before)
    assert [row["outcome"] for row in lines(ctx)] == ["выкат", "отказ", "обрыв", "выкат"]


@pytest.mark.parametrize(("error", "kind"), WRITE_FAILURES)
def test_a420_deploy_line_not_written_is_code_1_with_the_line_to_add(
    ctx: Any, monkeypatch: pytest.MonkeyPatch, error: BaseException, kind: str
) -> None:
    """A420: строка «выкат» не записалась — «история не записана — <вид ошибки>; дописать руками в
    конец <файла> строку: <строка>», код 1; «стек поднят» остаётся строкой выше; строки «отказ»
    вслед нет — выкат прошёл, не записана лишь его строка."""
    failing_write(monkeypatch, error)
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    end = found.index(END)
    last = found[-1]
    prefix = (
        f"итог: отказ — история не записана — {kind}; дописать руками в конец "
        f"{history(ctx)} строку: "
    )
    assert end < len(found) - 1 and last.startswith(prefix)
    row = json.loads(last.removeprefix(prefix))
    assert canon(row) == last.removeprefix(prefix) + "\n"
    assert row["outcome"] == "выкат" and row["sha"] == rec.SHA
    assert not history(ctx).exists()
    assert [r for r in found if r.startswith("история не записана")] == []


@pytest.mark.parametrize(
    ("answer", "code_said"),
    [
        pytest.param((1, "", rec.RUN_MIGRATE_FAILED), 1, id="password"),
        pytest.param(
            (255, rec.RUN_MIGRATE_UNKNOWN_OUT, rec.RUN_MIGRATE_UNKNOWN), 255, id="unknown-revision"
        ),
    ],
)
def test_a421_a190_refusal_after_changes_writes_the_refusal_line(
    ctx: Any, answer: Any, code_said: int
) -> None:
    """A190, вторая строка; A421: разовый migrate упал после изменений — строка истории «отказ»:
    что сделано и строка отказа, как в выводе. Причины — подписанная (пароль роли миграций) и
    живого сбоя (ревизия, которой нет в образе, — проба Б); текста ответа migrate в выводе нет."""
    ctx.runner.answers["run migrate"] = answer
    code, log = up(ctx, *GOOD)
    assert code == 1
    why = WHY.replace("код 1", f"код {code_said}")
    found_rows = lines(ctx)
    assert len(found_rows) == 1
    row = found_rows[0]
    assert TIME_RE.fullmatch(row.pop("time"))
    assert row == {"outcome": "отказ", "sha": rec.SHA, "done": DONE, "why": why}
    assert rows(log)[-1] == f"итог: отказ — {why}"
    assert "locate revision" not in log + ctx.out.getvalue()


def test_a421_interrupt_after_changes_writes_the_break_line(ctx: Any) -> None:
    """A421: Ctrl-C после изменений — строка истории «обрыв»: что сделано, `why` — «обрыв»."""
    seed(ctx, deployed())
    ctx.runner.answers["run migrate"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        up(ctx, *GOOD)
    said = rows(ctx.out.getvalue())
    assert said[-2:] == [PREVIOUS, f"обрыв после изменений: сделано — {LIST_ROLES}"]
    rows_after = lines(ctx)
    assert [row["outcome"] for row in rows_after] == ["выкат", "обрыв"]
    assert rows_after[-1]["done"] == DONE and rows_after[-1]["why"] == "обрыв"


@pytest.mark.parametrize(("error", "kind"), WRITE_FAILURES)
def test_a421_break_line_not_written_is_said_with_the_break(
    ctx: Any, monkeypatch: pytest.MonkeyPatch, error: BaseException, kind: str
) -> None:
    """A421: строка «обрыв» не записалась — строкой к обрыву «история не записана — <вид
    ошибки>», обрыв прежний: Ctrl-C наружу, прежний выкат и что сделано (находка третьей
    2026-12-02)."""
    before = seed(ctx, deployed())
    failing_write(monkeypatch, error)
    ctx.runner.answers["run migrate"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        up(ctx, *GOOD)
    said = rows(ctx.out.getvalue())
    assert said[-3:] == [
        f"история не записана — {kind}",
        PREVIOUS,
        f"обрыв после изменений: сделано — {LIST_ROLES}",
    ]
    assert history(ctx).read_bytes() == before


def test_a421_no_line_before_changes(ctx: Any) -> None:
    """A421: отказ до первого изменения строки не пишет — стек и файл сервера не тронуты."""
    before = seed(ctx, deployed())
    ctx.runner.pulls[TAGGED["backend"]] = (1, "Error response from daemon: иной ответ (выдуман)\n")
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-3:-1] == [PREVIOUS, UNTOUCHED]
    assert history(ctx).read_bytes() == before


REFUSALS = [
    pytest.param(lambda ctx: (rec.SHA,), None, id="input"),
    pytest.param(
        lambda ctx: ("f7" * 20, "--backend-digest", BACKEND, "--web-digest", WEB), None, id="tree"
    ),
    pytest.param(
        lambda ctx: GOOD,
        lambda ctx: ctx.runner.pulls.__setitem__(
            TAGGED["backend"], (1, "Error response from daemon: иной ответ (выдуман)\n")
        ),
        id="a187-registry",
    ),
    pytest.param(
        lambda ctx: GOOD,
        lambda ctx: ctx.runner.answers.__setitem__("rules", (125, "")),
        id="a187-prod-rules",
    ),
]


@pytest.mark.parametrize(("argv", "prepare"), REFUSALS)
def test_a187_refusal_before_changes_names_the_previous_deploy(
    ctx: Any, argv: Any, prepare: Any
) -> None:
    """A187, строки 4–5; A421: отказ до изменений — от сверки входа и дерева до правил `--prod` —
    называет прежний выкат последней строки «выкат» и команду вернуть дерево на его SHA."""
    seed(ctx, deployed())
    if prepare is not None:
        prepare(ctx)
    code, log = up(ctx, *argv(ctx))
    assert code == 1
    found = rows(log)
    assert found[-3:-1] == [PREVIOUS, UNTOUCHED]
    assert NO_PREVIOUS not in found


def test_a421_refusal_after_changes_names_the_last_deploy_line(ctx: Any) -> None:
    """A421: прежний выкат — последняя строка «выкат», а не первая и не строка «отказ»."""
    seed(ctx, deployed("9a" * 20), deployed(), refused("8b" * 20))
    ctx.runner.answers["run migrate"] = (1, "", rec.RUN_MIGRATE_FAILED)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-3:] == [
        PREVIOUS,
        f"отказ после изменений: сделано — {LIST_ROLES}",
        f"итог: отказ — {WHY}",
    ]


@pytest.mark.parametrize(("error", "kind"), WRITE_FAILURES)
def test_a421_refusal_line_not_written_is_said_with_the_refusal(
    ctx: Any, monkeypatch: pytest.MonkeyPatch, error: BaseException, kind: str
) -> None:
    """A421: строка «отказ» не записалась — к отказу строка «история не записана — <вид ошибки>»,
    отказ — прежний."""
    failing_write(monkeypatch, error)
    ctx.runner.answers["run migrate"] = (1, "", rec.RUN_MIGRATE_FAILED)
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert f"история не записана — {kind}" in found
    assert found[-1] == f"итог: отказ — {WHY}"


#: Каталог копии по виду имени — для строки с лишним знаком после него.
COPY = "20261201T100000000000Z-" + OLD[:12]


def unfit(record: dict[str, Any], case: str) -> Any:
    """Строка истории с полем не того вида — каноническая запись, отказ «поля не того вида»."""
    return pytest.param(canon(record).encode(), "поля не того вида, строка 1", id=case)


#: Испорченная история: что лежит, как назван отказ.
BROKEN = [
    pytest.param(
        canon(deployed()).encode()[:-1], "нет перевода строки в конце, строка 1", id="no-newline"
    ),
    pytest.param(b"\n", "пустая строка, строка 1", id="empty-line"),
    pytest.param(b"not json\n", "не JSON, строка 1", id="not-json"),
    pytest.param(b"[]\n", "поля не того вида, строка 1", id="not-object"),
    pytest.param(
        canon({**deployed(), "outcome": "откат"}).encode(),
        "поля не того вида, строка 1",
        id="outcome",
    ),
    pytest.param(
        canon({**deployed(), "sha": "A1" * 20}).encode(),
        "поля не того вида, строка 1",
        id="sha-case",
    ),
    pytest.param(
        canon({**deployed(), "extra": 1}).encode(), "поля не того вида, строка 1", id="extra-key"
    ),
    pytest.param(
        canon({k: v for k, v in deployed().items() if k != "copy"}).encode(),
        "поля не того вида, строка 1",
        id="missing-key",
    ),
    pytest.param(
        canon({**deployed(), "time": "2026-12-01 10:00:00"}).encode(),
        "поля не того вида, строка 1",
        id="time",
    ),
    pytest.param(
        canon({**refused(), "done": "строки"}).encode(), "поля не того вида, строка 1", id="done"
    ),
    pytest.param(
        canon({**deployed(), "copy": "копия"}).encode(), "поля не того вида, строка 1", id="copy"
    ),
    pytest.param(
        canon({**deployed(), "backend": ""}).encode(), "поля не того вида, строка 1", id="no-image"
    ),
    # Вид каждого поля — своим случаем (находка третьей 2026-12-02): пустой web, образ не строкой,
    # `why` не строкой, пункт `done` не строкой; лишний знак после SHA, времени и каталога копии —
    # против порчи «`match` вместо `fullmatch`».
    unfit({**deployed(), "web": ""}, "no-web"),
    unfit({**deployed(), "backend": 1}, "image-type"),
    unfit({**refused(), "why": 1}, "why-type"),
    unfit({**refused(), "done": ["строки", 1]}, "done-item"),
    unfit({**deployed(), "sha": OLD + "0"}, "sha-tail"),
    unfit({**deployed(), "time": "2026-12-01T10:00:00Zx"}, "time-tail"),
    unfit({**deployed(), "copy": COPY + "x"}, "copy-tail"),
    # A541: ревизия — у строки «выкат» и только вида `NNNN`; у «отказ» её нет.
    unfit({k: v for k, v in deployed().items() if k != "revision"}, "no-revision"),
    unfit({**deployed(), "revision": "3"}, "revision-short"),
    unfit({**deployed(), "revision": "00030"}, "revision-tail"),
    unfit({**deployed(), "revision": 3}, "revision-type"),
    # Только цифры: «00a3» — четыре знака, но не `NNNN` (находка третьей 2026-12-04).
    unfit({**deployed(), "revision": "00a3"}, "revision-hex"),
    unfit({**refused(), "revision": "0003"}, "refusal-revision"),
    pytest.param(
        canon(deployed()).encode() + json.dumps(deployed()).encode() + b"\n",
        "не каноническая запись, строка 2",
        id="not-canonical",
    ),
    pytest.param(b"\xff\xfe\n", "не UTF-8", id="not-utf8"),
]


@pytest.mark.parametrize(("raw", "reason"), BROKEN)
def test_a422_broken_history_is_a_refusal_first(ctx: Any, raw: bytes, reason: str) -> None:
    """A422: история не того вида — отказ первым шагом `up`, до сверки входа и команд машины:
    «история выкатов не прочитана — <что>, строка <N>; поправить руками» и «прежний выкат —
    неизвестен: история не прочитана»; ничего не тронуто."""
    seed(ctx, raw=raw)
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert found[-3:] == [
        UNKNOWN,
        UNTOUCHED,
        f"итог: отказ — история выкатов не прочитана — {reason}; поправить руками",
    ]
    assert ctx.runner.calls == []
    assert history(ctx).read_bytes() == raw


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        pytest.param(
            lambda ctx: history(ctx).chmod(0o644), "права шире 600 — chmod 600", id="mode"
        ),
        pytest.param(
            lambda ctx: setattr(ctx, "owner", os.getuid() + 1),
            "владелец не root — chown root",
            id="owner",
        ),
    ],
)
def test_a422_history_file_rights_and_owner(ctx: Any, setup: Any, reason: str) -> None:
    """A422: права шире 600 или владелец не root — отказ первым шагом, ничего не тронуто."""
    seed(ctx, deployed())
    setup(ctx)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert (
        rows(log)[-1] == f"итог: отказ — история выкатов не прочитана — {reason}; поправить руками"
    )
    assert rows(log)[-3] == UNKNOWN and ctx.runner.calls == []


@pytest.mark.parametrize(
    "mode", [0o640, 0o620, 0o610, 0o604, 0o602, 0o601], ids=lambda mode: f"{mode:o}"
)
def test_a422_history_wider_than_600_by_any_one_bit(ctx: Any, mode: int) -> None:
    """A422: права шире 600 любым одним битом группы или прочих — отказ первым шагом; по биту на
    случай: каждый ломает одно условие сверки (L225, находка третьей 2026-12-02)."""
    seed(ctx, deployed(), mode=mode)
    code, log = up(ctx, *GOOD)
    assert code == 1
    reason = "права шире 600 — chmod 600"
    assert (
        rows(log)[-1] == f"итог: отказ — история выкатов не прочитана — {reason}; поправить руками"
    )
    assert rows(log)[-3] == UNKNOWN and ctx.runner.calls == []


def test_a422_history_not_a_regular_file(ctx: Any) -> None:
    """A422: на месте истории — каталог: не свой обычный файл, отказ первым шагом."""
    ctx.paths.backups.mkdir(mode=0o700)
    history(ctx).mkdir()
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-1] == (
        "итог: отказ — история выкатов не прочитана — history.jsonl — не обычный файл; "
        "поправить руками"
    )
    assert ctx.runner.calls == []


def test_a422_backups_root_a_regular_file_is_a_refusal_not_a_crash(ctx: Any) -> None:
    """A422: на месте корня копий — обычный файл: история не читается — отказ первым шагом видом
    ошибки ОС, а не «сбой скрипта»; ничего не тронуто."""
    ctx.paths.backups.write_text("не каталог\n", encoding="utf-8")
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert found[-3:] == [
        UNKNOWN,
        UNTOUCHED,
        "итог: отказ — история выкатов не прочитана — NotADirectoryError; поправить руками",
    ]
    assert ctx.runner.calls == []


def test_a422_history_read_before_the_input_check(ctx: Any) -> None:
    """A422: история читается первым шагом — и при неверном входе отказ называет её."""
    seed(ctx, raw=b"not json\n")
    code, log = up(ctx, rec.SHA)
    assert code == 1
    assert rows(log)[-1] == (
        "итог: отказ — история выкатов не прочитана — не JSON, строка 1; поправить руками"
    )


def test_a420_no_server_file_values_in_the_history(ctx: Any) -> None:
    """A183, решение ведущей 2026-12-02: значений файла сервера, кроме ссылок на образы (A420), в
    строках истории нет — поиск каждого значения от 6 знаков, как у A172 (строки образов
    подставного файла пусты); удачный `up` и отказ после изменений."""
    code, _log = up(ctx, *GOOD)
    assert code == 0
    ctx.runner.answers["run migrate"] = (1, "", rec.RUN_MIGRATE_FAILED)
    code, _log = up(ctx, *GOOD)
    assert code == 1
    assert len(lines(ctx)) == 2
    data = history(ctx).read_text(encoding="utf-8")
    values = [value for value in server_values().values() if len(value) >= 6]
    assert values and [value for value in values if value in data] == []
