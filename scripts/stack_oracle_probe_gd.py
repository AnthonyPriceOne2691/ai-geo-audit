"""Временный подшаг проб Г и Д 6в-3 (снимается срезом 1 вместе с вызовом в `step_live_up`):
после первого `up` репетиции, пока стек жив, — как compose и docker раннера отдают окружение,
проверки здоровья, образы и порты: записи подставного исполнителя `verify` (L221). Значений в
выводе нет (A183): равенства, длины, имена и виды. Значения проекта пробы Г — выдуманные, файл
сервера проба не читает; окружение стека — только имена шаблоном docker.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from oracle_guard import say
from stack_oracle_check import root
from stack_oracle_compose import StepError

if TYPE_CHECKING:
    from stack_oracle import Run

PROJECT, SERVICE = "ai-geo-audit", "/srv/ai-geo-audit"
OURS = tuple(f"{PROJECT}-{service}-1" for service in ("api", "web", "db", "redis"))
#: Проект пробы Г, выдуманные значения: строки «ИМЯ=значение» без кавычек — так `put-secret` и
#: `env-init` пишут файл сервера, а compose читает его `.env` каталога проекта своим разбором;
#: окружением процесса `up` отдаёт только ссылки образов — второй проход для сравнения.
TRY = "probe6c3g"
CASES = {
    "P_DOLLAR": "a$b",
    "P_DOLLARS": "a$$b",
    "P_BRACE": "a${HOME}b",
    "P_DQUOTE": '"a b"',
    "P_SQUOTE": "'a b'",
    "P_SPACE": "a b",
    "P_EDGE": " a ",
    "P_HASH": "a #b",
    "P_EMPTY": "",
    "P_REQUIRED": "a$b c",
}


def file_view(value: str) -> str:
    """Значение строки файла сервера, как его читает `parse_env` скрипта выката."""
    return f"N={value}".strip().partition("=")[2]


#: Окружение контейнера — только имена: значения не выходят из docker (A183).
STATE = (
    '{{.Name}}|{{range .Config.Env}}{{index (split . "=") 0}} {{end}}|'
    "{{with .Config.Healthcheck}}{{if .Test}}{{index .Test 0}}{{else}}-{{end}}{{else}}-{{end}}|"
    "{{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}|"
    "{{json .HostConfig.PortBindings}}|{{.Image}}|{{.Config.Image}}"
)
JOURNAL = Path("/run/systemd/journal/socket")


def same(left: str | None, right: str | None) -> str:
    return "нет строки" if left is None or right is None else ("да" if left == right else "нет")


def try_compose(image: str) -> str:
    """Файл проекта пробы: окружение — карта `${ИМЯ}`, у одного — `${ИМЯ:?…}`, как в наших."""
    env = {name: f"${{{name}}}" for name in CASES}
    env["P_REQUIRED"] = "${P_REQUIRED:?задайте значение}"
    service = {"image": image, "entrypoint": ["true"], "environment": env}
    return json.dumps({"services": {"p": service}})


def values_probe(run: Run, dotenv: bool) -> list[str]:
    """Г, байты: значение — строкой `.env` каталога проекта (как файл сервера) или окружением
    процесса — → `config --format json` → окружение контейнера `create` (без запуска); длины и
    равенства, без значений. «Файл» — значение, как его читает скрипт выката."""
    env = None if dotenv else os.environ | CASES
    with tempfile.TemporaryDirectory(prefix=f"{TRY}-") as tmp:
        compose = Path(tmp) / "compose.yml"
        compose.write_text(try_compose(run.image), encoding="utf-8")
        if dotenv:
            lines = "".join(f"{name}={value}\n" for name, value in CASES.items())
            (Path(tmp) / ".env").write_text(lines, encoding="utf-8")
        head = ("compose", "--project-name", TRY, "--file", str(compose))
        try:
            said = run.docker(*head, "config", "--format", "json", limit="docker", env=env)
            config = json.loads(said)
            run.docker(*head, "create", limit="docker", env=env)
            show = ("container", "inspect", "--format", "{{json .Config.Env}}", f"{TRY}-p-1")
            raw = run.docker(*show, limit="docker")
        finally:
            down = (*head, "down", "--volumes", "--remove-orphans")
            run.docker(*down, limit="docker", check=False, env=env)
    seen: Any = config["services"]["p"]["environment"]
    how = "файлом .env" if dotenv else "окружением процесса"
    rows = [f"{how}: environment конфига — {type(seen).__name__}"]
    if isinstance(seen, list):
        seen = dict(item.split("=", 1) for item in seen)
    got = dict(item.split("=", 1) for item in json.loads(raw))
    for name, value in CASES.items():
        given = file_view(value) if dotenv else value
        conf, cont = seen.get(name), got.get(name)
        undollar = None if conf is None else conf.replace("$$", "$")
        lengths = "/".join("-" if v is None else str(len(v)) for v in (given, conf, cont))
        rows.append(
            f"{how}, {name}: файл = контейнер — {same(given, cont)}, конфиг = контейнер — "
            f"{same(conf, cont)}, конфиг с «$$»→«$» = контейнер — {same(undollar, cont)}; "
            f"длины {lengths}"
        )
    return rows


def config_probe() -> list[str]:
    """Г, вид: конфиг наших файлов без файла сервера и подстановок (`stack_config`) — вид
    `environment` и имена, `healthcheck` и `disable`, формы `${…}` двух имён api, порты web."""
    named = [a for k in ("", ".prod") for a in ("--file", f"{SERVICE}/docker-compose{k}.yml")]
    flags = ("--env-file", os.devnull, "--profile", "*", "config", "--no-interpolate")
    done = root("docker", "compose", "--project-name", PROJECT, *named, *flags, "--format", "json")
    if done.returncode:
        raise StepError(f"config без подстановок: код {done.returncode}")
    services: dict[str, Any] = json.loads(done.stdout)["services"]
    rows = []
    for name, item in sorted(services.items()):
        env = item.get("environment") or {}
        names = sorted(env) if isinstance(env, dict) else sorted(e.split("=", 1)[0] for e in env)
        health = item.get("healthcheck")
        check = "нет" if health is None else ",".join(sorted(health))
        rows.append(f"{name}: environment {type(env).__name__} {len(names)} — {' '.join(names)}")
        rows.append(f"{name}: healthcheck — {check}; disable — {(health or {}).get('disable')}")
    api = services["api"]["environment"]
    rows += [f"api {key}: {api[key]}" for key in ("DATABASE_URL", "API_TRUSTED_PROXIES")]
    rows.append(f"web ports: {json.dumps(services['web'].get('ports'), ensure_ascii=False)}")
    return rows


def stack_probe(run: Run) -> list[str]:
    """Г и Д, стек: имена окружения контейнеров, вид проверки здоровья, здоровье, привязки
    портов; Id образа контейнера против Id ссылки, по которой он создан."""
    out = run.docker("container", "inspect", "--format", STATE, *OURS, limit="docker")
    rows = []
    for line in out.splitlines():
        name, names, test, health, ports, image, ref = line.split("|")
        show = ("image", "inspect", "--format", "{{.Id}}", ref)
        own = run.docker(*show, limit="docker", check=False).strip() or None
        rows.append(f"{name.lstrip('/')}: окружение {len(names.split())} — {names.strip()}")
        rows.append(
            f"{name.lstrip('/')}: проверка — {test}, здоровье — {health}; привязки — {ports}; "
            f"Id образа = Id ссылки — {same(image, own)}"
        )
    return rows


def listener(columns: list[str]) -> str:
    """Адрес строки `ss` и имя процесса — без номера процесса."""
    if len(columns) < 5:
        return f"столбцов {len(columns)}"
    process = columns[5].split(",pid=")[0].removeprefix('users:(("') if len(columns) > 5 else ""
    return f"{columns[3]} {columns[4]} {process.rstrip(chr(34))}".strip()


def port_probe(port: int) -> list[str]:
    """Д: `ss -ltnH` (и с `-p` от root) — кто слушает порт web; сокет журнала."""
    rows = []
    for argv in (("ss", "-ltnH"), ("ss", "-ltnHp")):
        done = root(*argv, limit=30)
        hits = [line.split() for line in done.stdout.splitlines() if f":{port} " in f"{line} "]
        shown = "; ".join(listener(columns) for columns in hits) or "—"
        rows.append(f"{' '.join(argv)}: код {done.returncode}, строк {len(hits)} — {shown}")
    sock = JOURNAL.exists() and stat.S_ISSOCK(JOURNAL.stat().st_mode)
    rows.append(f"сокет {JOURNAL}: {'есть' if sock else 'нет'}")
    return rows


def probe_gd(run: Run, port: int) -> None:
    """Все части — строками `проба Г:`/`проба Д:`; сбой части — строкой с видом сбоя: шаг живого
    подъёма судит своё дальше."""
    compose = run.docker("compose", "version", "--short", limit="docker", check=False).strip()
    say(f"проба Г: compose {compose or '-'}")
    parts: tuple[tuple[str, Callable[[], list[str]]], ...] = (
        ("Г", lambda: values_probe(run, dotenv=True)),
        ("Г", lambda: values_probe(run, dotenv=False)),
        ("Г", config_probe),
        ("Г и Д", lambda: stack_probe(run)),
        ("Д", lambda: port_probe(port)),
    )
    for label, part in parts:
        try:
            rows = part()
        except (StepError, KeyError, ValueError, TypeError, IndexError, OSError) as failure:
            rows = [f"сбой — {type(failure).__name__}: {str(failure)[:120]}"]
        for row in rows:
            say(f"проба {label}: {row}")
