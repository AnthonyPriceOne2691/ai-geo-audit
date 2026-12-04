"""Скрипт выката, сверка `deploy.py verify` (Ч1.6в-3, срез 1): девять сверок стека после выката —
здоровье, migrate, образы, ревизия, режим (A190, первая строка), окружение (A191), порты (A193,
первая строка), дерево (A183, вторая строка), сосед против снимка выката (A186, первая строка);
красные строки по причинам (A542); репетиция (A544); снимок выката кладёт `up` и сверяет `verify`
(A545). Машина — подставной исполнитель с записями проб (`deploy_records`); без Docker и без сети.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import (
    REVISION_SH,
    VERIFY_IMAGES,
    changed,
    make_ctx,
    stack_up,
    tool,
    verify_machine,
)
from test_deploy_history import canon
from test_deploy_raise import head, stack_ctx
from test_deploy_up import GOOD, changes, rows, up

#: Имена «задаёт владелец», что доходят до api, — по порядку блока «сервер» образца.
OWNERS = ("WEB_ADDRESS", "ALERT_TELEGRAM_BOT_TOKEN", "ALERT_TELEGRAM_CHAT_ID")
REACHED = [f"{name} дошёл до api" for name in OWNERS]
SAME = "общих 35, перезапусков 0, коды прежние; пропало 0, новых 0"
GREEN = [
    "здоровье: ок — здоровы 4 из 4",
    "migrate: ок",
    "образы: ок",
    "ревизия: ок — 0003",
    "режим: ок",
    "окружение: ок",
    *REACHED,
    "порты: ок",
    "дерево: ок — правок нет",
    f"снимок соседа с выката: {SAME}",
    "сверено строк: 9, красных: 0",
]
OTHERWISE = "compose читает иначе — `$`, кавычки, края или ` #`: поправь значение в файле"
UNEQUAL = "не совпадает с файлом сервера — нужен `up`"
#: `alembic heads` разовым контейнером — как проба А; образ — только с машины.
HEADS_RUN = ("docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only")
HEADS_RUN += ("--name", "ai-geo-audit-up-heads")
SERVICES = ("api", "web", "db", "redis", "migrate")
#: Адреса соседа с меткой A183 (спека, «Утечка через вывод»): поиск ловит и один адрес из двух.
MARK = "a183-mark"
MARKED = f"http://127.0.0.1:9101/{MARK}-1,http://127.0.0.1:9102/{MARK}-2"


def verify(ctx: Any, *argv: str) -> tuple[int, str]:
    """Код `deploy.py verify` и журнал хода; отказ разбора аргументов — его код и пустой журнал:
    до кода тесты краснеют на утверждении, а не на `SystemExit` (L199)."""
    ctx.out = io.StringIO()
    try:
        code = tool.main(["verify", *argv], ctx)
    except SystemExit as exc:
        return int(exc.code or 0), ""
    logs = sorted(ctx.paths.deploy_dir.glob("*-verify.log"))
    return code, logs[-1].read_text(encoding="utf-8") if logs else ""


def red_end(*topics: str) -> list[str]:
    """Две последние строки красной сверки."""
    return [
        f"сверено строк: 9, красных: {len(topics)}",
        f"итог: отказ — сверка красная: {', '.join(topics)} — нужен `up` или разбор",
    ]


def machine(ctx: Any) -> list[str]:
    return list(ctx.runner.lines.values())


def without(ctx: Any, name: str) -> None:
    """Машина без контейнера `name`."""
    ctx.runner.become([line for line in machine(ctx) if json.loads(line)["id"] != rec.cid(name)])


def neighbor_text(lines: list[str], codes: tuple[int, ...] = (401, 200)) -> str:
    """Запись снимка выката по записям машины, мимо кода: по sha256 имени Id, `StartedAt`,
    `RestartCount` и здоровье (без проверки — состояние), коды — по номеру адреса."""
    seen = {}
    for line in lines:
        raw = json.loads(line)
        if raw["labels"].get("com.docker.compose.project") == "ai-geo-audit":
            continue
        state = raw["state"]
        health = (state.get("Health") or {}).get("Status") or state["Status"]
        key = hashlib.sha256(raw["name"].lstrip("/").encode()).hexdigest()[:16]
        seen[key] = [raw["id"], state["StartedAt"], raw["restarts"], health]
    return canon({"codes": list(codes), "seen": seen})


def neighbor(ctx: Any) -> Path:
    return ctx.paths.deploy_dir / "neighbor.json"


def seed(ctx: Any, data: bytes, mode: int = 0o600) -> bytes:
    """Снимок выката до `verify` — байты как есть."""
    ctx.paths.deploy_dir.mkdir(mode=0o700, exist_ok=True)
    neighbor(ctx).write_bytes(data)
    neighbor(ctx).chmod(mode)
    return data


def fresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read: dict[str, str] | None = None, **over: str
) -> Any:
    """Машина после удачного выката (`verify_machine`) со снимком выката соседа того же вида."""
    made = make_ctx(tmp_path, monkeypatch)
    verify_machine(made, read, **over)
    seed(made, neighbor_text(rec.server_machine()).encode())
    return made


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return fresh(tmp_path, monkeypatch)


def edit_config(ctx: Any, key: str, service: str, var: str, value: str | None) -> None:
    """Переменная сервиса в ответе конфига (`compose prod` — без подстановок, `compose values` —
    с ними, `$` удвоен, как у compose); `None` — переменной нет."""
    code, text = ctx.runner.answers[key]
    config = json.loads(text)
    env = config["services"][service]["environment"]
    if value is None:
        env.pop(var)
    else:
        env[var] = value.replace("$", "$$") if key == "compose values" else value
    ctx.runner.answers[key] = (code, json.dumps(config, indent=2) + "\n")


def edit_live(ctx: Any, service: str, var: str = "", value: str | None = "", **fields: Any) -> None:
    """Наш контейнер не как в конфиге: переменная окружения (`None` — её нет) и поля записи."""
    key = rec.cid(f"ai-geo-audit-{service}-1")
    node = json.loads(ctx.runner.envs[key])
    if var:
        kept = [row for row in node["env"] if row.partition("=")[0] != var]
        node["env"] = kept + ([] if value is None else [f"{var}={value}"])
    ctx.runner.envs[key] = json.dumps(node | fields, separators=(",", ":"))


def untouched(ctx: Any, env_before: bytes, snap_before: bytes | None) -> None:
    """Сверка только читает (A542, «ничего не тронуто»): файл сервера и снимок выката прежние,
    команд, что меняют машину, нет — ревизия через сокет db и разовый `alembic heads` читают."""
    revision = (*head(ctx), "exec", "-T", "db", "sh", "-c", REVISION_SH)
    assert changes(ctx.runner.calls, allow=(revision, HEADS_RUN)) == []
    assert ctx.paths.env_file.read_bytes() == env_before
    assert (neighbor(ctx).read_bytes() if neighbor(ctx).exists() else None) == snap_before


def test_a190_nine_checks_green_after_a_good_deploy(ctx: Any) -> None:
    """A190 (первая строка), A191, A193 (первая строка), A183 (вторая строка), A186 (первая
    строка): после удачного выката — девять строк «ок» по порядку, имена «задаёт владелец», что
    дошли до api, — сразу за строкой окружения; итог «сверено строк: 9, красных: 0», код 0; в
    терминале — те же строки."""
    code, log = verify(ctx)
    assert code == 0
    assert rows(log) == ["verify: начало", *GREEN, "итог: ок"]
    assert ctx.out.getvalue() == log


def test_verify_only_reads_and_asks_the_environment_of_ours_by_id(ctx: Any) -> None:
    """Сверка только читает; окружение — только у Id наших контейнеров (снимок всех — без
    окружения); конфиг с подстановками и ревизия — с образами файла сервера окружением процесса,
    как у `up`; `alembic heads` — разовым контейнером без сети, только для чтения, образ migrate по
    ссылке конфига и только с машины (проба А)."""
    env_before, snap_before = ctx.paths.env_file.read_bytes(), neighbor(ctx).read_bytes()
    assert verify(ctx)[0] == 0
    untouched(ctx, env_before, snap_before)
    calls = ctx.runner.calls
    inspect = ("docker", "container", "inspect", "--format")
    asked = [set(argv[5:]) for argv, _env in calls if argv[:4] == inspect and ".Env" in argv[4]]
    assert asked == [{rec.cid(f"ai-geo-audit-{service}-1") for service in SERVICES}]
    interpolated = [
        env
        for argv, env in calls
        if argv[:2] == ("docker", "compose") and "--no-interpolate" not in argv
    ]
    assert interpolated == [VERIFY_IMAGES, VERIFY_IMAGES]
    runs = [argv for argv, _env in calls if argv[:2] == ("docker", "run")]
    assert runs == [(*HEADS_RUN, VERIFY_IMAGES["BACKEND_IMAGE"], "alembic", "heads")]


def unhealthy_api(ctx: Any) -> None:
    ctx.runner.become(changed(machine(ctx), "ai-geo-audit-api-1", health="unhealthy"))


def migrate_failed(ctx: Any) -> None:
    edit_live(ctx, "migrate", exit=1)


def no_log_format(ctx: Any) -> None:
    """Наложение потеряло `LOG_FORMAT` у migrate: нет ни в конфиге, ни в контейнере."""
    for key in ("compose prod", "compose values"):
        edit_config(ctx, key, "migrate", "LOG_FORMAT", None)
    edit_live(ctx, "migrate", "LOG_FORMAT", None)


def other_head(ctx: Any) -> None:
    ctx.runner.answers["heads"] = (0, "0004 (head)\n")


def two_heads(ctx: Any) -> None:
    ctx.runner.answers["heads"] = (0, rec.HEADS_TWO)


def api_port(ctx: Any) -> None:
    ports = {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8000"}]}
    ctx.runner.become(changed(machine(ctx), "ai-geo-audit-api-1", ports=ports))


def all_hosts(ctx: Any) -> None:
    ctx.runner.answers["ss"] = (0, rec.listening() + rec.web_listening("18100", "0.0.0.0"))


def nobody(ctx: Any) -> None:
    ctx.runner.answers["ss"] = (0, rec.listening())


def dirty_tree(ctx: Any) -> None:
    ctx.runner.git["status"] = tool.Result(0, rec.DIRTY, "")


def neighbor_restarted(ctx: Any) -> None:
    started = "2026-12-04T09:00:00.152063244Z"
    ctx.runner.become(changed(machine(ctx), "nb-alpha-api-1", started=started))


@pytest.mark.parametrize(
    ("spoil", "line"),
    [
        (unhealthy_api, "здоровье: отказ — api — unhealthy"),
        (migrate_failed, "migrate: отказ — вышел с кодом 1"),
        (no_log_format, "режим: отказ — у migrate нет LOG_FORMAT=json"),
        (other_head, "ревизия: отказ — ревизия базы не равна heads образа"),
        (two_heads, "ревизия: отказ — голов в образе 2 — нужна одна"),
        (api_port, "порты: отказ — у api опубликован порт"),
        (all_hosts, "порты: отказ — WEB_PORT слушает 0.0.0.0"),
        (nobody, "порты: отказ — WEB_PORT никто не слушает"),
        (dirty_tree, 'дерево: отказ — правки: deploy/deploy.py, "new file.txt"'),
        (
            neighbor_restarted,
            "снимок соседа с выката: общих 35, перезапусков 1, коды прежние; пропало 0, новых 0"
            " — красное: StartedAt 1",
        ),
    ],
    ids=[
        "unhealthy",
        "migrate-code",
        "mode",
        "revision",
        "two-heads",
        "api-port",
        "all-hosts",
        "nobody-listens",
        "tree",
        "neighbor-started",
    ],
)
def test_a542_a_line_per_cause_red_and_nothing_touched(
    ctx: Any, spoil: Callable[[Any], None], line: str
) -> None:
    """A542: по причине — строка с именем сервиса, имени файла сервера или пути, без значений;
    «сверка красная: <тема>», код 1; файл сервера, снимок выката и стек не тронуты."""
    env_before, snap_before = ctx.paths.env_file.read_bytes(), neighbor(ctx).read_bytes()
    spoil(ctx)
    code, log = verify(ctx)
    assert code == 1
    found = rows(log)
    assert line in found
    topic = "сосед" if line.startswith("снимок") else line.partition(":")[0]
    assert found[-2:] == red_end(topic)
    untouched(ctx, env_before, snap_before)


@pytest.mark.parametrize(
    ("spoil", "reasons", "topics"),
    [
        (lambda c: edit_live(c, "migrate", status="running"), "не вышел — running", ("migrate",)),
        (
            lambda c: without(c, "ai-geo-audit-migrate-1"),
            "контейнера migrate нет",
            ("migrate", "режим"),
        ),
    ],
    ids=["running", "gone"],
)
def test_a190_migrate_of_the_stack_exited_with_code_0(
    ctx: Any, spoil: Callable[[Any], None], reasons: str, topics: tuple[str, ...]
) -> None:
    """A190, сверка 2: контейнер migrate стека вышел с кодом 0 — не вышел или его нет — красная;
    без контейнера нет и режима migrate."""
    spoil(ctx)
    code, log = verify(ctx)
    assert code == 1
    assert f"migrate: отказ — {reasons}" in rows(log)
    assert rows(log)[-2:] == red_end(*topics)


def test_a190_missing_api_named_in_health_and_mode(ctx: Any) -> None:
    """A190, сверки 1 и 5: контейнера api нет — «нет контейнера» и режима api нет; строк «дошёл
    до api» нет."""
    without(ctx, "ai-geo-audit-api-1")
    code, log = verify(ctx)
    assert code == 1
    found = rows(log)
    assert "здоровье: отказ — api — нет контейнера" in found
    assert "режим: отказ — у api нет APP_ENV=prod; у api нет LOG_FORMAT=json" in found
    assert not [row for row in found if row.endswith("дошёл до api")]
    assert found[-2:] == red_end("здоровье", "режим")


def test_a190_none_of_ours_is_red_by_name_without_an_empty_inspect(ctx: Any) -> None:
    """A190, сверки 1, 2 и 5: нашего стека нет — ни одного нашего контейнера: красные строки
    здоровья, migrate и режима с именами, а не отказ разбора; окружение наших не спрашивается —
    `docker container inspect` без Id docker отказал бы кодом 1 (`rec.INSPECT_NO_ID`)."""
    for service in SERVICES:
        without(ctx, f"ai-geo-audit-{service}-1")
    code, log = verify(ctx)
    found = rows(log)
    assert code == 1
    missing = "; ".join(f"{service} — нет контейнера" for service in ("api", "db", "redis", "web"))
    assert f"здоровье: отказ — {missing}" in found
    assert "migrate: отказ — контейнера migrate нет" in found
    assert found[-2:] == red_end("здоровье", "migrate", "режим")
    inspect = ("docker", "container", "inspect", "--format")
    asked = [argv for argv, _env in ctx.runner.calls if argv[:4] == inspect and ".Env" in argv[4]]
    assert asked == []


def test_a190_health_set_from_the_config_not_a_list_in_code(ctx: Any) -> None:
    """A190, сверка 1: сервисы с проверкой здоровья — из итогового конфига; `disable` — не в
    счёте."""
    code, text = ctx.runner.answers["compose values"]
    config = json.loads(text)
    config["services"]["web"]["healthcheck"] = {"disable": True}
    ctx.runner.answers["compose values"] = (code, json.dumps(config))
    code, log = verify(ctx)
    assert code == 0
    assert "здоровье: ок — здоровы 3 из 3" in rows(log)


@pytest.mark.parametrize(
    ("spoil", "reasons"),
    [
        (
            lambda c: edit_live(c, "api", image="sha256:" + "0" * 64),
            "у api Id образа — не образ по ссылке конфига",
        ),
        (
            lambda c: c.runner.images.pop(VERIFY_IMAGES["BACKEND_IMAGE"]),
            "у api Id образа — не образ по ссылке конфига; "
            "у migrate Id образа — не образ по ссылке конфига",
        ),
    ],
    ids=["other-id", "not-on-machine"],
)
def test_a190_image_id_of_each_container_is_the_image_of_its_ref(
    ctx: Any, spoil: Callable[[Any], None], reasons: str
) -> None:
    """A190, сверка 3: Id образа нашего контейнера — Id образа по ссылке итогового конфига;
    образа по ссылке на машине нет — тоже красная."""
    spoil(ctx)
    code, log = verify(ctx)
    assert code == 1
    assert f"образы: отказ — {reasons}" in rows(log)
    assert rows(log)[-2:] == red_end("образы")


@pytest.mark.parametrize(
    ("key", "answer", "reason"),
    [
        ("heads", (0, ""), "голов в образе 0 — нужна одна"),
        ("heads", (1, ""), "alembic heads: код 1"),
        ("revision", (1, "", rec.REVISION_MISSING), "ревизия не прочитана — psql, код 1"),
    ],
    ids=["no-head", "heads-code", "not-read"],
)
def test_a190_revision_not_read_or_heads_empty_is_red_not_blank(
    ctx: Any, key: str, answer: tuple[Any, ...], reason: str
) -> None:
    """A190, сверка 4: ревизия не прочитана, `alembic heads` упал или голов нет — красная с одной
    причиной, а не пустая строка."""
    ctx.runner.answers[key] = answer
    code, log = verify(ctx)
    assert code == 1
    assert f"ревизия: отказ — {reason}" in rows(log)
    assert rows(log)[-2:] == red_end("ревизия")


@pytest.mark.parametrize(
    ("name", "written", "read"),
    [
        ("ALERT_TELEGRAM_BOT_TOKEN", "1234567:tok$en", "1234567:tok"),
        ("ALERT_TELEGRAM_BOT_TOKEN", "'1234567:tok$en'", "1234567:tok$en"),
        ("ALERT_TELEGRAM_CHAT_ID", " -1001234567", "-1001234567"),
        ("ALERT_TELEGRAM_CHAT_ID", "-1001234567 #чат тревог", "-1001234567"),
        ("WEB_ADDRESS", '"198.51.100.2"', "198.51.100.2"),
    ],
    ids=["dollar", "single-quotes", "edge", "comment", "double-quotes"],
)
def test_a191_compose_reads_the_file_otherwise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, written: str, read: str
) -> None:
    """A191 (решение ведущей 2026-12-04): разобранное compose равно окружению api, сырое значение
    файла — нет (проба Г: `$`, кавычки, края, ` #`) — красная «compose читает иначе», `up` не
    поможет; имени нет среди «дошёл до api», прочие — есть."""
    ctx = fresh(tmp_path, monkeypatch, {name: read}, **{name: written})
    code, log = verify(ctx)
    assert code == 1
    found = rows(log)
    assert f"окружение: отказ — у api значение {name} в файле сервера {OTHERWISE}" in found
    assert [row for row in found if row.endswith(" дошёл до api")] == [
        line for line in REACHED if not line.startswith(f"{name} ")
    ]
    assert found[-2:] == red_end("окружение")


@pytest.mark.parametrize(
    ("service", "var", "value", "name"),
    [
        ("api", "ALERT_TELEGRAM_CHAT_ID", "-1009999999", "ALERT_TELEGRAM_CHAT_ID"),
        ("api", "API_TRUSTED_PROXIES", "198.51.100.3", "WEB_ADDRESS"),
        ("api", "DATABASE_URL", "postgresql+asyncpg://app@db:5432/stale", "API_DATABASE_URL"),
        ("db", "POSTGRES_PASSWORD", "stale-password", "DB_PASSWORD"),
        ("api", "JWT_SECRET", None, "JWT_SECRET"),
    ],
    ids=["owner", "trusted-proxies", "database-url", "db-password", "missing"],
)
def test_a191_container_not_as_the_file_needs_up(
    ctx: Any, service: str, var: str, value: str | None, name: str
) -> None:
    """A191, первая строка: отпечаток окружения контейнера не равен отпечатку значения итогового
    конфига — «у <сервис> значение <ИМЯ> не совпадает с файлом сервера — нужен `up`», имя — файла
    сервера по карте конфига без подстановок; имени нет среди «дошёл до api»."""
    edit_live(ctx, service, var, value)
    code, log = verify(ctx)
    assert code == 1
    found = rows(log)
    assert f"окружение: отказ — у {service} значение {name} {UNEQUAL}" in found
    assert [row for row in found if row.endswith(" дошёл до api")] == [
        line for line in REACHED if not line.startswith(f"{name} ")
    ]


def test_a191_literal_of_compose_named_by_the_container_variable(ctx: Any) -> None:
    """A191 (спека, сверка 6): значение — литерал compose, имени файла в нём нет — имя переменной
    контейнера и «не совпадает с конфигом»."""
    edit_live(ctx, "api", "API_HOST", "127.0.0.1")
    code, log = verify(ctx)
    assert code == 1
    assert "окружение: отказ — у api значение API_HOST не совпадает с конфигом" in rows(log)


def test_a191_composite_value_compared_by_compose_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A191 (решение ведущей 2026-12-04): у составного значения сырого целого в файле нет —
    разобранное compose против окружения: равно — «ок», и строки «дошёл до api» у имени в нём нет;
    нет — «нужен `up`» с именами через запятую."""
    composite, both = "${WEB_ADDRESS:?адрес web},${EXTRA_PROXY}", "198.51.100.2,198.51.100.9"
    over = {"WEB_ADDRESS": '"198.51.100.2"', "EXTRA_PROXY": "198.51.100.9"}
    ctx = fresh(tmp_path, monkeypatch, {"WEB_ADDRESS": "198.51.100.2"}, **over)
    edit_config(ctx, "compose prod", "api", "API_TRUSTED_PROXIES", composite)
    edit_config(ctx, "compose values", "api", "API_TRUSTED_PROXIES", both)
    edit_live(ctx, "api", "API_TRUSTED_PROXIES", both)
    code, log = verify(ctx)
    shown = [row for row in GREEN if row != "WEB_ADDRESS дошёл до api"]
    assert (code, rows(log)) == (0, ["verify: начало", *shown, "итог: ок"])
    edit_live(ctx, "api", "API_TRUSTED_PROXIES", "198.51.100.2")
    code, log = verify(ctx)
    assert code == 1
    line = f"окружение: отказ — у api значение WEB_ADDRESS, EXTRA_PROXY {UNEQUAL}"
    assert line in rows(log)


def test_a191_other_names_compared_config_against_the_container_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Решение 2026-12-04: «compose читает иначе» — только у имён «задаёт владелец», что доходят
    до api; прочие — конфиг против контейнера: стек, где compose разобрал файл иначе, работает."""
    signing = "f6" * 32
    ctx = fresh(tmp_path, monkeypatch, {"JWT_SECRET": signing}, JWT_SECRET=f'"{signing}"')
    code, log = verify(ctx)
    assert (code, rows(log)) == (0, ["verify: начало", *GREEN, "итог: ок"])


def test_a191_environment_as_a_list_is_read_as_well(ctx: Any) -> None:
    """A191 (L52): `environment` конфига списком «ИМЯ=значение» — та же сверка."""
    for key in ("compose prod", "compose values"):
        code, text = ctx.runner.answers[key]
        config = json.loads(text)
        for item in config["services"].values():
            pairs = (item.get("environment") or {}).items()
            item["environment"] = [f"{name}={value}" for name, value in pairs]
        ctx.runner.answers[key] = (code, json.dumps(config))
    code, log = verify(ctx)
    assert (code, rows(log)) == (0, ["verify: начало", *GREEN, "итог: ок"])


def test_a183_values_not_in_output_journal_or_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A183: значений файла сервера и контейнеров нет ни в выводе, ни в журнале, ни в `.deploy/` —
    и в красной сверке; причины — именами, по сервисам и переменным по порядку. Поиск — по полному
    файлу (L276) и по метке A183 в `NEIGHBOR_HEALTH_URLS`."""
    ctx = fresh(
        tmp_path,
        monkeypatch,
        {"ALERT_TELEGRAM_CHAT_ID": "-1001234567"},
        ALERT_TELEGRAM_CHAT_ID="-1001234567 #чат",
        NEIGHBOR_HEALTH_URLS=MARKED,
    )
    ctx.probe.codes = dict(zip(MARKED.split(","), (401, 200), strict=True))
    signing = "f6" * 32
    stale = {"DATABASE_URL": "postgresql+asyncpg://app@db:5432/stale-a183", "JWT_SECRET": signing}
    for var, value in stale.items():
        edit_live(ctx, "api", var, value)
    edit_live(ctx, "db", "POSTGRES_PASSWORD", "g7" * 24)
    code, log = verify(ctx)
    assert code == 1
    assert rows(log)[6] == (
        f"окружение: отказ — у api значение ALERT_TELEGRAM_CHAT_ID в файле сервера {OTHERWISE}; "
        f"у api значение API_DATABASE_URL {UNEQUAL}; у api значение JWT_SECRET {UNEQUAL}; "
        f"у db значение DB_PASSWORD {UNEQUAL}"
    )
    assert sorted(set(ctx.probe.urls)) == MARKED.split(",")
    written = tool.read_env(ctx.files, ctx.paths.env_file).values
    secrets = [*written.values(), *stale.values(), "g7" * 24, "-1001234567"]
    secrets += [*MARKED.split(","), MARK]
    files = [p for p in ctx.paths.deploy_dir.iterdir() if p.is_file() and p.name != "lock"]
    texts = [log, ctx.out.getvalue(), *(p.read_text(encoding="utf-8") for p in files)]
    assert [s for s in secrets if len(s) >= 8 and any(s in text for text in texts)] == []


@pytest.mark.parametrize(
    ("ports", "listening", "reasons"),
    [
        (
            {"8080/tcp": [{"HostIp": "", "HostPort": "18100"}]},
            rec.web_listening("18100", "0.0.0.0"),
            "web опубликован на 0.0.0.0; WEB_PORT слушает 0.0.0.0",
        ),
        (
            {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18101"}]},
            rec.web_listening("18101"),
            "web — не на WEB_PORT; WEB_PORT никто не слушает",
        ),
        ({}, "", "у web порт не опубликован; WEB_PORT никто не слушает"),
        (
            {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18100"}]},
            rec.web_listening("18100") + rec.web_listening("18100", "[::]"),
            "WEB_PORT слушает [::]",
        ),
    ],
    ids=["all-hosts", "other-port", "not-published", "ipv6-all-hosts"],
)
def test_a193_web_only_on_the_loop_and_web_port(
    ctx: Any, ports: dict[str, Any], listening: str, reasons: str
) -> None:
    """A193, первая строка: порт опубликован только у web, на `127.0.0.1` и `WEB_PORT` файла
    сервера; на хосте его слушает только петля."""
    ctx.runner.become(changed(machine(ctx), "ai-geo-audit-web-1", ports=ports))
    ctx.runner.answers["ss"] = (0, rec.listening() + listening)
    code, log = verify(ctx)
    assert code == 1
    assert f"порты: отказ — {reasons}" in rows(log)
    assert rows(log)[-2:] == red_end("порты")


def test_a193_web_port_on_the_ipv6_loop_too_is_fine(ctx: Any) -> None:
    """A193: `WEB_PORT` слушает и `[::1]` — тоже петля."""
    loops = rec.web_listening("18100") + rec.web_listening("18100", "[::1]")
    ctx.runner.answers["ss"] = (0, rec.listening() + loops)
    code, log = verify(ctx)
    assert (code, "порты: ок" in rows(log)) == (0, True)


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        (
            lambda c: c.runner.envs.pop(rec.cid("ai-geo-audit-api-1")),
            "docker container inspect: код 1 — запустить руками",
        ),
        (
            lambda c: c.runner.envs.update({rec.cid("ai-geo-audit-api-1"): "{"}),
            "ответ docker container inspect не разобран — сверить версию docker с записями тестов",
        ),
        (
            lambda c: c.runner.answers.update({"compose values": (1, "")}),
            "docker compose config: код 1 — запустить руками",
        ),
        (
            lambda c: c.runner.answers.update({"compose values": (0, "[]\n")}),
            "ответ docker compose config не разобран — сверить с записями тестов",
        ),
    ],
    ids=["inspect-code", "inspect-form", "config-code", "config-form"],
)
def test_verify_machine_not_read_is_a_refusal_before_lines(
    ctx: Any, spoil: Callable[[Any], None], why: str
) -> None:
    """Машина не прочитана — отказ до строк сверки, с причиной без значений."""
    spoil(ctx)
    code, log = verify(ctx)
    assert (code, rows(log)) == (1, ["verify: начало", f"итог: отказ — {why}"])


def test_a544_rehearsal_outside_ci_refused_before_the_first_command(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A544: `verify --rehearsal` без `GITHUB_ACTIONS=true` — отказ до первой команды, как у `up
    --rehearsal` (A400)."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    code, log = verify(ctx, "--rehearsal")
    assert code == 1
    assert rows(log) == [
        "verify: начало",
        "итог: отказ — вход: режим репетиции — только на машине джобы CI",
    ]
    assert ctx.runner.calls == []


@pytest.mark.parametrize(
    ("argv", "code", "line"),
    [
        (("--rehearsal",), 0, "образы: ок"),
        (
            (),
            1,
            "образы: отказ — у api ссылка образа не по дайджесту; у migrate ссылка образа не по "
            "дайджесту; у web ссылка образа не по дайджесту",
        ),
    ],
    ids=["rehearsal", "without-flag"],
)
def test_a544_tag_of_the_run_only_in_rehearsal_on_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...], code: int, line: str
) -> None:
    """A544: на машине CI ссылки backend и web в файле сервера — метки `<путь>:<SHA>`: с
    `--rehearsal` сверка 3 «ок», без флага — красная по образам, код 1."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    tags = {"BACKEND_IMAGE": f"ghcr.io/example-owner/ai-geo-audit-backend:{rec.SHA}"}
    tags["WEB_IMAGE"] = f"ghcr.io/example-owner/ai-geo-audit-web:{rec.SHA}"
    ctx = fresh(tmp_path, monkeypatch, **tags)
    found_code, log = verify(ctx, *argv)
    assert (found_code, line in rows(log)) == (code, True)


def test_verify_during_a_foreign_up_is_refused_at_once(ctx: Any) -> None:
    """Замок `.deploy/lock` (спека, вопрос 5): `verify` во время чужого `up` — отказ сразу, ни
    одной команды."""
    ctx.paths.deploy_dir.mkdir(exist_ok=True)
    fd, _ = ctx.files.lock(ctx.paths.deploy_dir / "lock")
    try:
        code, log = verify(ctx)
    finally:
        ctx.files.unlock(fd)
    assert code == 1
    assert rows(log)[-1].startswith(f"итог: отказ — идёт выкат: процесс {os.getpid()} с ")
    assert ctx.runner.calls == []


@pytest.fixture
def deployed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return stack_ctx(tmp_path, monkeypatch)


def test_a545_up_puts_the_snapshot_right_after_its_neighbor_line(deployed: Any) -> None:
    """A545: удачный `up` кладёт `.deploy/neighbor.json` сразу за строкой «снимок соседа за up»:
    по sha256 имени Id, `StartedAt`, `RestartCount`, здоровье, коды — по номеру адреса;
    каноническая запись, 600; ни имён, ни адресов."""
    code, log = up(deployed, *GOOD)
    assert code == 0
    path = neighbor(deployed)
    assert path.is_file() and stat.S_IMODE(path.stat().st_mode) == 0o600
    text = path.read_text(encoding="utf-8")
    assert text == neighbor_text(rec.server_machine())
    assert [part for part in ("127.0.0.1", "9101", "nb-alpha", "http") if part in text] == []
    found, ops = rows(log), deployed.files.ops
    at = next(i for i, row in enumerate(found) if row.startswith("снимок соседа за up: "))
    log_path = str(sorted(deployed.paths.deploy_dir.glob("*-up.log"))[-1])
    appends = [i for i, op in enumerate(ops) if op == ("append", log_path)]
    writes = [i for i, op in enumerate(ops) if op == ("write", str(path))]
    assert len(writes) == 1 and appends[at] < writes[0] < appends[at + 1]


def test_a545_up_puts_the_snapshot_after_its_raise_not_before(deployed: Any) -> None:
    """A545: в файл `up` кладёт снимок соседа «после» подъёма, а не «до»: за время `up` у соседа
    появился контейнер — он в файле; новый контейнер — не красное (находка третьей 2026-12-04: во
    всех тестах `up` сосед не менялся, снимки «до» и «после» были равны)."""
    new = rec.inspect_line("nb-gamma-api-1", "nb-gamma")

    def stack_and_new() -> None:
        stack_up(deployed)
        deployed.runner.become([*deployed.runner.lines.values(), new])

    deployed.runner.on_up = stack_and_new
    assert up(deployed, *GOOD)[0] == 0
    text = neighbor(deployed).read_text(encoding="utf-8")
    assert text == neighbor_text([*rec.server_machine(), new])


def test_a545_red_before_after_leaves_the_previous_snapshot(
    deployed: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A545: красное «до/после» `up` файл не трогает — остаётся прежний."""
    old = seed(deployed, neighbor_text(rec.server_machine(), (500, 500)).encode())
    real, seen = tool.neighbor_snapshot, []

    def shot(made: Any, urls: str) -> Any:
        seen.append(urls)
        if len(seen) == 4:  # снимок после — у соседа перезапуск
            made.runner.become(changed(rec.server_machine(), "nb-alpha-api-1", restarts=1))
        return real(made, urls)

    monkeypatch.setattr(tool, "neighbor_snapshot", shot)
    assert up(deployed, *GOOD)[0] == 1
    assert neighbor(deployed).read_bytes() == old


def test_a545_refusal_before_the_neighbor_line_leaves_the_previous_snapshot(
    deployed: Any,
) -> None:
    """A545: отказ `up` до строки «снимок соседа за up» файл не трогает."""
    old = seed(deployed, neighbor_text(rec.server_machine(), (500, 500)).encode())
    deployed.runner.answers["run migrate"] = (1, "", rec.RUN_MIGRATE_FAILED)
    assert up(deployed, *GOOD)[0] == 1
    assert neighbor(deployed).read_bytes() == old


def test_a545_verify_after_up_against_the_snapshot_of_the_deploy(deployed: Any) -> None:
    """A545: `up`, затем `verify` — сосед тот же: «снимок соседа с выката: общих N, перезапусков
    0, коды прежние; пропало 0, новых 0»."""
    assert up(deployed, *GOOD)[0] == 0
    verify_machine(deployed)
    code, log = verify(deployed)
    assert (code, f"снимок соседа с выката: {SAME}" in rows(log)) == (0, True)


@pytest.mark.parametrize(
    ("spoil", "line"),
    [
        (
            lambda c: seed(c, neighbor_text(rec.server_machine(), (401,)).encode()),
            f"адресов соседа другое число — коды сверены за время verify; снимок соседа: {SAME}",
        ),
        (
            lambda c: neighbor(c).unlink(),
            f"снимка выката нет — сосед сверен за время verify; снимок соседа: {SAME}",
        ),
    ],
    ids=["other-count", "no-snapshot"],
)
def test_a545_other_count_or_no_snapshot_compared_within_verify(
    ctx: Any, spoil: Callable[[Any], None], line: str
) -> None:
    """A545: адресов другое число — контейнеры против файла, коды — начала и конца сверки; файла
    нет — оба снимка сверки; само «другое число» и «нет» не красные."""
    spoil(ctx)
    code, log = verify(ctx)
    assert (code, line in rows(log)) == (0, True)


def one_address(ctx: Any) -> None:
    """Снимок выката с одним кодом — адресов соседа другое число, чем в файле сервера."""
    seed(ctx, neighbor_text(rec.server_machine(), (401,)).encode())


def one_address_restarted(ctx: Any) -> None:
    """Снимок выката с одним кодом, у соседа перезапуск до `verify`."""
    one_address(ctx)
    neighbor_restarted(ctx)


def first_code_changed(ctx: Any) -> None:
    ctx.probe.codes[next(iter(ctx.probe.codes))] = 500


@pytest.mark.parametrize(
    ("spoil", "during", "line"),
    [
        (
            lambda c: neighbor(c).unlink(),
            neighbor_restarted,
            "снимка выката нет — сосед сверен за время verify; снимок соседа: общих 35,"
            " перезапусков 1, коды прежние; пропало 0, новых 0 — красное: StartedAt 1",
        ),
        (
            one_address,
            first_code_changed,
            "адресов соседа другое число — коды сверены за время verify; снимок соседа: общих 35,"
            " перезапусков 0, кодов изменилось 1; пропало 0, новых 0 — красное: коды адресов 1",
        ),
        (
            one_address_restarted,
            None,
            "адресов соседа другое число — коды сверены за время verify; снимок соседа: общих 35,"
            " перезапусков 1, коды прежние; пропало 0, новых 0 — красное: StartedAt 1",
        ),
    ],
    ids=["no-snapshot", "other-count-codes", "other-count-containers"],
)
def test_a545_change_within_verify_without_the_snapshot_or_at_another_count_is_red(
    ctx: Any,
    monkeypatch: pytest.MonkeyPatch,
    spoil: Callable[[Any], None],
    during: Callable[[Any], None] | None,
    line: str,
) -> None:
    """A545: файла снимка нет — сосед сверен снимками начала и конца `verify`; адресов другое
    число — контейнеры против файла, коды — начала и конца сверки: смена за время `verify` —
    красная. `during` меняет машину на втором снимке — в конце сверки, до настоящего снимка
    (находка третьей 2026-12-04: зелёный путь не отличал, что с чем сверено)."""
    spoil(ctx)
    real, calls = tool.neighbor_snapshot, []

    def shot(made: Any, urls: str) -> Any:
        calls.append(urls)
        if len(calls) == 2 and during is not None:
            during(made)
        return real(made, urls)

    monkeypatch.setattr(tool, "neighbor_snapshot", shot)
    code, log = verify(ctx)
    assert (code, line in rows(log), len(calls)) == (1, True, 2)
    assert rows(log)[-2:] == red_end("сосед")


def as_dir(ctx: Any) -> None:
    neighbor(ctx).unlink()
    neighbor(ctx).mkdir()


def unreadable(ctx: Any) -> None:
    """Чтение файла снимка падает иной ошибкой ОС, чем «нет файла» и «не обычный файл»."""
    read = ctx.files.read

    def failing(path: Path) -> Any:
        if path == neighbor(ctx):
            raise PermissionError(13, "Permission denied")
        return read(path)

    ctx.files.read = failing


GOOD_SNAPSHOT = neighbor_text(rec.server_machine())
#: Ключ снимка — 16 знаков hex, строка — четыре поля своего вида (находка третьей 2026-12-04).
K, ROW = "0123456789abcdef", ["i", "s", 0, "h"]


def snapshot_of(seen: dict[str, Any], codes: tuple[Any, ...] = (401, 200)) -> Callable[[Any], Any]:
    """Снимок выката — каноническая запись с полями `seen` и `codes`."""
    return lambda c: seed(c, canon({"codes": list(codes), "seen": seen}).encode())


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        (lambda c: seed(c, GOOD_SNAPSHOT.encode(), 0o640), "права шире 600 — chmod 600"),
        (lambda c: setattr(c, "owner", os.getuid() + 1), "владелец не root — chown root"),
        (lambda c: seed(c, b"\xff\n"), "не UTF-8"),
        (lambda c: seed(c, b"{\n"), "не JSON"),
        (
            lambda c: seed(c, json.dumps(json.loads(GOOD_SNAPSHOT), indent=1).encode()),
            "не каноническая запись",
        ),
        (
            lambda c: seed(c, canon({"codes": [401], "seen": {}, "x": 1}).encode()),
            "поля не того вида",
        ),
        (
            lambda c: seed(
                c, canon({"codes": [401], "seen": {"nb-alpha": ["i", "s", 0, "h"]}}).encode()
            ),
            "поля не того вида",
        ),
        (as_dir, "neighbor.json — не обычный файл"),
        (lambda c: seed(c, canon({"codes": ["401"], "seen": {}}).encode()), "поля не того вида"),
        (unreadable, "PermissionError"),
        # Вид записи — каждым условием (находка третьей 2026-12-04): ключ в 15 и 17 знаков hex,
        # строка из трёх и пяти полей, `True` вместо числа у кода и у `RestartCount`.
        (snapshot_of({K[:-1]: ROW}), "поля не того вида"),
        (snapshot_of({K + "0": ROW}), "поля не того вида"),
        (snapshot_of({K: ROW[:3]}), "поля не того вида"),
        (snapshot_of({K: [*ROW, "x"]}), "поля не того вида"),
        (snapshot_of({}, (True, 200)), "поля не того вида"),
        (snapshot_of({K: ["i", "s", True, "h"]}), "поля не того вида"),
    ],
    ids=[
        "mode",
        "owner",
        "utf8",
        "json",
        "indent",
        "fields",
        "key",
        "dir",
        "codes",
        "oserror",
        "key-15",
        "key-17",
        "row-3",
        "row-5",
        "code-bool",
        "restarts-bool",
    ],
)
def test_a545_snapshot_not_read_strictly_is_red(
    ctx: Any, spoil: Callable[[Any], None], why: str
) -> None:
    """A545: файл снимка не читается строго, как история (A422): свой обычный файл, владелец, 600,
    UTF-8, каноническая запись своих полей — иначе красная «снимок выката не прочитан —
    <причина>»."""
    spoil(ctx)
    code, log = verify(ctx)
    assert code == 1
    assert f"снимок выката не прочитан — {why}" in rows(log)
    assert rows(log)[-2:] == red_end("сосед")


@pytest.mark.parametrize(
    "mode", [0o640, 0o620, 0o610, 0o604, 0o602, 0o601], ids=lambda mode: f"{mode:o}"
)
def test_a545_snapshot_wider_than_600_by_any_one_bit_is_red(ctx: Any, mode: int) -> None:
    """A545: права снимка шире 600 любым одним битом группы или прочих — красная «снимок выката не
    прочитан — права шире 600 — chmod 600»; по биту на случай, как у истории (A422): каждый ломает
    одно условие сверки (находка третьей 2026-12-04)."""
    seed(ctx, GOOD_SNAPSHOT.encode(), mode)
    code, log = verify(ctx)
    assert code == 1
    assert "снимок выката не прочитан — права шире 600 — chmod 600" in rows(log)
    assert rows(log)[-2:] == red_end("сосед")
