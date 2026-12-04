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
from functools import partial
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


#: Сбой одной записи части «конфиг без подстановок» — строкой, часть идёт дальше (решение ведущей
#: 2026-12-04 после `TypeError` всей части на прогоне 47308015415).
FAILS = (KeyError, ValueError, TypeError, IndexError, AttributeError)
#: Переменные api и имена файла сервера, чью форму `${…}` судит карта имён `verify` (A191).
REFS = (("DATABASE_URL", "API_DATABASE_URL"), ("API_TRUSTED_PROXIES", "WEB_ADDRESS"))


def guarded(label: str, item: object, key: str, read: Callable[[object], str]) -> str:
    """Запись части Г по полю `key` сервиса; сбой — «сбой: <класс>, тип узла <тип>»."""
    node: object = item
    try:
        if not isinstance(item, dict):
            raise TypeError(type(item).__name__)
        node = item.get(key)
        return f"{label}: {read(node)}"
    except FAILS as failure:
        return f"{label}: сбой: {type(failure).__name__}, тип узла {type(node).__name__}"


def env_map(node: object) -> dict[str, str | None]:
    """`environment` — карта или список «ИМЯ=…» и голых «ИМЯ» (L52); иной узел — `TypeError`."""
    if node is None:
        return {}
    if isinstance(node, dict):
        return {str(k): None if v is None else str(v) for k, v in node.items()}
    if isinstance(node, list):
        pairs = (str(row).partition("=") for row in node)
        return {name: value if sep else None for name, sep, value in pairs}
    raise TypeError(type(node).__name__)


def env_record(node: object) -> str:
    """Вид `environment` сервиса — карта или список, — число имён и голых, имена без значений."""
    seen = env_map(node)
    form = "нет" if node is None else "карта" if isinstance(node, dict) else "список"
    bare = sum(value is None for value in seen.values())
    return f"{form}, имён {len(seen)}, без значения {bare} — {' '.join(sorted(seen))}"


def health_class(node: object) -> str:
    """Класс `healthcheck`: нет, `disable` (судится раньше `test`, L161), `test` списком или
    строкой."""
    if node is None:
        return "нет"
    if not isinstance(node, dict):
        raise TypeError(type(node).__name__)
    if node.get("disable"):
        return "disable"
    test = node.get("test")
    if isinstance(test, list):
        return "test списком"
    return "test строкой" if isinstance(test, str) else f"иное — test {type(test).__name__}"


def ref_form(value: str | None, name: str) -> str:
    """Класс формы ссылки на имя файла сервера: «сырое `${ИМЯ:?`» — `${` без `$` перед ним,
    «удвоенное `$${ИМЯ`», иначе «иное»; самой строки в выводе нет (A183)."""
    if value is None:
        return "нет значения"
    head = "${" + name
    at = value.find(head)
    if at < 0:
        return "иное"
    if at and value[at - 1] == "$":
        return f"удвоенное $${{{name}"
    if not value.startswith(head + ":?", at):
        return f"иное — ${{{name} без :?"
    return f"сырое ${{{name}:?"


def ref_read(var: str, ref: str, node: object) -> str:
    """Класс формы `${ref…}` в значении переменной `var` у api."""
    return ref_form(env_map(node).get(var), ref)


def ports_record(node: object) -> str:
    """Порты web без подстановок (L52: строками целиком или объектами): вид, класс `${WEB_PORT`."""
    if node is None:
        return "нет"
    if not isinstance(node, list):
        raise TypeError(type(node).__name__)
    kinds = "/".join(sorted({type(item).__name__ for item in node}))
    texts = [item if isinstance(item, str) else json.dumps(item) for item in node]
    forms = ", ".join(sorted({ref_form(text, "WEB_PORT") for text in texts}))
    return f"список {len(node)}, элементы {kinds}; WEB_PORT — {forms}"


def config_probe() -> list[str]:
    """Г, вид: конфиг наших файлов без файла сервера и подстановок (`stack_config`): у каждого
    сервиса вид `environment` и класс `healthcheck`, у api — класс формы `${…}` двух имён файла
    сервера, у web — вид портов. Каждая запись — в своём `try` (решение ведущей 2026-12-04)."""
    named = [a for k in ("", ".prod") for a in ("--file", f"{SERVICE}/docker-compose{k}.yml")]
    flags = ("--env-file", os.devnull, "--profile", "*", "config", "--no-interpolate")
    done = root("docker", "compose", "--project-name", PROJECT, *named, *flags, "--format", "json")
    if done.returncode:
        raise StepError(f"config без подстановок: код {done.returncode}")
    whole = json.loads(done.stdout)
    services = whole.get("services") if isinstance(whole, dict) else None
    if not isinstance(services, dict):
        raise StepError(f"config без подстановок: services — {type(services).__name__}")
    rows = []
    for name, item in sorted(services.items()):
        rows.append(guarded(f"{name}: environment", item, "environment", env_record))
        rows.append(guarded(f"{name}: healthcheck", item, "healthcheck", health_class))
    api = services.get("api")
    for var, ref in REFS:
        rows.append(guarded(f"api {var} → {ref}", api, "environment", partial(ref_read, var, ref)))
    rows.append(guarded("web ports", services.get("web"), "ports", ports_record))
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
        except (StepError, OSError, *FAILS) as failure:
            rows = [f"сбой — {type(failure).__name__}: {str(failure)[:120]}"]
        for row in rows:
            say(f"проба {label}: {row}")
