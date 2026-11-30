"""Скрипт выката, копия базы перед подъёмом `deploy.py up` (Ч1.6в-2а, срез 1): A188 — копия
`pg_dump -Fc` суперпользователем образа через сокет контейнера db, файл 600 с момента создания,
переименование после кода 0 и начала `PGDMP`, ревизия рядом, пять копий только в своём каталоге;
первый выкат без тома; остановленный db — прежним контейнером; том без контейнера db — отказ до
изменений. Машина — подставной исполнитель с записями пробы (`deploy_records`); без Docker и
без сети."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import (
    DUMP_SH,
    IN_DB,
    START_DB,
    base_images,
    make_ctx,
    server_values,
    tool,
    write_env,
)
from test_deploy_up import END, GOOD, NO_PREVIOUS, PATH, PINNED, STARTS, TAGGED, refusal, rows, up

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


def db_line(**state: Any) -> str:
    return rec.inspect_line("ai-geo-audit-db-1", "ai-geo-audit", **state)


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Сервер с нашим стеком: том базы есть, db запущен и здоров, api тоже; файл сервера после
    прежнего выката; реестр отдаёт образы флагов."""
    made = make_ctx(tmp_path, monkeypatch)
    made.runner.become(rec.server_machine() + rec.ours())
    for role, tagged in TAGGED.items():
        made.runner.images[tagged] = (0, rec.repo_digests(PINNED[role]))
    write_env(made, server_values())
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
    запущен — стек и файл сервера не тронуты."""
    old = [f"202611{day:02d}T000000000000Z-{'0' * 12}" for day in range(1, 7)]
    for name in old:
        (copies(ctx) / name).mkdir(parents=True)
    ctx.runner.dump = dump
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == f"копия не снята: {reason}"
    assert listed(copies(ctx)) == old


def test_a188_more_than_five_copies_the_oldest_removed_only_own(ctx: Any) -> None:
    """A188, первая строка: копий больше пяти — после удачной новой снимаются старшие, только
    свои по виду имени — целиком; чужие каталоги, и с началом имени как у своих, и чужой файл в
    каталоге копий не тронуты."""
    own = [f"202611{day:02d}T000000000000Z-{'0' * 12}" for day in range(1, 7)]
    for name in own:
        (copies(ctx) / name).mkdir(parents=True)
        (copies(ctx) / name / "db.dump").write_bytes(rec.DUMP)
    foreign = ["manual-2026-11-01", f"20261101T000000000000Z-{'0' * 12}-keep", "notes.txt"]
    for name in foreign[:2]:
        (copies(ctx) / name).mkdir()
    (copies(ctx) / foreign[2]).write_text("чужое\n", encoding="utf-8")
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
    файлом сервера и прежними образами (без `up`: тот пересоздал бы db), предел 180 с; затем
    копия."""
    ctx.runner.become([*rec.server_machine(), db_line(**state)])
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert calls_of(ctx, *START) == [((*head(ctx), *START), IMAGES, 210.0)]
    found = rows(log)
    started = found.index("db не был здоров — запущен прежний контейнер, здоров")
    assert started < next(i for i, row in enumerate(found) if row.startswith("копия базы: 2"))
    assert not any(argv[-2:] == ("up", "db") for argv, _env in ctx.runner.calls)


def test_a188_db_not_starting_is_a_refusal_naming_what_to_look_at(ctx: Any) -> None:
    """A188, третья строка: db не поднялся — отказ «копию снять нельзя: db не поднимается» и что
    смотреть; копии нет; запуск прежнего db назван сделанным."""
    ctx.runner.become([*rec.server_machine(), db_line(status="exited", health="unhealthy")])
    ctx.runner.answers["compose start db"] = (1, "", rec.START_UNHEALTHY)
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


def test_a188_copy_dir_name_taken_is_a_refusal(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """L183: имя каталога копии занято — отказ до копии, чужой каталог не тронут."""
    name = f"20261130T120000000000Z-{rec.SHA[:12]}"
    monkeypatch.setattr(tool, "copy_name", lambda sha: name, raising=False)
    (copies(ctx) / name).mkdir(parents=True)
    (copies(ctx) / name / "db.dump").write_bytes(b"PGDMP prior\n")
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == f"каталог копии уже есть: {name} — повторить up"
    assert (copies(ctx) / name / "db.dump").read_bytes() == b"PGDMP prior\n"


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


def test_copy_names_the_deploy_sha_and_the_previous_image_lines(ctx: Any) -> None:
    """Сверх плана (решение ведущей 2026-11-30, по разведке 2026-11-30): рядом с копией — файл
    версии: SHA выката целиком и прежние строки образов файла сервера, к какой версии кода
    копия; 600; других значений файла сервера в нём нет."""
    prior = {
        "BACKEND_IMAGE": f"{PATH}-backend@sha256:{'11' * 32}",
        "WEB_IMAGE": f"{PATH}-web@sha256:{'22' * 32}",
    }
    write_env(ctx, server_values(**prior))
    code, _log = up(ctx, *GOOD)
    assert code == 0
    names = listed(copies(ctx))
    assert len(names) == 1
    kept = copies(ctx) / names[0] / "version"
    text = kept.read_text(encoding="utf-8") if kept.is_file() else ""
    assert text.splitlines()[1:] == [
        f"UP_SHA={rec.SHA}",
        f"BACKEND_IMAGE={prior['BACKEND_IMAGE']}",
        f"WEB_IMAGE={prior['WEB_IMAGE']}",
    ]
    assert text.startswith("# ")
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    others = [v for k, v in server_values().items() if k not in prior and len(v) > 6]
    assert [value for value in others if value in text] == []
