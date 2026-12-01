"""Скрипт выката, копия и подъём `deploy.py up` (Ч1.6в-2а). Срез 1, A188 — копия `pg_dump -Fc`
суперпользователем образа через сокет контейнера db, файл 600 с момента создания, переименование
после кода 0 и начала `PGDMP`, ревизия рядом, пять копий только в своём каталоге; первый выкат без
тома; остановленный db — прежним контейнером; том без контейнера db — отказ до изменений. Срез 2
— строки образов в файле сервера, db и redis по дайджестам файла compose, скрипт ролей командой
README. Машина — подставной исполнитель с записями пробы (`deploy_records`); без Docker и без
сети."""

from __future__ import annotations

import errno
import json
import os
import re
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import (
    DUMP_SH,
    IN_DB,
    RESTORE_SH,
    ROLES_SH,
    ROLES_SQL,
    ROOT,
    RUN_MIGRATE,
    START_DB,
    UP_BASE,
    UP_STACK,
    base_images,
    make_ctx,
    server_values,
    tool,
    tree_roles,
    write_env,
)
from test_deploy_up import (
    END,
    GOOD,
    NO_PREVIOUS,
    PATH,
    PINNED,
    STARTS,
    TAGGED,
    UNTOUCHED,
    refusal,
    rows,
    up,
)

#: Образы новых команд compose — окружением процесса, как у разового старта (6в-1).
IMAGES = {"BACKEND_IMAGE": PINNED["backend"], "WEB_IMAGE": PINNED["web"]}
#: Копия — суперпользователь образа и база из окружения контейнера db, через сокет (без `-h`),
#: как команда README «Роли базы»; запуск прежнего db — `start --wait`, а не `up`.
DUMP, START = (*IN_DB, DUMP_SH), START_DB
NAME_RE = re.compile(r"\d{8}T\d{12}Z-" + rec.SHA[:12])
#: Строки хода копии.
FIRST = "копия базы: базы нет — копии нет: первый выкат"
NO_DB = "том базы есть, контейнера db нет — поднять прежний db прежней версией и повторить up"
DOWN = "копию снять нельзя: db не поднимается — docker compose logs db; ход — last"
STOPPED = "db был остановлен — запущен прежний контейнер, здоров"
WAITED = "db ещё не был здоров — дождались здоровья прежнего контейнера"


def db_line(**state: Any) -> str:
    return rec.inspect_line("ai-geo-audit-db-1", "ai-geo-audit", **state)


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return stack_ctx(tmp_path, monkeypatch)


def stack_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Сервер с нашим стеком: том базы есть, db запущен и здоров, api тоже; файл сервера после
    прежнего выката; реестр отдаёт образы флагов."""
    made = make_ctx(tmp_path, monkeypatch)
    made.runner.become(rec.server_machine() + rec.ours())
    for role, tagged in TAGGED.items():
        made.runner.images[tagged] = (0, rec.repo_digests(PINNED[role]))
    write_env(made, server_values())
    tree_roles(made)
    made.runner.volumes = [rec.volume_line("ai-geo-audit_db-data", "ai-geo-audit")]
    return made


def copies(ctx: Any) -> Path:
    return ctx.paths.backups / "predeploy"


def listed(path: Path) -> list[str]:
    """Имена в каталоге по алфавиту; каталога нет — пусто: до кода тест краснеет на утверждении
    (L199)."""
    return sorted(os.listdir(path)) if path.is_dir() else []


def head(ctx: Any) -> tuple[str, ...]:
    """`docker compose` нашего проекта на основном файле и боевом наложении клона."""
    files = [("--file", str(ctx.paths.service / f"docker-compose{k}.yml")) for k in ("", ".prod")]
    return ("docker", "compose", "--project-name", "ai-geo-audit", *(a for f in files for a in f))


def calls_of(ctx: Any, *tail: str) -> list[tuple[tuple[str, ...], dict[str, str], float]]:
    """Команды compose нашего стека с этим хвостом — команда, окружение, предел."""
    calls = zip(ctx.runner.calls, ctx.runner.timeouts, strict=True)
    return [(argv, env, limit) for (argv, env), limit in calls if argv == (*head(ctx), *tail)]


def test_a188_copy_by_pg_dump_through_the_db_socket(ctx: Any) -> None:
    """A188, первая строка: до подъёма — копия `pg_dump -Fc` суперпользователем образа через
    сокет контейнера db в `<корень копий>/predeploy/<время UTC>-<12 знаков SHA>/`: файл
    начинается с `PGDMP` и равен потоку команды байт в байт; рядом — ревизия; оба файла 600;
    образы — окружением процесса; свой предел 300 с."""
    code, log = up(ctx, *GOOD)
    assert code == 0
    names = listed(copies(ctx))
    assert len(names) == 1
    name = names[0]
    assert NAME_RE.fullmatch(name)
    where = copies(ctx) / name
    assert listed(where) == ["db.dump", "revision", "version"]
    assert (where / "db.dump").read_bytes() == rec.DUMP
    assert (where / "revision").read_text(encoding="utf-8") == rec.REVISION
    assert {stat.S_IMODE((where / f).stat().st_mode) for f in listed(where)} == {0o600}
    assert calls_of(ctx, *DUMP) == [((*head(ctx), *DUMP), IMAGES, 300.0)]
    found = rows(log)
    revision = rec.REVISION.strip()
    assert f"копия базы: {name}, ревизия {revision}; старших копий снято 0" in found
    assert found[-2:] == [END, "итог: ок"]


def test_a188_temp_file_600_from_creation_renamed_after_code_0(ctx: Any) -> None:
    """A188, первая строка: поток идёт во временный файл, открытый сразу с 600 (права — в момент
    команды), переименование — после кода 0 и начала `PGDMP`; каталог копии — 700."""
    up(ctx, *GOOD)
    assert ctx.runner.stream_modes == [0o600]
    names = listed(copies(ctx))
    assert len(names) == 1
    name = names[0]
    where = copies(ctx) / name
    temp = str(where / ".db.dump.tmp")
    ops = [op for op in ctx.files.ops if str(where) in op[-1] or temp in op]
    assert ops[:3] == [
        ("mkdir", str(where)),
        ("stream", temp),
        ("rename", temp, str(where / "db.dump")),
    ]
    assert stat.S_IMODE(where.stat().st_mode) == 0o700


@pytest.mark.parametrize(
    ("dump", "reason"),
    [
        pytest.param((1, b"", rec.DUMP_REFUSED), "pg_dump — код 1 — запустить руками", id="code"),
        pytest.param((0, b"not a dump\n", ""), "начало файла — не PGDMP", id="not-pgdmp"),
        pytest.param((-9, rec.DUMP, ""), "pg_dump — код -9 — запустить руками", id="signal"),
        pytest.param((2, b"", ""), "pg_dump — код 2 — запустить руками", id="two"),
        pytest.param((1, b"", rec.DUMP_LOCKED), "pg_dump — код 1 — запустить руками", id="locked"),
        pytest.param(
            tool.TimedOutError("docker compose: не уложилась в 300 с — повторить позже"),
            "docker compose: не уложилась в 300 с — повторить позже",
            id="time-limit",
        ),
    ],
)
def test_a188_copy_not_taken_is_a_refusal_and_the_temp_file_removed(
    ctx: Any, dump: Any, reason: str
) -> None:
    """A188, первая строка: копия не снялась — отказ до подъёма; временный файл и каталог копии
    сняты, старшие копии — их шесть — не тронуты: ротация только после удачной новой; db был
    запущен — стек и файл сервера не тронуты. Код сигнала (−9) с началом `PGDMP` — тоже отказ:
    обрезанная копия годной не считается (находка третьей 2026-11-30)."""
    old = [f"202611{day:02d}T000000000000Z-{'0' * 12}" for day in range(1, 7)]
    for name in old:
        (copies(ctx) / name).mkdir(parents=True)
    ctx.runner.dump = dump
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == f"копия не снята: {reason}"
    assert listed(copies(ctx)) == old
    assert [op for op in ctx.files.ops if op[0] == "rename"] == []  # переименование — после кода 0


def test_a188_more_than_five_copies_the_oldest_removed_only_own(ctx: Any) -> None:
    """A188, первая строка: копий больше пяти — после удачной новой снимаются старшие, только
    свои по виду имени — целиком; чужие каталоги, и с началом имени как у своих, и чужой файл в
    каталоге копий не тронуты."""
    own = [f"202611{day:02d}T000000000000Z-{'0' * 12}" for day in range(1, 7)]
    for name in own:
        (copies(ctx) / name).mkdir(parents=True)
        (copies(ctx) / name / "db.dump").write_bytes(rec.DUMP)
    foreign = [
        "manual-2026-11-01",
        f"20261101T000000000000Z-{'0' * 12}-keep",
        f"20261101T000000000000Z-{'a' * 40}",
        "20261101T000000000000Z-abc",
        "notes.txt",
    ]
    for name in foreign[:4]:
        (copies(ctx) / name).mkdir()
    (copies(ctx) / foreign[4]).write_text("чужое\n", encoding="utf-8")
    code, log = up(ctx, *GOOD)
    assert code == 0
    left = sorted(listed(copies(ctx)))
    new = [name for name in left if NAME_RE.fullmatch(name)]
    assert len(new) == 1
    assert left == sorted([*own[2:], *new, *foreign])
    assert any(row.endswith("; старших копий снято 2") for row in rows(log))


def test_a188_first_deploy_without_the_db_volume(ctx: Any) -> None:
    """A188, вторая строка: тома базы нет — «базы нет — копии нет: первый выкат», выкат идёт;
    `pg_dump` не зовётся, каталога копий нет."""
    ctx.runner.become(rec.server_machine())
    ctx.runner.volumes = []
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert FIRST in rows(log)
    assert calls_of(ctx, *DUMP) == []
    assert not copies(ctx).exists()


def test_a188_db_volume_from_the_compose_config_not_a_guess(ctx: Any) -> None:
    """A188, вторая строка: имя тома — из итогового конфига compose; том соседа с похожим именем
    за наш не считается."""
    ctx.runner.volumes = [rec.volume_line("ai-geo-audit_db-data-old", "nb-alpha")]
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert FIRST in rows(log)


def test_a188_db_volume_name_is_read_from_the_config(ctx: Any) -> None:
    """A188, первая строка: у тома в конфиге другое имя — копия по нему, а не по имени «проект и
    ключ тома»."""
    config = rec.prod_config(**base_images()).replace("ai-geo-audit_db-data", "ai-geo-audit_pg")
    ctx.runner.answers["compose prod"] = (0, config)
    ctx.runner.volumes = [rec.volume_line("ai-geo-audit_pg", "ai-geo-audit")]
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert len(listed(copies(ctx))) == 1
    assert FIRST not in rows(log)


@pytest.mark.parametrize(
    "state",
    [
        pytest.param({"status": "exited", "health": "unhealthy"}, id="stopped"),
        pytest.param({"status": "running", "health": "starting"}, id="starting"),
    ],
)
def test_a188_stopped_db_started_as_the_same_container_then_copied(
    ctx: Any, state: dict[str, Any]
) -> None:
    """A188, третья строка: db не здоров — `compose start --wait` прежнего контейнера тем же
    файлом сервера; образ db — у контейнера прежний, окружение новых образов — для разбора
    наложения (без `up`: тот пересоздал бы db), предел 180 с; затем копия. Строка — по
    состоянию: остановленный запущен, запущенный дождался здоровья."""
    ctx.runner.become([*rec.server_machine(), db_line(**state)])
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert calls_of(ctx, *START) == [((*head(ctx), *START), IMAGES, 210.0)]
    found = rows(log)
    said = STOPPED if state["status"] == "exited" else WAITED
    started = found.index(said)
    assert started < next(i for i, row in enumerate(found) if row.startswith("копия базы: 2"))
    assert not any(argv[-2:] == ("up", "db") for argv, _env in ctx.runner.calls)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param((1, "", rec.START_UNHEALTHY), id="code"),
        pytest.param((-9, "", ""), id="signal"),
    ],
)
def test_a188_db_not_starting_is_a_refusal_naming_what_to_look_at(ctx: Any, answer: Any) -> None:
    """A188, третья строка: db не поднялся — отказ «копию снять нельзя: db не поднимается» и что
    смотреть, и на коде сигнала; копии нет; запуск прежнего db назван сделанным."""
    ctx.runner.become([*rec.server_machine(), db_line(status="exited", health="unhealthy")])
    ctx.runner.answers["compose start db"] = answer
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert found[-3:] == [
        NO_PREVIOUS,
        "отказ после изменений: сделано — запуск прежнего db для копии",
        f"итог: отказ — {DOWN}",
    ]
    assert calls_of(ctx, *DUMP) == []


def test_a188_volume_without_a_db_container_is_a_refusal_before_changes(ctx: Any) -> None:
    """Том базы есть, контейнера db нет (после `compose down` без `-v`) — отказ до изменений:
    `compose start` упал бы, а `up -d db` поднял бы db образом нового дерева (decisions
    2026-11-30T12:46Z)."""
    ctx.runner.become(rec.server_machine())
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == NO_DB
    assert calls_of(ctx, *START) == []


@pytest.mark.parametrize(
    ("inside", "data"),
    [
        pytest.param("db.dump", b"PGDMP prior\n", id="copy"),
        pytest.param("notes.txt", "чужое\n".encode(), id="no-copy"),
    ],
)
def test_a188_copy_dir_name_taken_is_a_refusal(
    ctx: Any, monkeypatch: pytest.MonkeyPatch, inside: str, data: bytes
) -> None:
    """L183: имя каталога копии занято — отказ до копии, и с копией внутри, и без неё; чужой
    каталог не тронут."""
    name = f"20261130T120000000000Z-{rec.SHA[:12]}"
    monkeypatch.setattr(tool, "copy_name", lambda sha: name, raising=False)
    (copies(ctx) / name).mkdir(parents=True)
    (copies(ctx) / name / inside).write_bytes(data)
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == f"каталог копии уже есть: {name} — повторить up"
    assert listed(copies(ctx) / name) == [inside]
    assert (copies(ctx) / name / inside).read_bytes() == data


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param((1, "", rec.REVISION_MISSING), id="no-table"),
        pytest.param((0, ""), id="empty"),
    ],
)
def test_a188_revision_not_read_is_named_and_the_copy_stays(ctx: Any, answer: Any) -> None:
    """A188, первая строка: ревизия не прочиталась — строка и файл ревизии говорят это, копия
    остаётся, выкат идёт: migrate заведёт таблицу ревизий сам."""
    ctx.runner.answers["revision"] = answer
    code, log = up(ctx, *GOOD)
    assert code == 0
    names = listed(copies(ctx))
    assert len(names) == 1
    name = names[0]
    assert (copies(ctx) / name / "revision").read_text(encoding="utf-8") == "не прочитана\n"
    line = (
        f"копия базы: {name}, ревизия не прочитана — psql, код {answer[0]}; старших копий снято 0"
    )
    assert line in rows(log)


PRIOR_WEB = f"{PATH}-web@sha256:{'bb' * 32}"


def version_of(ctx: Any, name: str) -> list[str]:
    kept = copies(ctx) / name / "version"
    return kept.read_text(encoding="utf-8").splitlines() if kept.is_file() else []


def test_copy_names_the_deploy_sha_and_the_live_images(ctx: Any) -> None:
    """Сверх плана (решение ведущей 2026-11-30, по разведке 2026-11-30; пункт 8 приёмки
    2026-12-01): рядом с копией — файл версии: SHA выката целиком и образы живых контейнеров api
    и web — с ними работала база; 600; значений файла сервера в нём нет."""
    web = rec.inspect_line("ai-geo-audit-web-1", "ai-geo-audit", image=PRIOR_WEB)
    ctx.runner.become([*rec.server_machine(), *rec.ours(), web])
    write_env(ctx, server_values(BACKEND_IMAGE=PINNED["backend"], WEB_IMAGE=PINNED["web"]))
    code, _log = up(ctx, *GOOD)
    assert code == 0
    names = listed(copies(ctx))
    assert len(names) == 1
    text = version_of(ctx, names[0])
    assert text == [
        "# копия перед выкатом UP_SHA; образ — у контейнера api; образ — у контейнера web",
        f"UP_SHA={rec.SHA}",
        f"BACKEND_IMAGE={rec.PRIOR_API}",
        f"WEB_IMAGE={PRIOR_WEB}",
    ]
    assert stat.S_IMODE((copies(ctx) / names[0] / "version").stat().st_mode) == 0o600
    others = [v for k, v in server_values().items() if len(v) > 6]
    assert [value for value in others if value in "\n".join(text)] == []


def test_version_after_an_interrupted_up_names_the_live_images(ctx: Any) -> None:
    """Пункт 8 приёмки (решение ведущей 2026-12-01): отказ после записи строк образов — новые
    дайджесты уже в файле сервера, а api прежний; следующий `up` пишет в файл версии образ живого
    api, а не строку файла сервера. Контейнера web нет — пусто."""
    ctx.runner.answers["compose up db redis"] = (1, "", rec.UP_BASE_FAILED)
    assert up(ctx, *GOOD)[0] == 1
    assert f"BACKEND_IMAGE={PINNED['backend']}" in ctx.paths.env_file.read_text(encoding="utf-8")
    ctx.runner.answers["compose up db redis"] = None
    assert up(ctx, *GOOD)[0] == 0
    newest = listed(copies(ctx))[-1]
    assert version_of(ctx, newest)[2:] == [f"BACKEND_IMAGE={rec.PRIOR_API}", "WEB_IMAGE="]


def test_version_without_api_and_web_says_so(ctx: Any) -> None:
    """Пункт 8 приёмки: контейнеров api и web нет (том и db есть) — так и сказано, строки пусты."""
    ctx.runner.become([*rec.server_machine(), rec.ours()[1]])
    assert up(ctx, *GOOD)[0] == 0
    [name] = listed(copies(ctx))
    header = "# копия перед выкатом UP_SHA; контейнера api нет; контейнера web нет"
    assert version_of(ctx, name)[0] == header
    assert version_of(ctx, name)[2:] == ["BACKEND_IMAGE=", "WEB_IMAGE="]


@pytest.mark.parametrize(
    ("alive", "header", "lines"),
    [
        pytest.param(
            "api",
            "образ — у контейнера api; контейнера web нет",
            [f"BACKEND_IMAGE={rec.PRIOR_API}", "WEB_IMAGE="],
            id="api",
        ),
        pytest.param(
            "web",
            "контейнера api нет; образ — у контейнера web",
            ["BACKEND_IMAGE=", f"WEB_IMAGE={PRIOR_WEB}"],
            id="web",
        ),
    ],
)
def test_version_header_names_each_of_api_and_web(
    ctx: Any, alive: str, header: str, lines: list[str]
) -> None:
    """Мелочь 1 третьей (2026-12-01, через ведущую): жив один из api и web — заголовок файла
    версии говорит о каждом: у кого образ, у кого контейнера нет."""
    web = rec.inspect_line("ai-geo-audit-web-1", "ai-geo-audit", image=PRIOR_WEB)
    ctx.runner.become(
        [*rec.server_machine(), *(rec.ours() if alive == "api" else [rec.ours()[1], web])]
    )
    assert up(ctx, *GOOD)[0] == 0
    [name] = listed(copies(ctx))
    assert version_of(ctx, name) == [
        f"# копия перед выкатом UP_SHA; {header}",
        f"UP_SHA={rec.SHA}",
        *lines,
    ]


def test_server_file_not_utf8_is_a_refusal_before_the_write(ctx: Any) -> None:
    """Мелочь 2 третьей (2026-12-01, через ведущую): файл сервера не в UTF-8 — отказ до записи
    строгим чтением: план требует «прочие строки — побайтно», а чтение с заменой переписало бы их;
    файл байт в байт прежний."""
    data = ctx.paths.env_file.read_bytes() + b"# \xff\xfe manual edit\n"
    ctx.paths.env_file.write_bytes(data)
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == "файл окружения не в UTF-8 — поправить руками и повторить up"
    assert ctx.paths.env_file.read_bytes() == data
    assert calls_of(ctx, *UP_BASE) == []


#: Срез 2: строки хода и что сделано к отказу на каждом шаге.
WRITTEN = "файл сервера: строки образов backend и web — по дайджесту"
BASE_UP = "db и redis: подняты, здоровы"
ROLES_DONE = "роли базы: сведены скриптом ролей"
LINES_DONE = "строки образов в файле сервера"
BASE_DONE = f"{LINES_DONE}; подъём db и redis"


def after(ctx: Any, *names: str) -> int:
    """Номер первой строки хода, что начинается так."""
    return next(i for i, row in enumerate(rows(last_log(ctx))) if row.startswith(names))


def last_log(ctx: Any) -> str:
    logs = sorted(ctx.paths.deploy_dir.glob("*-up.log"))
    return logs[-1].read_text(encoding="utf-8") if logs else ""


def test_image_lines_by_digest_written_after_the_copy_before_db_and_redis(ctx: Any) -> None:
    """Срез 2 (план, «пишет выкат»): строки BACKEND_IMAGE и WEB_IMAGE — `<путь>@<дайджест>`
    флагов, прочие строки файла сервера — побайтно: заметка с пробелами в конце, пустая строка и
    соседнее имя с той же приставкой; права 600; запись — после копии и до подъёма db и redis: на
    копии файл прежний, на подъёме — новый."""
    with ctx.paths.env_file.open("a", encoding="utf-8") as tail:
        tail.write("# заметка владельца  \n\nBACKEND_IMAGE_OLD=ссылка владельца\n")
    before = ctx.paths.env_file.read_text(encoding="utf-8")
    ctx.runner.watch = ctx.paths.env_file
    code, _log = up(ctx, *GOOD)
    assert code == 0
    want = before.replace("BACKEND_IMAGE=\n", f"BACKEND_IMAGE={PINNED['backend']}\n")
    want = want.replace("WEB_IMAGE=\n", f"WEB_IMAGE={PINNED['web']}\n")
    assert ctx.paths.env_file.read_text(encoding="utf-8") == want != before
    assert stat.S_IMODE(ctx.paths.env_file.stat().st_mode) == 0o600
    seen = dict(zip((argv for argv, _env in ctx.runner.calls), ctx.runner.seen, strict=False))
    assert seen.get((*head(ctx), *DUMP)) == before.encode()
    assert seen.get((*head(ctx), *UP_BASE)) == want.encode()
    assert after(ctx, "копия базы: 2") < after(ctx, WRITTEN) < after(ctx, BASE_UP)


@pytest.mark.parametrize(
    ("drop", "tail", "said"),
    [
        pytest.param(
            ("BACKEND_IMAGE", "WEB_IMAGE"),
            "",
            "в файле окружения нет имён: BACKEND_IMAGE, WEB_IMAGE — env-init",
            id="both",
        ),
        pytest.param(
            ("WEB_IMAGE",), "", "в файле окружения нет имён: WEB_IMAGE — env-init", id="one"
        ),
        pytest.param(
            ("BACKEND_IMAGE",),
            "# BACKEND_IMAGE=в заметке\n",
            "в файле окружения нет имён: BACKEND_IMAGE — env-init",
            id="only-in-a-note",
        ),
        pytest.param(
            ("BACKEND_IMAGE",),
            "  BACKEND_IMAGE=\n",
            "строки BACKEND_IMAGE в файле окружения не заменились — отступ или иной вид строки: "
            "поправить руками и повторить up",
            id="indented",
        ),
    ],
)
def test_server_file_lines_not_writable_are_a_refusal_before_changes(
    ctx: Any, drop: tuple[str, ...], tail: str, said: str
) -> None:
    """Срез 2 (находка 7, мелочи 2, 3 и 6 третьей 2026-12-01): в файле сервера нет строк «пишет
    выкат», одной из двух, имя есть только в заметке, или строка с отступом, которую замена не
    берёт, — отказ до записи, в отказе только недостающие имена; файл побайтно прежний; строки
    «строки образов … по дайджесту» нет."""
    write_env(ctx, {k: v for k, v in server_values().items() if k not in drop})
    with ctx.paths.env_file.open("a", encoding="utf-8") as end:
        end.write(tail)
    before = ctx.paths.env_file.read_bytes()
    assert refusal(ctx, *GOOD, machine=True, allow=STARTS) == said
    assert ctx.paths.env_file.read_bytes() == before
    assert WRITTEN not in rows(last_log(ctx))
    assert calls_of(ctx, *UP_BASE) == []


def test_server_file_gone_before_the_write_is_an_env_init_refusal(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Срез 2 (мелочь 8 третьей 2026-12-01): файл сервера снят между `check` и записью строк —
    отказ «env-init», как у `put-secret`, а не «сбой скрипта»."""
    real = tool.predeploy_copy

    def copy_then_lose(*args: Any) -> None:
        real(*args)
        ctx.paths.env_file.unlink()

    monkeypatch.setattr(tool, "predeploy_copy", copy_then_lose)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-1] == "итог: отказ — файла окружения нет — сначала env-init"


def test_db_and_redis_by_compose_digests_with_their_limit(ctx: Any) -> None:
    """Срез 2: `up -d --no-build --wait` только db и redis — по дайджестам файла compose, предел
    ожидания 180 с, у команды — с запасом; образы — окружением процесса."""
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert calls_of(ctx, *UP_BASE) == [((*head(ctx), *UP_BASE), IMAGES, 210.0)]
    assert BASE_UP in rows(log)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        pytest.param(
            (1, "", rec.UP_BASE_FAILED),
            "db и redis не поднялись — код 1: docker compose ps и logs db redis",
            id="code",
        ),
        pytest.param(
            (-9, "", ""),
            "db и redis не поднялись — код -9: docker compose ps и logs db redis",
            id="signal",
        ),
        pytest.param(
            (2, "", ""),
            "db и redis не поднялись — код 2: docker compose ps и logs db redis",
            id="two",
        ),
        pytest.param(
            tool.RefusedError("docker compose: не запустилась (выдумано)"),
            "docker compose: не запустилась (выдумано)",
            id="not-started",
        ),
        pytest.param(
            tool.TimedOutError("docker compose: не уложилась в 210 с — повторить позже"),
            "db и redis не поднялись за 180 с — docker compose ps и logs db redis",
            id="time-limit",
        ),
    ],
)
def test_db_and_redis_not_up_is_a_refusal_naming_what_is_done(
    ctx: Any, answer: Any, reason: str
) -> None:
    """Срез 2: db и redis не поднялись — отказ словами и что смотреть, на любом коде не 0 и на
    сигнале; иной отказ исполнителя — своими словами, не «предел»; строки образов и подъём
    названы сделанным (L205), строки «подняты, здоровы» нет; скрипт ролей не зовётся."""
    ctx.runner.answers["compose up db redis"] = answer
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-3:] == [
        NO_PREVIOUS,
        f"отказ после изменений: сделано — {BASE_DONE}",
        f"итог: отказ — {reason}",
    ]
    assert BASE_UP not in rows(log)
    assert calls_of(ctx, *IN_DB, ROLES_SH) == calls_of(ctx, *RUN_MIGRATE) == []


def test_roles_script_by_the_readme_command_with_its_limit(ctx: Any) -> None:
    """Срез 2, расхождение 9: скрипт ролей — та же команда, что README «Роли базы» (L146), после
    подъёма db и redis; предел 150 с — выше `lock_timeout` 120 с самого скрипта (решение ведущей
    2026-12-01). Скрипт — из дерева на входе `psql -f -`, байт в байт, а не путь в контейнере:
    привязанный одним файлом, после `git checkout` он в запущенном контейнере прежний (проба 9, CI
    46612673806)."""
    (ctx.paths.service / ROLES_SQL).write_bytes(b"-- roles of the deploy SHA (mkq41)\n")
    code, _log = up(ctx, *GOOD)
    assert code == 0
    assert calls_of(ctx, *IN_DB, ROLES_SH) == [((*head(ctx), *IN_DB, ROLES_SH), IMAGES, 150.0)]
    at = [argv for argv, _env in ctx.runner.calls].index((*head(ctx), *IN_DB, ROLES_SH))
    assert ctx.runner.stdins[at] == b"-- roles of the deploy SHA (mkq41)\n"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    block = readme.split("  docker compose exec -T db sh -c \\\n", 1)[1].split("  ```", 1)[0]
    command, _, source = re.sub(r"\\\n\s*", "", block).strip().rpartition(" < ")
    assert command.strip("'").split() == ROLES_SH.split()
    assert source == ROLES_SQL
    assert after(ctx, BASE_UP) < after(ctx, ROLES_DONE)


def test_roles_script_missing_in_the_tree_is_a_refusal_before_the_lines(ctx: Any) -> None:
    """6в-2а, проба 9: скрипта ролей нет в дереве — отказ с путём до записи строк образов."""
    (ctx.paths.service / ROLES_SQL).unlink()
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == f"скрипта ролей нет в дереве: {ROLES_SQL}"
    assert calls_of(ctx, *UP_BASE) == []


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        pytest.param(
            (3, "", rec.ROLES_LOCK_TIMEOUT),
            "скрипт ролей: код 3 — запустить руками командой README «Роли базы»",
            id="code",
        ),
        pytest.param(
            (-9, "", ""),
            "скрипт ролей: код -9 — запустить руками командой README «Роли базы»",
            id="signal",
        ),
        pytest.param(
            (2, "", ""),
            "скрипт ролей: код 2 — запустить руками командой README «Роли базы»",
            id="two",
        ),
        pytest.param(
            tool.TimedOutError("docker compose: не уложилась в 150 с — повторить позже"),
            "скрипт ролей не уложился в 150 с — запустить руками командой README «Роли базы»",
            id="time-limit",
        ),
        pytest.param(
            tool.RefusedError("docker compose: не запустилась (выдумано)"),
            "docker compose: не запустилась (выдумано)",
            id="not-started",
        ),
    ],
)
def test_roles_refusal_names_the_code_not_the_output(ctx: Any, answer: Any, reason: str) -> None:
    """Срез 2: скрипт ролей отказал — код и команда README, без текста ответа базы (в нём может
    быть команда с паролем); сделано — строки образов и подъём db и redis."""
    ctx.runner.answers["roles"] = answer
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-3:] == [
        NO_PREVIOUS,
        f"отказ после изменений: сделано — {BASE_DONE}",
        f"итог: отказ — {reason}",
    ]
    assert "canceling statement" not in log
    assert calls_of(ctx, *RUN_MIGRATE) == calls_of(ctx, *UP_STACK) == []
    assert ROLES_DONE not in rows(log)


def test_first_deploy_writes_the_lines_and_raises_db_and_redis(ctx: Any) -> None:
    """Срез 2, первый выкат: копии нет, а строки образов, db и redis и скрипт ролей — как у
    второго; до первого изменения отказа нет — строки «не тронуты» нет."""
    ctx.runner.become(rec.server_machine())
    ctx.runner.volumes = []
    code, log = up(ctx, *GOOD)
    assert code == 0
    found = rows(log)
    assert FIRST in found and WRITTEN in found and BASE_UP in found and ROLES_DONE in found
    assert UNTOUCHED not in found
    assert len(calls_of(ctx, *RUN_MIGRATE)) == len(calls_of(ctx, *UP_STACK)) == 1
    assert found[-2:] == [END, "итог: ок"]
    names = {json.loads(line)["name"] for line in ctx.runner.lines.values()}
    assert {"/ai-geo-audit-db-1", "/ai-geo-audit-redis-1"} <= names  # подъём их завёл


def test_a188_copy_dir_removed_on_a_script_failure(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A188, первая строка (находка третьей 2026-11-30): сбой ОС после переименования — место
    кончилось на файле ревизии — каталог копии снят целиком: иначе каталог своего вида без
    ревизии ротация посчитала бы среди пяти; итог — «сбой скрипта» без текста ошибки."""
    real = ctx.files.write

    def write(path: Path, data: bytes, **kw: Any) -> None:
        if path.name == "revision":
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, data, **kw)

    monkeypatch.setattr(ctx.files, "write", write)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert listed(copies(ctx)) == []
    assert rows(log)[-1] == "итог: сбой скрипта — OSError"


def test_a188_db_volume_without_the_project_prefix_is_found(ctx: Any) -> None:
    """A188 (находка третьей 2026-11-30): у тома в конфиге имя без приставки проекта — фильтр
    `docker volume ls` по этому имени, точное сравнение; иначе «базы нет» и выкат без копии."""
    config = rec.prod_config(**base_images()).replace('"ai-geo-audit_db-data"', '"pgdata"')
    ctx.runner.answers["compose prod"] = (0, config)
    ctx.runner.volumes = [rec.volume_line("pgdata", "ai-geo-audit")]
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert len(listed(copies(ctx))) == 1
    assert FIRST not in rows(log)
    asked = [argv[4] for argv, _env in ctx.runner.calls if argv[:3] == ("docker", "volume", "ls")]
    assert "name=pgdata" in asked


@pytest.mark.parametrize(
    "spoil",
    [
        pytest.param(lambda cfg: cfg["services"]["db"].pop("volumes"), id="no-mounts"),
        pytest.param(lambda cfg: cfg["volumes"]["db-data"].update(name=""), id="empty-name"),
    ],
)
def test_a188_db_volume_not_in_the_config_is_a_refusal(ctx: Any, spoil: Any) -> None:
    """A188: тома базы в итоговом конфиге нет — отказ до изменений, копия не гадается."""
    config = json.loads(rec.prod_config(**base_images()))
    spoil(config)
    ctx.runner.answers["compose prod"] = (0, json.dumps(config, indent=2) + "\n")
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == "том базы в конфиге compose не найден — сверить файл"


def test_a188_db_start_time_limit_is_a_refusal(ctx: Any) -> None:
    """A188, третья строка: `start --wait` прежнего db упёрся в предел исполнителя — тот же
    отказ «db не поднимается», запуск назван сделанным."""
    ctx.runner.become([*rec.server_machine(), db_line(status="exited", health="unhealthy")])
    ctx.runner.answers["compose start db"] = tool.TimedOutError("docker compose: не уложилась")
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-2:] == [
        "отказ после изменений: сделано — запуск прежнего db для копии",
        f"итог: отказ — {DOWN}",
    ]


def test_a188_new_copy_kept_when_the_clock_went_back(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A188, первая строка (мелочь третьей 2026-11-30): часы назад — имя новой копии старше
    прежних; ротация её не снимает: остаются новая и четыре старших по имени."""
    own = [f"202611{day:02d}T000000000000Z-{'0' * 12}" for day in range(1, 6)]
    for name in own:
        (copies(ctx) / name).mkdir(parents=True)
        (copies(ctx) / name / "db.dump").write_bytes(rec.DUMP)
    early = f"20261001T000000000000Z-{rec.SHA[:12]}"
    monkeypatch.setattr(tool, "copy_name", lambda sha: early)
    code, _log = up(ctx, *GOOD)
    assert code == 0
    assert listed(copies(ctx)) == sorted([early, *own[1:]])


def test_fake_refuses_compose_without_images_like_compose(ctx: Any) -> None:
    """Находка третьей 2026-11-30: подставка судит окружение — вызов compose нашего стека с
    подстановками без образов в окружении получает отказ compose (проба 2026-11-30T15:12:49Z), а
    разбор без подстановок — нет; так держится и `revision`, и шаги будущих срезов."""
    exec_db = (*head(ctx), *IN_DB, DUMP_SH)
    assert ctx.runner.run(exec_db) == tool.Result(1, "", rec.NO_IMAGES)
    assert ctx.runner.run(exec_db, env={"BACKEND_IMAGE": "x"}) == tool.Result(1, "", rec.NO_IMAGES)
    plain = (*head(ctx), "config", "--no-interpolate", "--format", "json")
    assert ctx.runner.run(plain).code == 0


def test_a188_copy_dir_removed_on_an_interrupt(ctx: Any) -> None:
    """A188, первая строка (находка третьей 2026-11-30): обрыв `KeyboardInterrupt` во время копии
    — каталог копии снят, обрыв идёт дальше."""
    ctx.runner.dump = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        up(ctx, *GOOD)
    assert listed(copies(ctx)) == []


def test_a188_broken_copy_dir_is_not_counted_and_is_named(ctx: Any) -> None:
    """A188, первая строка (мелочь третьей 2026-11-30): каталог своего вида без `db.dump` —
    остаток оборванной копии — копией не считается: ротация его не считает и не снимает, строка
    хода его называет; копий с `db.dump` после новой — пять."""
    broken = f"20261031T000000000000Z-{'0' * 12}"
    (copies(ctx) / broken).mkdir(parents=True)
    (copies(ctx) / broken / ".db.dump.tmp").write_bytes(b"PGDMP half")
    own = [f"202611{day:02d}T000000000000Z-{'0' * 12}" for day in range(1, 6)]
    for name in own:
        (copies(ctx) / name).mkdir()
        (copies(ctx) / name / "db.dump").write_bytes(rec.DUMP)
    code, log = up(ctx, *GOOD)
    assert code == 0
    left = listed(copies(ctx))
    whole = [n for n in left if (copies(ctx) / n / "db.dump").is_file()]
    assert broken in left and len(whole) == 5 and own[0] not in left
    tail = "; старших копий снято 1; каталогов без копии 1 — разобрать руками"
    assert any(row.endswith(tail) for row in rows(log))


class Clock(datetime):
    """Часы с разным UTC и местным временем: UTC — 12:00, местное — на три часа позже."""

    @classmethod
    def now(cls, tz: Any = None) -> Any:
        moment = datetime(2026, 11, 30, 12, 0, 0, 1, tzinfo=UTC)
        local = moment.astimezone(timezone(timedelta(hours=3))).replace(tzinfo=None)
        return moment if tz is UTC else local


def test_a188_copy_name_in_utc(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A188 (мелочь третьей 2026-11-30): имя каталога копии — время UTC до микросекунд, а не
    местное; каталог копий `predeploy` — 700."""
    monkeypatch.setattr(tool, "datetime", Clock)
    code, _log = up(ctx, *GOOD)
    assert code == 0
    assert listed(copies(ctx)) == [f"20261130T120000000001Z-{rec.SHA[:12]}"]
    assert stat.S_IMODE(copies(ctx).stat().st_mode) == 0o700


def test_a188_revision_time_limit_is_not_read_and_the_copy_stays(ctx: Any) -> None:
    """A188, первая строка (мелочь третьей 2026-11-30): предел ревизии — тот же исход, что код не
    0: «ревизия не прочитана», копия остаётся, выкат идёт."""
    ctx.runner.answers["revision"] = tool.TimedOutError("docker compose: не уложилась в 30 с")
    code, log = up(ctx, *GOOD)
    assert code == 0
    names = listed(copies(ctx))
    assert len(names) == 1
    assert (copies(ctx) / names[0] / "revision").read_text(encoding="utf-8") == "не прочитана\n"
    assert any("ревизия не прочитана — psql, предел 30 с" in row for row in rows(log))


def test_a188_refusal_inside_the_copy_is_named_as_such(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A188, первая строка (мелочь третьей 2026-11-30): любой свой отказ внутри копии — с приставкой
    «копия не снята:», каталог копии снят."""

    def fail(*_args: Any) -> str:
        raise tool.RefusedError("иной отказ внутри копии (выдуман)")

    monkeypatch.setattr(tool, "version_text", fail)
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == "копия не снята: иной отказ внутри копии (выдуман)"
    assert listed(copies(ctx)) == []


def test_a188_running_db_not_yet_healthy_is_no_change(ctx: Any) -> None:
    """A188, третья строка (мелочь третьей 2026-11-30): db запущен, но ещё не здоров — `start
    --wait` ничего не меняет: не здоров и за предел — отказ до изменений, без «запуск прежнего
    db»."""
    ctx.runner.become([*rec.server_machine(), db_line(status="running", health="starting")])
    ctx.runner.answers["compose start db"] = (1, "", rec.START_UNHEALTHY)
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == DOWN


def test_up_help_names_what_this_version_does() -> None:
    """Мелочь третьей 2026-11-30: справка `up` — что выкат делает в этой версии."""
    said = tool.COMMANDS["up"][1]
    assert "копия базы" in said and "db и redis" in said and "стек не поднимает" not in said
    assert "migrate и подъём стека" in said


def test_inspect_format_asks_for_the_fields_the_records_carry() -> None:
    """Пункт 8 приёмки (решение ведущей 2026-12-01): формат `docker container inspect` скрипта
    просит ровно те поля, что несут записи снимка, и образ контейнера среди них (проба
    2026-12-01T08:44:34Z): иначе подставка отвечала бы полем, которого настоящий docker не даст."""
    asked = re.findall(r'"(\w+)":\{\{json', tool.INSPECT_FORMAT)
    record = json.loads(rec.inspect_line("ai-geo-audit-api-1", "ai-geo-audit", image="x"))
    assert asked == list(record) and "image" in asked


RESTORE = (*IN_DB, RESTORE_SH)


def test_a188_copy_read_whole_before_the_rename(ctx: Any) -> None:
    """A188, первая строка, сверх плана (решение ведущей 2026-12-01, по разведке 01.12): после кода
    0 и `PGDMP` копия читается целиком — `pg_restore -f /dev/null` в контейнере db, на входе —
    файл копии байт в байт; предел 300 с, образы окружением; `pg_dump` ждёт чужой замок не дольше
    10 с."""
    code, _log = up(ctx, *GOOD)
    assert code == 0
    assert calls_of(ctx, *RESTORE) == [((*head(ctx), *RESTORE), IMAGES, 300.0)]
    assert ctx.runner.restored == [rec.DUMP]
    assert "--lock-wait-timeout=10s" in DUMP_SH
    calls = [argv for argv, _env in ctx.runner.calls]
    assert calls.index((*head(ctx), *DUMP)) < calls.index((*head(ctx), *RESTORE))


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param((1, "", rec.RESTORE_TRUNCATED), id="truncated"),
        pytest.param((-9, "", ""), id="signal"),
        pytest.param((2, "", ""), id="two"),
    ],
)
def test_a188_copy_not_readable_is_a_refusal_before_the_raise(ctx: Any, answer: Any) -> None:
    """A188, первая строка, сверх плана: копия не читается целиком — отказ «копия не читается» до
    подъёма, текста ответа в нём нет; каталог копии снят, переименования не было."""
    ctx.runner.restore = answer
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == f"копия не читается: pg_restore — код {answer[0]} — запустить руками"
    assert listed(copies(ctx)) == []
    assert [op for op in ctx.files.ops if op[0] == "rename"] == []
    assert calls_of(ctx, *UP_BASE) == []


def test_a188_copy_read_time_limit_is_named_as_reading(ctx: Any) -> None:
    """A188, первая строка, сверх плана: чтение копии упёрлось в предел — отказ «копия не
    читается» с причиной исполнителя, каталог копии снят."""
    ctx.runner.restore = tool.TimedOutError(
        "docker compose: не уложилась в 300 с — повторить позже"
    )
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == "копия не читается: docker compose: не уложилась в 300 с — повторить позже"
    assert listed(copies(ctx)) == []
