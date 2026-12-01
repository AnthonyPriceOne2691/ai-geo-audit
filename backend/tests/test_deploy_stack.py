"""Скрипт выката, разовый migrate и подъём стека `deploy.py up` (Ч1.6в-2а, срез 3). A190, вторая
строка — тестовая часть: разовый migrate тем же образом до пересоздания api; отказ называет migrate
и код, подъёма нет — api прежний, копия на месте. A194, первая строка: `up -d --no-build --wait` без
пересоздания, второй `up` того же SHA — те же команды. Машина — подставной исполнитель с записями
пробы (`deploy_records`); без Docker и без сети."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
import yaml
from deploy_fakes import IN_DB, ROLES_SH, ROOT, RUN_MIGRATE, UP_BASE, UP_STACK, base_images, tool
from test_deploy_raise import FIRST, IMAGES, calls_of, copies, head, listed, stack_ctx
from test_deploy_up import END, GOOD, NO_PREVIOUS, RM_FAILED, left, rows, up

MIGRATE = "ai-geo-audit-up-migrate"
LIMIT = "docker compose: не уложилась в 300 с — повторить позже"
NOT_STARTED = "docker compose: не запустилась (No such file or directory)"
#: Что сделано к отказу на migrate и на подъёме (L205).
LIST_ROLES = "строки образов в файле сервера; подъём db и redis; скрипт ролей"
LIST_STACK = f"{LIST_ROLES}; разовый migrate; подъём стека"
MIGRATED, RAISED = "разовый migrate: код 0", "стек: поднят, здоров"
LOOK = "journalctl -t ai-geo-audit-migrate"


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return stack_ctx(tmp_path, monkeypatch)


def verbs(ctx: Any) -> list[tuple[str, ...]]:
    return [argv for argv, _env in ctx.runner.calls]


@pytest.mark.parametrize(
    "noise",
    [rec.RUN_MIGRATE_FIRST, rec.RUN_MIGRATE_EMPTY, rec.RUN_MIGRATE_CI],
    ids=["first-pass", "empty-pass", "runner"],
)
def test_a190_a194_migrate_once_then_the_stack_up(ctx: Any, noise: str) -> None:
    """A190, вторая строка; A194, первая: после скрипта ролей — разовый migrate по имени, `--rm`,
    предел 300 с, образы окружением, файл сервера уже с новыми строками; затем `up -d --no-build
    --wait --wait-timeout 300` всего стека, предел команды с запасом; успех — по коду, не по шуму
    compose (L184); снимок соседа после — за подъёмом; конец — «стек поднят; сверки в этой версии
    нет — 6в-3»."""
    ctx.runner.answers["run migrate"] = (0, "", noise)
    ctx.runner.watch = ctx.paths.env_file
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert calls_of(ctx, *RUN_MIGRATE) == [((*head(ctx), *RUN_MIGRATE), IMAGES, 300.0)]
    assert calls_of(ctx, *UP_STACK) == [((*head(ctx), *UP_STACK), IMAGES, 330.0)]
    calls = verbs(ctx)
    steps = (UP_BASE, (*IN_DB, ROLES_SH), RUN_MIGRATE, UP_STACK)
    at = [calls.index((*head(ctx), *tail)) for tail in steps]
    assert at == sorted(at)
    assert max(i for i, argv in enumerate(calls) if argv[:2] == ("docker", "ps")) > at[-1]
    seen = dict(zip(calls, ctx.runner.seen, strict=True))
    written = ctx.paths.env_file.read_bytes()
    assert seen[(*head(ctx), *RUN_MIGRATE)] == written == seen[(*head(ctx), *UP_STACK)]
    found = rows(log)
    assert found.index(MIGRATED) < found.index(RAISED) < len(found) - 3
    assert found[-3].startswith("снимок соседа за up: ")
    assert found[-2:] == [END, "итог: ок"]


@pytest.mark.parametrize(
    "answer",
    [(1, "", rec.RUN_MIGRATE_FAILED), (2, "", ""), (125, "", ""), (-9, "", ""), (-15, "", "")],
    ids=["code", "two", "docker", "signal", "sigterm"],
)
def test_a190_migrate_failed_is_a_refusal_api_not_recreated(ctx: Any, answer: Any) -> None:
    """A190, вторая строка (тестовая часть): разовый migrate упал — вывод называет migrate и его
    код, подъёма нет — api не пересоздан, копия на месте; сделано — до migrate (L205); текста
    ответа нет (A183); на сигнале разовый контейнер снят по имени."""
    ctx.runner.answers["run migrate"] = answer
    code, log = up(ctx, *GOOD)
    assert code == 1
    why = f"разовый migrate: код {answer[0]} — api не пересоздан, копия на месте; {LOOK}"
    assert rows(log)[-3:] == [
        NO_PREVIOUS,
        f"отказ после изменений: сделано — {LIST_ROLES}",
        f"итог: отказ — {why}",
    ]
    assert calls_of(ctx, *UP_STACK) == []
    names = listed(copies(ctx))
    assert len(names) == 1 and (copies(ctx) / names[0] / "db.dump").read_bytes() == rec.DUMP
    removed = [argv for argv in verbs(ctx) if argv[:2] == ("docker", "rm")]
    assert removed == ([("docker", "rm", "-f", MIGRATE)] if answer[0] < 0 else [])
    assert "password authentication" not in log + ctx.out.getvalue()
    assert MIGRATED not in rows(log)  # строка успеха — только после проверки кода


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        pytest.param(
            tool.TimedOutError(LIMIT),
            f"разовый migrate не уложился в 300 с — контейнер снят; {LOOK}",
            id="time-limit",
        ),
        pytest.param(
            tool.RefusedError(NOT_STARTED), f"разовый migrate: {NOT_STARTED}", id="not-started"
        ),
    ],
)
def test_a190_migrate_cut_off_removes_the_container_by_name(
    ctx: Any, answer: Any, said: str
) -> None:
    """A190, вторая строка: migrate упёрся в предел или не запустился — разовый контейнер снят по
    тому же имени, что `--name`, сразу после команды; подъёма нет."""
    ctx.runner.answers["run migrate"] = answer
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-1] == f"итог: отказ — {said}"
    calls = verbs(ctx)
    ran = calls.index((*head(ctx), *RUN_MIGRATE))
    removed = [(i, argv) for i, argv in enumerate(calls) if argv[:2] == ("docker", "rm")]
    assert removed == [(ran + 1, ("docker", "rm", "-f", MIGRATE))]
    assert calls_of(ctx, *UP_STACK) == []
    # Транзакция migrate откатилась — в «сделано» его нет (L205); строки успеха нет.
    assert rows(log)[-2] == f"отказ после изменений: сделано — {LIST_ROLES}"
    assert MIGRATED not in rows(log)


@pytest.mark.parametrize("rm", RM_FAILED)
@pytest.mark.parametrize(
    "cut",
    [
        pytest.param(tool.TimedOutError(LIMIT), id="time-limit"),
        pytest.param(tool.RefusedError(NOT_STARTED), id="not-started"),
    ],
)
def test_a190_migrate_cut_off_with_the_container_left_says_so(ctx: Any, cut: Any, rm: Any) -> None:
    """П. 1 приёмки третьей к `cff4610` (решение ведущей 2026-12-01): migrate упёрся в предел или не
    запустился, а снятие по имени не прошло — отказ называет исходное, что контейнер не снят, и
    команду снять; «контейнер снят» — только когда снят."""
    ctx.runner.answers["run migrate"] = cut
    ctx.runner.answers["docker rm"] = rm
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-2:] == [
        f"отказ после изменений: сделано — {LIST_ROLES}",
        f"итог: отказ — разовый migrate: {cut}; {left(MIGRATE)}",
    ]


@pytest.mark.parametrize("rm", RM_FAILED)
def test_a190_migrate_interrupt_with_the_container_left_goes_on(ctx: Any, rm: Any) -> None:
    """П. 1 приёмки третьей к `cff4610`: Ctrl-C во время migrate, а снятие по имени не прошло —
    обрыв уходит как есть, а не отказом снятия (известный предел: следующий `up` упрётся в имя)."""
    ctx.runner.answers["run migrate"] = KeyboardInterrupt()
    ctx.runner.answers["docker rm"] = rm
    with pytest.raises(KeyboardInterrupt):
        up(ctx, *GOOD)
    assert rows(ctx.out.getvalue())[-1] == f"обрыв после изменений: сделано — {LIST_ROLES}"


def test_a190_migrate_script_failure_is_not_a_refusal(ctx: Any) -> None:
    """Сбой ОС на migrate — «сбой скрипта», а не отказ «не уложился» (L205)."""
    ctx.runner.answers["run migrate"] = OSError("диск (выдуман)")
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-1] == "итог: сбой скрипта — OSError"


def test_a194_up_recreates_and_removes_nothing(ctx: Any) -> None:
    """A194, первая строка: ни одна команда compose не пересоздаёт и не снимает — без
    `--force-recreate`, `--renew-anon-volumes`, `--always-recreate-deps`, `--remove-orphans` и
    томов; каждый `up` — `--no-build`; глаголов остановки и снятия нет."""
    code, _log = up(ctx, *GOOD)
    assert code == 0
    banned = {"--force-recreate", "--renew-anon-volumes", "-V", "--always-recreate-deps"}
    banned |= {"--remove-orphans", "-v", "--volumes"}
    width = len(head(ctx))
    composed = [argv[width:] for argv in verbs(ctx) if argv[:width] == head(ctx)]
    assert [args for args in composed if banned & set(args)] == []
    stops = {"down", "rm", "kill", "stop", "restart", "pause"}
    assert {args[0] for args in composed} & stops == set()
    assert all("--no-build" in args for args in composed if args[0] == "up")


def test_a194_second_up_of_the_same_sha_runs_the_same_commands(ctx: Any) -> None:
    """A194, первая строка: второй `up` того же SHA — те же команды в том же порядке, файл сервера
    прежний побайтно, копия новая, ревизия прежняя; Id контейнеров и проходы migrate — живьём
    (6в-2б). Стек уже стоит: db и redis есть — первый `up` ничего не заводит."""
    redis = rec.inspect_line("ai-geo-audit-redis-1", "ai-geo-audit", image=base_images()["redis"])
    ctx.runner.become([*ctx.runner.lines.values(), redis])
    first, _log = up(ctx, *GOOD)
    done = len(ctx.runner.calls)
    written = ctx.paths.env_file.read_bytes()
    second, log = up(ctx, *GOOD)
    assert (first, second) == (0, 0)
    calls = verbs(ctx)
    assert calls[done:] == calls[:done]
    assert ctx.paths.env_file.read_bytes() == written
    names = listed(copies(ctx))
    assert len(names) == 2
    assert {(copies(ctx) / n / "revision").read_text(encoding="utf-8") for n in names} == {
        rec.REVISION
    }
    assert rows(log)[-2:] == [END, "итог: ок"]


#: Что смотреть после отказа подъёма; состояние api — по снимку после команды (разведка 01.12).
SEE = "docker compose ps и logs"


def api_after_up(ctx: Any, **state: Any) -> None:
    """Машина после `up` всего стека: api — новым образом в состоянии `state`, прочее — как было."""
    api = rec.inspect_line(
        "ai-geo-audit-api-1", "ai-geo-audit", image=IMAGES["BACKEND_IMAGE"], **state
    )

    def change() -> None:
        kept = [line for line in ctx.runner.lines.values() if '"/ai-geo-audit-api-1"' not in line]
        ctx.runner.become([*kept, api])

    ctx.runner.on_up = change


def inspect_fails(ctx: Any) -> None:
    def change() -> None:
        ctx.runner.inspect_err = "Error response from daemon: (выдумано)"

    ctx.runner.on_up = change


@pytest.mark.parametrize(
    ("answer", "after", "why"),
    [
        pytest.param(
            (1, "", rec.UP_STACK_FAILED),
            {"status": "created", "health": None},
            f"стек не поднялся — код 1: api не запущен — {SEE}",
            id="code-api-created",
        ),
        pytest.param(
            (-9, "", ""),
            None,
            f"стек не поднялся — код -9: api запущен, здоровье — healthy — {SEE}",
            id="signal-api-as-was",
        ),
        pytest.param(
            tool.TimedOutError("docker compose: не уложилась в 330 с — повторить позже"),
            {"status": "running", "health": "unhealthy"},
            f"стек не поднялся за 300 с: api запущен, здоровье — unhealthy — {SEE}",
            id="time-limit-api-unhealthy",
        ),
        pytest.param(
            (1, "", ""),
            "gone",
            f"стек не поднялся — код 1: api не запущен — {SEE}",
            id="code-no-api",
        ),
        pytest.param(
            (1, "", ""),
            {"status": "exited", "health": "unhealthy"},
            f"стек не поднялся — код 1: api не запущен — {SEE}",
            id="code-api-exited-with-health",
        ),
        pytest.param(
            tool.RefusedError("docker compose: не запустилась (выдумано)"),
            None,
            "стек не поднялся: docker compose: не запустилась (выдумано): api запущен, здоровье —"
            f" healthy — {SEE}",
            id="not-started",
        ),
        pytest.param(
            (2, "", ""),
            "unread",
            f"стек не поднялся — код 2: состояние api не прочитано — {SEE}",
            id="code-snapshot-unread",
        ),
    ],
)
def test_a194_stack_not_up_is_a_refusal_naming_what_is_done(
    ctx: Any, answer: Any, after: Any, why: str
) -> None:
    """A194, первая строка: стек не поднялся — отказ и что смотреть; сделано — и migrate, и подъём
    (L205): отказ подъёма может оставить след; разового контейнера нет — снимать нечего. Что с api
    — по снимку контейнеров после команды, а не догадкой (разведка 01.12; решение ведущей
    2026-12-01): при новом образе прежний api снят до прохода migrate, но упасть может и web при
    здоровом api."""
    ctx.runner.answers["compose up"] = answer
    if after == "gone":
        ctx.runner.on_up = lambda: ctx.runner.become(
            [line for line in ctx.runner.lines.values() if '"/ai-geo-audit-api-1"' not in line]
        )
    elif after == "unread":
        inspect_fails(ctx)
    elif after is not None:
        api_after_up(ctx, **after)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-3:] == [
        NO_PREVIOUS,
        f"отказ после изменений: сделано — {LIST_STACK}",
        f"итог: отказ — {why}",
    ]
    assert [argv for argv in verbs(ctx) if argv[:2] == ("docker", "rm")] == []
    assert "didn't complete" not in log
    assert RAISED not in rows(log)  # строка успеха — только после проверки кода


def test_a190_first_deploy_migrate_failed_names_no_api_and_no_copy(ctx: Any) -> None:
    """Находка 1 приёмки третьей к срезу 3: первый выкат — тома базы и api нет, migrate упал —
    строка отказа по факту: «api нет, копии нет — первый выкат», а не «api не пересоздан, копия на
    месте»."""
    ctx.runner.become(rec.server_machine())
    ctx.runner.volumes = []
    ctx.runner.answers["run migrate"] = (1, "", rec.RUN_MIGRATE_FAILED)
    code, log = up(ctx, *GOOD)
    assert code == 1
    why = f"разовый migrate: код 1 — api нет, копии нет — первый выкат; {LOOK}"
    assert rows(log)[-1] == f"итог: отказ — {why}"


def test_a190_migrate_interrupt_removes_the_container_by_name(ctx: Any) -> None:
    """Находка 5 приёмки третьей к срезу 3: Ctrl-C во время migrate — разовый контейнер снят по
    имени сразу после команды: имя у разового старта следующего `up` то же; обрыв идёт дальше."""
    ctx.runner.answers["run migrate"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        up(ctx, *GOOD)
    calls = verbs(ctx)
    ran = calls.index((*head(ctx), *RUN_MIGRATE))
    assert calls[ran + 1 :] == [("docker", "rm", "-f", MIGRATE)]
    # Решение ведущей 2026-12-01: на обрыве после изменений — что сделано; «итога» у сессии нет.
    assert rows(ctx.out.getvalue())[-1] == f"обрыв после изменений: сделано — {LIST_ROLES}"


@pytest.mark.parametrize("first", [True, False], ids=["first", "previous"])
def test_interrupt_after_changes_gives_the_refusal_hint(ctx: Any, first: bool) -> None:
    """Мелочь приёмки третьей к `cff4610` (решение ведущей 2026-12-01): обрыв после изменений даёт
    ту же подсказку, что отказ, тем же кодом — куда вернуть дерево (истории выкатов до 6в-2б нет:
    «прежнего выката нет») и что сделано; у первого выката и у выката с прежним."""
    if first:
        ctx.runner.become(rec.server_machine())
        ctx.runner.volumes = []
    ctx.runner.answers["run migrate"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        up(ctx, *GOOD)
    said = rows(ctx.out.getvalue())
    assert (FIRST in said) is first
    assert said[-2:] == [NO_PREVIOUS, f"обрыв после изменений: сделано — {LIST_ROLES}"]


def test_a190_migrate_failed_with_the_snapshot_unread_says_so(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Находка 1 приёмки третьей к срезу 3: migrate упал, а снимок контейнеров после него не
    прочитан — строка так и говорит, а не «api не пересоздан» наугад; копия на месте."""
    after_migrate(monkeypatch, lambda: setattr(ctx.runner, "inspect_err", "Error (выдумано)"))
    ctx.runner.answers["run migrate"] = (1, "", rec.RUN_MIGRATE_FAILED)
    code, log = up(ctx, *GOOD)
    assert code == 1
    why = f"разовый migrate: код 1 — состояние api не прочитано, копия на месте; {LOOK}"
    assert rows(log)[-1] == f"итог: отказ — {why}"


def test_a190_migrate_snapshot_crash_is_a_script_failure(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """П. 2 приёмки третьей к `cff4610` — пара к мелочи 3 для отказа migrate: снимок api после
    упавшего migrate упал не отказом, а ошибкой ОС — «сбой скрипта», а не «состояние api не
    прочитано»."""

    def boom(*_args: Any) -> Any:
        raise OSError("диск (выдуман)")

    after_migrate(monkeypatch, lambda: monkeypatch.setattr(tool, "containers", boom))
    ctx.runner.answers["run migrate"] = (1, "", rec.RUN_MIGRATE_FAILED)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-1] == "итог: сбой скрипта — OSError"


def after_migrate(monkeypatch: pytest.MonkeyPatch, then: Callable[[], object]) -> None:
    """`then` — сразу после разового migrate, не после разового старта 6в-1: имя у них одно."""
    real = tool.one_off

    def run_then(*args: Any, **kwargs: Any) -> Any:
        done = real(*args, **kwargs)
        if tuple(args[2][-5:]) == RUN_MIGRATE:
            then()
        return done

    monkeypatch.setattr(tool, "one_off", run_then)


@pytest.mark.parametrize("rm", RM_FAILED)
def test_a190_signal_with_removal_failing_still_names_the_migrate_code(ctx: Any, rm: Any) -> None:
    """Мелочь 2 приёмки третьей к срезу 3: на сигнале снятие по имени не прошло — отказ называет
    migrate и его код, а не ошибку снятия; и что контейнер не снят, с командой (решение ведущей
    2026-12-01: один механизм на всех путях снятия)."""
    ctx.runner.answers["run migrate"] = (-9, "", "")
    ctx.runner.answers["docker rm"] = rm
    code, log = up(ctx, *GOOD)
    assert code == 1
    why = f"разовый migrate: код -9 — api не пересоздан, копия на месте; {LOOK}; {left(MIGRATE)}"
    assert rows(log)[-1] == f"итог: отказ — {why}"


def test_a190_migrate_log_hint_follows_the_overlay_tag() -> None:
    """П. 3 приёмки третьей к `cff4610`: подсказка журнала migrate ведёт в метку наложения —
    у migrate в `docker-compose.prod.yml` журнал journald, метка — та, что в `MIGRATE_LOG`;
    иначе переименование метки прошло бы зелёным, а подсказка вела бы в пустой журнал."""
    text = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    logging = yaml.safe_load(text.replace("!reset ", ""))["services"]["migrate"]["logging"]
    assert logging["driver"] == "journald"
    assert f"journalctl -t {logging['options']['tag']}" == tool.MIGRATE_LOG


def test_a194_api_snapshot_crash_is_a_script_failure(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Мелочь 3 приёмки третьей к срезу 3: снимок api после отказа подъёма упал не отказом, а
    ошибкой ОС — «сбой скрипта», а не «состояние api не прочитано»."""

    def boom(*_args: Any) -> Any:
        raise OSError("диск (выдуман)")

    ctx.runner.answers["compose up"] = (1, "", rec.UP_STACK_FAILED)
    ctx.runner.on_up = lambda: monkeypatch.setattr(tool, "containers", boom)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-1] == "итог: сбой скрипта — OSError"
