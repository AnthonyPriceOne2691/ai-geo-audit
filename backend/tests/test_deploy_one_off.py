"""Скрипт выката, разовый старт `deploy.py up` и том базы (6в-2б, срез 3): `compose run --rm -T
--no-deps` у сервиса с `depends_on: db` заводит именованный том базы (проба Г, CI 46899919472), и
первый выкат видел «том есть, контейнера нет»; со сбросом `depends_on: !reset []` третьим файлом
томов нет (проба Д, CI 46904191776; решение ведущей 2026-12-02). Том базы `up` не снимает ни при
каком условии. Машина — подставной исполнитель по записям проб; без Docker и без сети."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
import yaml
from deploy_fakes import RESET, ROOT, ComposeLoader
from test_deploy_raise import FIRST, IMAGES, NO_DB, stack_ctx
from test_deploy_up import GOOD, STARTS, refusal, rows, up


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return stack_ctx(tmp_path, monkeypatch)


#: Файл сброса разового старта — третий `--file` только у разового `run` migrate и api (пробы Г
#: и Д; решение ведущей 2026-12-02); том базы проекта.
RESET_FILE = "deploy/one-off-start.yml"
OUR_VOLUME = "ai-geo-audit_db-data"
OURS_TWO = ("docker-compose.yml", "docker-compose.prod.yml")


def files_of(argv: tuple[str, ...]) -> list[str]:
    """Файлы команды compose — значения `--file` по порядку."""
    return [argv[at + 1] for at, arg in enumerate(argv) if arg == "--file"]


def our_volumes(ctx: Any) -> list[str]:
    """Тома проекта `ai-geo-audit` подставной машины — по именам."""
    found = [json.loads(line) for line in ctx.runner.volumes]
    return [row["name"] for row in found if row["project"] == "ai-geo-audit"]


def first_deploy(ctx: Any) -> Any:
    """Чистый сервер: своего стека и тома базы нет."""
    ctx.runner.become(rec.server_machine())
    ctx.runner.volumes = []
    return ctx


def one_off_run(ctx: Any, service: str, files: tuple[str, ...]) -> tuple[str, ...]:
    """Команда разового старта ядра над файлами `files` каталога сервиса."""
    named = [arg for name in files for arg in ("--file", str(ctx.paths.service / name))]
    run = ("run", "--rm", "-T", "--no-deps", "--name", f"ai-geo-audit-up-{service}", service)
    head = ("docker", "compose", "--project-name", "ai-geo-audit", *named)
    return (*head, *run, "python", "-m", "ai_geo_audit.ops.config_check", service)


@pytest.mark.parametrize(
    ("service", "files", "made"),
    [
        pytest.param("migrate", OURS_TWO, [OUR_VOLUME], id="migrate"),
        pytest.param("api", OURS_TWO, [OUR_VOLUME], id="api"),
        pytest.param("migrate", (*OURS_TWO, RESET_FILE), [], id="migrate-сброс"),
        pytest.param("api", (*OURS_TWO, RESET_FILE), [], id="api-сброс"),
        pytest.param("redis", OURS_TWO, [], id="без-зависимостей"),
    ],
)
def test_fake_compose_run_makes_the_dependency_volume_as_on_the_runner(
    ctx: Any, service: str, files: tuple[str, ...], made: list[str]
) -> None:
    """Подставной исполнитель — по записям раннера: `compose run --no-deps` у сервиса с
    `depends_on: db` заводит именованный том базы (проба Г, CI 46899919472, compose 2.38.2), со
    сбросом `depends_on: !reset []` — ни одного (проба Д, CI 46904191776), у сервиса без
    зависимостей и без своего тома — ни одного."""
    if RESET_FILE in files:  # до правки файла нет: красное — на утверждении (L199)
        assert (ROOT / RESET_FILE).is_file(), RESET_FILE
    first_deploy(ctx).runner.answers["start redis"] = (0, "")
    ctx.runner.run(one_off_run(ctx, service, files), env=IMAGES)
    assert our_volumes(ctx) == made


def test_one_off_start_file_holds_only_the_depends_on_reset() -> None:
    """Страж вида файла разового старта (условие третьей, решение ведущей 2026-12-02): правила
    `--prod` (A73, A87, A89, `prod_rules` в `up`) судят два наших файла, а третий ложится поверх
    боевого наложения и им не виден — в нём ровно сброс `depends_on` у migrate и api."""
    path = ROOT / RESET_FILE
    assert path.is_file(), RESET_FILE
    found = yaml.load(path.read_text(encoding="utf-8"), Loader=ComposeLoader)
    assert found == {"services": {"migrate": {"depends_on": RESET}, "api": {"depends_on": RESET}}}


@pytest.mark.parametrize("first", [True, False], ids=["первый-выкат", "повтор"])
def test_three_compose_files_only_in_the_one_off_run(ctx: Any, first: bool) -> None:
    """Условие третьей (решение ведущей 2026-12-02): файл сброса — только у разового `run`
    migrate и api; у прочих команд compose `up` — `config`, `exec` в db, `start`, подъём db и
    redis, разовый migrate и подъём стека — ровно два наших файла: боевой подъём идёт с порядком
    `depends_on`."""
    code, _log = up(first_deploy(ctx) if first else ctx, *GOOD)
    assert code == 0
    two = [str(ctx.paths.service / name) for name in OURS_TWO]
    composes = [argv for argv, _env in ctx.runner.calls if argv[:2] == ("docker", "compose")]
    once = ["ai_geo_audit.ops.config_check" in argv for argv in composes]
    reset = str(ctx.paths.service / RESET_FILE)
    started = [files_of(argv) for argv, one in zip(composes, once, strict=True) if one]
    assert started == [[*two, reset]] * 2
    rest = [files_of(argv) for argv, one in zip(composes, once, strict=True) if not one]
    assert len(rest) > 3
    assert all(files == two for files in rest)


def test_first_start_refused_on_a_first_deploy_leaves_no_db_volume(ctx: Any) -> None:
    """Решение ведущей 2026-12-02 (пробы Г и Д): разовый старт отказал на первом выкате — тома
    проекта нет, строка «не тронуты» верна; том базы `up` не снимает — разовый старт его и не
    заводит."""
    first_deploy(ctx).runner.answers["start migrate"] = (1, "", rec.CONFIG_INVALID)
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said.startswith("разовый старт migrate: ")
    assert our_volumes(ctx) == []
    assert not [argv for argv, _env in ctx.runner.calls if argv[1:3] == ("volume", "rm")]


def test_up_after_a_refused_first_start_is_a_first_deploy(ctx: Any) -> None:
    """Повтор `up` после отказа разового старта на первом выкате — снова первый выкат, а не «том
    базы есть, контейнера db нет»: пустого тома разовый старт не оставил."""
    first_deploy(ctx).runner.answers["start migrate"] = (1, "", rec.CONFIG_INVALID)
    assert up(ctx, *GOOD)[0] == 1
    ctx.runner.answers["start migrate"] = (0, rec.config_good("migrate", 31))
    code, log = up(ctx, *GOOD)
    assert (code, FIRST in rows(log), NO_DB in rows(log)) == (0, True, False)
