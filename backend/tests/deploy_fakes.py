"""Общее тестов скрипта выката (Ч1.6а): загрузка скрипта по пути, подставные исполнитель, проба
и свободное место, файл сервера, сценарий ядра «как зовут `check`, `up` и `proxy install`».

Скрипт грузится по пути файла — пакет сервиса он не импортирует. Внешние команды отвечает
подставной исполнитель записями `deploy_records`; настоящий запуск процессов в тестах ядра
запрещён (L38). Без Docker и без сети.
"""

from __future__ import annotations

import functools
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import deploy_records as rec
import envguard
import pytest
import yaml

#: Корень копии — по меткам (`envguard.repo_root`), а не по глубине: под mutmut тесты лежат в
#: `backend/mutants/tests`, и счёт от этого файла давал `backend/`.
ROOT = envguard.ROOT

SCRIPT = ROOT / "deploy" / "deploy.py"


@functools.cache
def compose_services() -> dict[str, Any]:
    """Сервисы настоящего основного файла compose — при первом вызове, а не при импорте: копия
    помощников под `mutants/` грузится и без него (`test_mutants_layout`)."""
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    return dict(yaml.safe_load(text)["services"])


def base_images() -> dict[str, str]:
    """Образы db и redis — из настоящего основного файла compose: по дайджесту, их `up` качает
    сам."""
    return {service: compose_services()[service]["image"] for service in ("db", "redis")}


#: Сброс compose `!reset` в разборе файла: при слиянии файлов значение снимается (пробы Г и Д).
RESET = "<!reset>"


class ComposeLoader(yaml.SafeLoader):
    """Разбор файлов compose с тегами слияния: `!reset` — метка `RESET`, `!override` — значение
    как есть."""


def _reset(_loader: yaml.SafeLoader, _node: yaml.Node) -> str:
    return RESET


def _override(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    raise AssertionError(f"тег !override на узле {type(node).__name__}")


ComposeLoader.add_constructor("!reset", _reset)
ComposeLoader.add_constructor("!override", _override)


@functools.cache
def compose_file(relative: str) -> dict[str, Any]:
    """Файл compose копии по пути от корня — с тегами слияния compose; файла нет — красное
    словами, а не ошибкой чтения."""
    path = ROOT / relative
    if not path.is_file():
        raise AssertionError(f"файла compose нет в копии: {relative}")
    return dict(yaml.load(path.read_text(encoding="utf-8"), Loader=ComposeLoader) or {})


def from_service(path: str) -> str:
    """Путь файла команды compose от корня копии: всё после каталога сервиса `…/ai-geo-audit/` —
    на машине теста каталог сервиса временный, файлы в нём — наши."""
    parts = Path(path).parts
    at = len(parts) - 1 - parts[::-1].index("ai-geo-audit")
    return str(Path(*parts[at + 1 :]))


def with_depends(files: list[str], service: str) -> set[str]:
    """Сервис и все его `depends_on` по файлам команды — слиянием по порядку, `!reset` снимает:
    набор compose до отбора `--no-deps`."""
    merged: dict[str, set[str]] = {}
    for relative in files:
        for name, conf in (compose_file(relative).get("services") or {}).items():
            if "depends_on" in conf:
                given = conf["depends_on"]
                merged[name] = set() if given == RESET else merged.get(name, set()) | set(given)
    found: set[str] = set()
    todo = [service]
    while todo:
        if (name := todo.pop()) not in found:
            found.add(name)
            todo.extend(merged.get(name, ()))
    return found


def named_volumes(files: list[str], services: set[str]) -> list[str]:
    """Именованные тома сервисов набора: источник привязки объявлен в `volumes:` файла."""
    declared = {name for relative in files for name in compose_file(relative).get("volumes") or {}}
    found: list[str] = []
    for relative in files:
        for name, conf in (compose_file(relative).get("services") or {}).items():
            if name not in services:
                continue
            for mount in conf.get("volumes") or ():
                source = mount.split(":", 1)[0] if isinstance(mount, str) else mount.get("source")
                if source in declared and source not in found:
                    found.append(source)
    return found


def load_tool() -> ModuleType:
    """Модуль скрипта по пути файла; в `sys.modules` — до исполнения, этого ждут dataclasses."""
    spec = importlib.util.spec_from_file_location("deploy_tool", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"скрипт выката не загружается: {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["deploy_tool"] = module
    spec.loader.exec_module(module)
    return module


tool = load_tool()

Refused = tool.RefusedError

PRUNE = {(kind, "prune") for kind in ("system", "volume", "image", "container", "network")}

STOPS = {"stop", "kill", "rm", "restart", "pause"}
PS_FLAGS = {"--all", "--quiet", "--no-trunc"}
#: Команды `git` копии, что скрипт вправе звать, — ключ ответа (A187: дерево не переключается).
GIT_READS = {
    ("rev-parse", "HEAD"): "rev-parse",
    ("status", "--porcelain"): "status",
    ("remote", "get-url", "origin"): "remote",
}


#: Разовые контейнеры `up` — имя с этой приставкой: их скрипт снимает сам (`docker rm -f`).
ONE_OFF = "ai-geo-audit-up-"
#: Команды `up` внутри контейнера db (6в-2а, срез 1): копия и ревизия — суперпользователь образа
#: и база из его окружения, через сокет.
DUMP_SH = 'exec pg_dump -Fc --lock-wait-timeout=10s -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
RESTORE_SH = "exec pg_restore -f /dev/null"
REVISION_SH = (
    'exec psql -X -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
    '-c "SELECT version_num FROM alembic_version"'
)
IN_DB = ("exec", "-T", "db", "sh", "-c")
START_DB = ("start", "--wait", "--wait-timeout", "180", "db")
#: Срез 2: db и redis — по дайджестам файла compose; скрипт ролей — команда README «Роли базы».
UP_BASE = ("up", "-d", "--no-build", "--wait", "--wait-timeout", "180", "db", "redis")
#: Срез 3: разовый migrate по имени — как в пробе, без `-T` и `--no-deps`; подъём всего стека.
RUN_MIGRATE = ("run", "--rm", "--name", "ai-geo-audit-up-migrate", "migrate")
UP_STACK = ("up", "-d", "--no-build", "--wait", "--wait-timeout", "300")
#: Скрипт ролей — из дерева клона на входе `psql -f -` (проба 9 6в-2а).
ROLES_SH = 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f -'
ROLES_SQL = "deploy/db/roles.sql"


def forbidden(argv: tuple[str, ...], ours: set[str]) -> str | None:
    """A186: правило, которое нарушает команда; `None` — команда законна."""
    rest = argv[1:] if argv[:1] == ("docker",) else ()
    verb_at = 1 if rest[:1] == ("container",) else 0
    if tuple(rest[:2]) in PRUNE:
        return "prune"
    if len(rest) > verb_at and rest[verb_at] in STOPS:
        targets = {arg for arg in rest[verb_at + 1 :] if not arg.startswith("-")}
        own = targets <= ours or all(target.startswith(ONE_OFF) for target in targets)
        return None if targets and own else "остановка или удаление не своего"
    if rest[:2] == ("network", "rm") and not all(t.startswith("ai-geo-audit_") for t in rest[2:]):
        return "снятие не своей сети"
    if rest[:1] == ("compose",) and tuple(rest[1:3]) != ("--project-name", "ai-geo-audit"):
        return "compose не своего стека"
    return None


def without_images(argv: tuple[str, ...], env: dict[str, str] | None) -> bool:
    """Вызов compose нашего стека с подстановками, а образов в окружении нет: compose откажет на
    `${BACKEND_IMAGE:?…}` наложения (проба 2026-11-30T15:12:49Z); `config --no-interpolate` —
    без подстановок."""
    ours = argv[:4] == ("docker", "compose", "--project-name", "ai-geo-audit")
    given = env or {}
    has = bool(given.get("BACKEND_IMAGE")) and bool(given.get("WEB_IMAGE"))
    return ours and "--no-interpolate" not in argv and not has


def answer_key(argv: tuple[str, ...]) -> str | None:
    """Ключ ответа подставного исполнителя для команд машины `deploy.py check`; чужая форма
    команды — без ключа, то есть «команда без записи»."""
    if argv in (("ss", "-ltnH"), ("ip", "route", "show"), ("cat", "/proc/meminfo")):
        return argv[0]
    if argv == ("docker", "info", "--format", "{{.DockerRootDir}}"):
        return "docker info"
    if argv[:2] == ("find", "/srv") and "awk" in argv and argv[-2:] == ("{}", "+"):
        return "find"
    config = ("config", "--no-interpolate", "--format", "json")
    ours = argv[:4] == ("docker", "compose", "--project-name", "ai-geo-audit")
    if ours and argv[-6:-1] == IN_DB:
        keys = {DUMP_SH: "pg_dump", RESTORE_SH: "pg_restore", REVISION_SH: "revision"}
        return (keys | {ROLES_SH: "roles"}).get(argv[-1])
    if ours and argv[-5:] == START_DB:
        return "compose start db"
    if ours and argv[-8:] == UP_BASE:
        return "compose up db redis"
    if ours and argv[-6:] == UP_STACK:
        return "compose up"
    if ours and "run" in argv and "ai_geo_audit.ops.config_check" not in argv:
        # Разовый старт 6в-1 и разовый migrate кончаются одним словом: различие — по составу.
        return "run migrate" if argv[-5:] == RUN_MIGRATE else None
    if argv[:4] == ("docker", "compose", "--project-name", "ai-geo-audit") and "run" in argv:
        return f"start {argv[-1]}"
    if argv[:4] == ("docker", "compose", "--project-name", "ai-geo-audit") and argv[-4:] == config:
        # Конфиг правил — ровно без файла сервера и со всеми профилями, как шаг A89 оракула.
        prod = argv[-8:-4] == ("--env-file", os.devnull, "--profile", "*")
        return "compose prod" if prod else None if "--env-file" in argv else "docker compose"
    if argv[:2] == ("docker", "run") and "ai_geo_audit.ops.stack_rules" in argv:
        return "rules"
    if ours and argv[-3:] == ("config", "--format", "json") and "--env-file" not in argv:
        # Конфиг с подстановками: файл сервера compose читает сам (`verify`, 6в-3).
        return "compose values"
    if argv[:2] == ("docker", "run") and argv[-2:] == ("alembic", "heads"):
        return "heads"
    if argv[:3] == ("docker", "rm", "-f"):
        return "docker rm"
    if argv[:1] == ("docker",) and argv[1:3] in (("network", "ls"), ("network", "inspect")):
        return " ".join(argv[:3])
    return "docker volume ls" if argv[:3] == ("docker", "volume", "ls") else None


class FakeRunner:
    """Подставной исполнитель: отвечает записями, пишет каждую команду; команда без записи и
    запрещённая (A186) — красное в момент вызова, то есть во всех сценариях тестов. Машина для
    `deploy.py check` — разведка: сети, тома и ответы команд по ключу (`answers` сильнее)."""

    def __init__(self, lines: list[str]) -> None:
        self.calls: list[tuple[tuple[str, ...], dict[str, str]]] = []
        self.vanish: set[str] = set()
        self.ps_code, self.ps_out, self.ps_err, self.inspect_err = 0, None, "", ""
        #: Состояние машины сразу после первого `docker container inspect` — между снимками
        #: соседа одного запуска `deploy.py check`.
        self.then: list[str] | None = None
        self.networks = rec.networks()
        self.volumes: list[str] = []
        self.git = {key: tool.Result(*answer) for key, answer in rec.git_answers().items()}
        #: Ответ по ключу — (код, вывод) или отказ исполнителя (предел времени); stdin и предел
        #: времени каждой команды — по порядку команд.
        self.answers: dict[str, tuple[int, str] | Exception] = {
            "ss": (0, rec.listening()),
            "find": (0, rec.compose_lines()),
            "ip": (0, rec.routes()),
            "cat": (0, rec.meminfo()),
            "docker info": (0, rec.DOCKER_ROOT),
            "docker compose": (0, rec.compose_config()),
            "compose prod": (0, rec.prod_config(**base_images())),
            "rules": (0, rec.RULES_OK),
            "docker rm": (0, ""),
            "start migrate": (0, rec.config_good("migrate", 31)),
            "start api": (0, rec.config_good("api", 35)),
            "revision": (0, rec.REVISION),
            "compose start db": (0, "", rec.START_DB),
            # По машине (`raise_base_on_machine`): нет db и redis — заводит их, запись первого
            # подъёма; есть — запись запущенных.
            "compose up db redis": None,
            "roles": (0, rec.ROLES_OK),
            "run migrate": (0, "", rec.RUN_MIGRATE_EMPTY),
            "compose up": (0, "", rec.UP_STACK_SECOND),
        }
        #: Файл, чьё содержимое снимается в момент каждой команды (`seen`): порядок записи файла
        #: сервера против команд.
        self.watch: Path | None = None
        self.seen: list[bytes | None] = []
        #: Поток `pg_dump -Fc` — (код, байты, stderr) или отказ исполнителя; права файла потока —
        #: в момент команды.
        self.dump: tuple[int, bytes, str] | BaseException = (0, rec.DUMP, "")
        self.stream_modes: list[int] = []
        #: Чтение копии целиком — (код, stdout, stderr) или отказ исполнителя; что прочитано.
        self.restore: tuple[int, str, str] | BaseException = (0, "", "")
        self.restored: list[bytes] = []
        #: Сети, к которым подключено чужое: `docker network rm` их не снимает.
        self.attached: set[str] = set()
        self.stdins: list[bytes | int | None] = []
        #: Что меняется на машине при `up -d --wait` всего стека: у `make_ctx` — `stack_up` (6в-3),
        #: тест ставит своё — снимок api после отказа (6в-2б, срез 3).
        self.on_up: Any = None
        self.timeouts: list[float] = []
        #: `docker pull` по ссылке — (код, stderr) или отказ исполнителя; ссылки нет — удачен.
        #: `docker image inspect` по ссылке — (код, вывод); ссылки нет — образа на машине нет.
        self.pulls: dict[str, tuple[int, str] | Exception] = {}
        self.images: dict[str, tuple[int, str]] = {}
        #: `docker container inspect` формата наших контейнеров (`.Config.Env`, `verify`) —
        #: запись по Id; Id без записи — «No such container».
        self.envs: dict[str, str] = {}
        self.become(lines)

    def become(self, lines: list[str]) -> None:
        """Состояние машины к следующей команде."""
        self.lines = {json.loads(line)["id"]: line for line in lines}
        project = "com.docker.compose.project"
        owned = {key: json.loads(line)["labels"].get(project) for key, line in self.lines.items()}
        self.ours = {key for key, name in owned.items() if name == "ai-geo-audit"}

    def run(self, argv, *, timeout: float = 30.0, env=None, stdin=None, stdout=None):
        argv = tuple(argv)
        self.calls.append((argv, dict(env or {})))
        if self.watch is not None:
            self.seen.append(self.watch.read_bytes() if self.watch.exists() else None)
        self.stdins.append(stdin)
        self.timeouts.append(timeout)
        if rule := forbidden(argv, self.ours):
            raise AssertionError(f"запрещённая команда ({rule}): {' '.join(argv[:3])}")
        if without_images(argv, env):
            return tool.Result(1, "", rec.NO_IMAGES)
        if argv[:1] == ("git",):
            key = (
                GIT_READS.get(argv[4:])
                if argv[:3] == ("git", "--no-optional-locks", "-C")
                else None
            )
            if key is None:
                raise AssertionError("git не только читает: " + " ".join(argv))
            return self.git[key]
        flags = set(argv[2:])
        if argv[:2] == ("docker", "ps") and {"--quiet", "--no-trunc"} <= flags <= PS_FLAGS:
            # Как настоящий docker: без `--all` остановленных в ответе нет.
            running = {
                key
                for key, line in self.lines.items()
                if json.loads(line).get("state", {}).get("Running", True)
            }
            listed = [key for key in self.lines if "--all" in flags or key in running]
            out = "".join(f"{key}\n" for key in listed) if self.ps_out is None else self.ps_out
            return tool.Result(self.ps_code, out, self.ps_err)
        if argv[:4] == ("docker", "container", "inspect", "--format") and len(argv) == 5:
            return tool.Result(1, "", rec.INSPECT_NO_ID)  # без Id — отказ, как у docker
        if argv[:4] == ("docker", "container", "inspect", "--format") and (
            ".Config.Env" in argv[4]
        ):
            return self.ours_env(argv[5:])
        if argv[:4] == ("docker", "container", "inspect", "--format"):
            if self.inspect_err:
                return tool.Result(1, "", self.inspect_err)
            found = [key for key in argv[5:] if key in self.lines and key not in self.vanish]
            lost = [key for key in argv[5:] if key not in found]
            err = "".join(f"Error response from daemon: No such container: {k}\n" for k in lost)
            out = "".join(self.lines[k] + "\n" for k in found)
            if self.then is not None:
                self.become(self.then)
                self.then = None
            return tool.Result(int(bool(lost)), out, err)
        if answer_key(argv) == "pg_dump":
            return self.stream(stdout)
        if answer_key(argv) == "pg_restore":
            return self.read_whole(stdin)
        return self.machine(argv)

    def ours_env(self, ids: tuple[str, ...]) -> Any:
        """Окружение, Id образа и исход наших контейнеров (`verify`) — по Id из `envs`."""
        found = [key for key in ids if key in self.envs and key not in self.vanish]
        lost = [key for key in ids if key not in found]
        err = "".join(f"Error response from daemon: No such container: {k}\n" for k in lost)
        out = "".join(self.envs[key] + "\n" for key in found)
        return tool.Result(int(bool(lost)), out, err)

    def stream(self, fd: int | None) -> Any:
        """`pg_dump -Fc` — байты в дескриптор файла: двоичный вывод строкой исполнитель портит."""
        if fd is None:
            raise AssertionError("pg_dump без потока в файл: вывод строкой портит двоичную копию")
        self.stream_modes.append(stat.S_IMODE(os.fstat(fd).st_mode))
        if isinstance(self.dump, BaseException):  # и обрыв: KeyboardInterrupt — не Exception
            raise self.dump
        code, data, err = self.dump
        os.write(fd, data)
        return tool.Result(code, "", err)

    def read_whole(self, fd: Any) -> Any:
        """`pg_restore -f /dev/null` со входом из файла копии: прочитанное — в `restored`."""
        if not isinstance(fd, int):
            raise AssertionError("pg_restore без файла на входе: копию читать целиком из файла")
        chunks: list[bytes] = []
        while chunk := os.read(fd, 1 << 16):
            chunks.append(chunk)
        self.restored.append(b"".join(chunks))
        if isinstance(self.restore, BaseException):
            raise self.restore
        return tool.Result(*self.restore)

    def machine(self, argv: tuple[str, ...]) -> Any:
        """Команды машины `deploy.py check` и `up`: ответ по ключу, сети и тома — по своим
        спискам, скачивание и образы — по ссылке."""
        if argv[:2] == ("docker", "pull"):
            pulled = self.pulls.get(argv[-1], (0, ""))
            if isinstance(pulled, Exception):
                raise pulled
            return tool.Result(pulled[0], "", pulled[1])
        if argv[:3] == ("docker", "image", "inspect"):
            code, out = self.images.get(argv[-1], (1, ""))
            return tool.Result(code, out, "" if code == 0 else rec.NO_IMAGE.format(argv[-1]))
        if argv[:3] == ("docker", "network", "rm"):
            return self.drop_network(argv[3])
        key = answer_key(argv)
        if key == "compose up db redis" and self.answers[key] is None:
            return self.raise_base_on_machine()
        if key and key.startswith("start "):
            self.start_networks(key.removeprefix("start "))
            self.run_volumes(argv, key.removeprefix("start "))
        if key == "compose up" and self.on_up is not None:
            self.on_up()
        if key in self.answers:
            answer = self.answers[key]
            if isinstance(answer, BaseException):  # и обрыв: KeyboardInterrupt
                raise answer
            code, out, *err = answer
            return tool.Result(code, out, err[0] if err else "")
        if key == "docker network ls" and argv[3:] == ("--quiet", "--no-trunc"):
            return tool.Result(0, "".join(json.loads(n)["id"] + "\n" for n in self.networks), "")
        if key == "docker network inspect" and argv[3:4] == ("--format",):
            by_id = {json.loads(n)["id"]: n for n in self.networks}
            return tool.Result(0, "".join(by_id[i] + "\n" for i in argv[5:]), "")
        if key == "docker volume ls" and argv[3] == "--filter" and argv[4].startswith("name="):
            # Как фильтр имени docker: часть имени.
            part = argv[4].removeprefix("name=")
            found = [v for v in self.volumes if part in json.loads(v)["name"]]
            return tool.Result(0, "".join(f"{v}\n" for v in found), "")
        raise AssertionError("команда без записи: " + " ".join(argv[:3]))

    def raise_base_on_machine(self) -> Any:
        """`up -d --wait db redis`: недостающие db и redis появляются запущенными и здоровыми, с
        образами файла compose; запись — первого подъёма или запущенных (П5-б и П1)."""
        have = {json.loads(line)["name"].lstrip("/") for line in self.lines.values()}
        new = [
            rec.inspect_line(name, "ai-geo-audit", image=base_images()[service])
            for service in ("db", "redis")
            if (name := f"ai-geo-audit-{service}-1") not in have
        ]
        self.become([*self.lines.values(), *new])
        return tool.Result(0, "", rec.UP_BASE_FIRST if new else rec.UP_BASE)

    def start_networks(self, service: str) -> None:
        """`compose run` заводит сети сервиса из файла compose, которых нет (compose 5.7.1: флага
        сети у `run` нет, `--help` 2026-11-30)."""
        have = {json.loads(line)["name"] for line in self.networks}
        for short in compose_services()[service].get("networks") or ():
            if (name := f"ai-geo-audit_{short}") not in have:
                self.networks.append(rec.network_line(name, "ai-geo-audit"))
                have.add(name)

    def run_volumes(self, argv: tuple[str, ...], service: str) -> None:
        """`compose run --no-deps` заводит именованные тома сервиса и его `depends_on` по файлам
        команды, которых нет, — до запуска контейнера, и на его отказе тоже: без сброса у migrate
        и api — том db (проба Г, CI 46899919472), со сбросом `!reset` — ни одного (проба Д, CI
        46904191776)."""
        files = [from_service(argv[at + 1]) for at, arg in enumerate(argv) if arg == "--file"]
        have = {json.loads(line)["name"] for line in self.volumes}
        for short in named_volumes(files, with_depends(files, service)):
            if (name := f"ai-geo-audit_{short}") not in have:
                self.volumes.append(rec.volume_line(name, "ai-geo-audit"))

    def drop_network(self, name: str) -> Any:
        """`docker network rm`: к сети подключено чужое — код 1, иначе сети больше нет."""
        if name in self.attached:
            return tool.Result(1, "", rec.NETWORK_BUSY.format(name))
        self.networks = [line for line in self.networks if json.loads(line)["name"] != name]
        return tool.Result(0, f"{name}\n", "")


#: Разведка, п. 3: два-четыре адреса `http://127.0.0.1:<порт веба соседа>/<путь>`, коды разные.
URLS = "http://127.0.0.1:9101/,http://127.0.0.1:9102/health"


class FakeProbe:
    """Подставная проба адресов соседа: пишет каждый адрес, отвечает кодом из таблицы."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.codes = dict(zip(URLS.split(","), (401, 200), strict=True))

    def __call__(self, url: str) -> int:
        self.urls.append(url)
        return self.codes.get(url, 404)


def server_values(**over: str) -> dict[str, str]:
    """Файл сервера после `env-init` и `put-secret`: значения выдуманы, адреса — RFC 5737.
    Пароли ролей, очереди и секрет подписи — именами `migrate`, `app`, `redis`, `signing`: адреса
    несут те же пароли."""
    migrate, app = over.pop("migrate", "a1" * 24), over.pop("app", "b2" * 24)
    redis, signing = over.pop("redis", "c3" * 24), over.pop("signing", "d4" * 32)
    return {
        "POSTGRES_MIGRATE_PASSWORD": migrate,
        "POSTGRES_APP_PASSWORD": app,
        "REDIS_PASSWORD": redis,
        "JWT_SECRET": signing,
        "MIGRATE_DATABASE_URL": f"postgresql+asyncpg://migrator:{migrate}@db:5432/a",
        "API_DATABASE_URL": f"postgresql+asyncpg://app:{app}@db:5432/a",
        "API_REDIS_URL": f"redis://:{redis}@redis:6379/0",
        "ALERT_TELEGRAM_BOT_TOKEN": "1234567:token-from-owner",
        "ALERT_TELEGRAM_CHAT_ID": "-1001234567",
        "SITE_DOMAIN": "example.test",
        "WEB_PORT": "18100",
        "FRONT_SUBNET": "198.51.100.0/28",
        "WEB_ADDRESS": "198.51.100.2",
        "NEIGHBOR_HEALTH_URLS": URLS,
        "BACKEND_IMAGE": "",
        "WEB_IMAGE": "",
    } | over


def write_env(ctx, values: dict[str, str], mode: int = 0o600) -> None:
    ctx.paths.env_file.write_text("".join(f"{k}={v}\n" for k, v in values.items()), "utf-8")
    ctx.paths.env_file.chmod(mode)


def changed(lines: list[str], name: str, **changes: object) -> list[str]:
    """Машина, где у контейнера `name` изменены поля записи."""
    key = rec.cid(name)
    return [rec.vary(line, **changes) if json.loads(line)["id"] == key else line for line in lines]


def swap(lines: list[str], name: str, line: str) -> list[str]:
    """Машина, где контейнер `name` пропал, а вместо него появился другой."""
    return [item for item in lines if json.loads(item)["id"] != rec.cid(name)] + [line]


#: Байт в ГиБ.
GIB = 1 << 30


class FakeSpace:
    """Подставное свободное место по пути — байт, по умолчанию 200 ГиБ (выдумано: на сервере
    кратно больше порога); пишет каждый путь."""

    def __init__(self) -> None:
        self.free: dict[Path, int] = {}
        self.asked: list[Path] = []

    def __call__(self, path: Path) -> int:
        self.asked.append(path)
        return self.free.get(path, 200 * GIB)


def tree_roles(ctx: Any) -> None:
    """Скрипт ролей в дереве клона — его `up` даёт на вход `psql -f -` (проба 9 6в-2а)."""
    (ctx.paths.service / ROLES_SQL).parent.mkdir(parents=True)
    (ctx.paths.service / ROLES_SQL).write_bytes((ROOT / ROLES_SQL).read_bytes())


def make_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Контекст скрипта: корни — во временном каталоге, исполнитель, проба и свободное место —
    подставные; настоящий запуск процессов запрещён (L38)."""

    def no_process(*_args, **_kwargs):
        raise AssertionError("настоящий процесс в тесте ядра скрипта выката")

    monkeypatch.setattr(tool.subprocess, "Popen", no_process)
    srv, etc = tmp_path / "srv", tmp_path / "etc"
    paths = tool.Paths(srv / "ai-geo-audit", srv / "ai-geo-audit-backups", etc / "ai-geo-audit")
    paths.service.mkdir(parents=True)
    runner = FakeRunner(rec.server_machine() + rec.ours())
    ctx = tool.Context(paths, runner, FakeProbe(), io.StringIO(), os.getuid())
    ctx.space = FakeSpace()
    ctx.journal = lambda: True  # сокет journald есть (проба Д 6в-3)
    runner.on_up = lambda: stack_up(ctx)
    return ctx


def check_like(ctx, after: list[str] | None = None) -> tool.Comparison:
    """Как ядро зовут `check`, `up` и `proxy install`: файл сервера и имя сайта, снимок соседа
    до и после; между снимками машина может перейти в состояние `after`."""
    with tool.session(ctx, "check") as rep:
        env = tool.server_env(ctx, may_be_empty=frozenset({"BACKEND_IMAGE", "WEB_IMAGE"}))
        urls = env.values["NEIGHBOR_HEALTH_URLS"]
        before = tool.neighbor_snapshot(ctx, urls)
        if after is not None:
            ctx.runner.become(after)
        result = tool.compare(before, tool.neighbor_snapshot(ctx, urls))
        rep.line(result.line)
    return result


#: `verify` (6в-3): web слушает 8080 в контейнере (nginx от uid 101), наружу — `WEB_PORT` на петле.
WEB_TARGET = "8080/tcp"
#: Окружение образа, которого нет в конфиге: сверка 6 его не судит (проба Г — имена окружения).
IMAGE_ENV = ("PATH=/usr/local/bin:/usr/bin:/bin", "LANG=C.UTF-8")
#: Значение `DB_PASSWORD` (суперпользователь базы) — выдумано, как прочие значения файла сервера;
#: имя без слова-ключа, как `migrate`, `app` и `signing` у `server_values` (правило сканера В1а).
SUPERUSER = "e5" * 24
#: Ссылки образов прогона по дайджесту — выдуманы по виду строк «пишет выкат».
VERIFY_IMAGES = {
    "BACKEND_IMAGE": "ghcr.io/example-owner/ai-geo-audit-backend@sha256:" + "bb" * 32,
    "WEB_IMAGE": "ghcr.io/example-owner/ai-geo-audit-web@sha256:" + "cc" * 32,
}


def stack_files() -> dict[str, dict[str, Any]]:
    """Сервисы основного файла и боевого наложения, слитые как у compose: образ, окружение и
    проверка здоровья; ключи наложения сильнее."""
    base = compose_file("docker-compose.yml")["services"]
    prod = compose_file("docker-compose.prod.yml")["services"]
    merged = {}
    for name, item in base.items():
        over = prod.get(name) or {}
        env = dict(item.get("environment") or {}) | dict(over.get("environment") or {})
        node = {"healthcheck": item["healthcheck"]} if item.get("healthcheck") else {}
        merged[name] = node | {"image": over.get("image", item.get("image")), "environment": env}
    return merged


def substituted(text: str, values: dict[str, str]) -> str:
    """Подстановка compose `${…}` значениями: умолчание `:-` — на пустом и без значения, `-` —
    только без значения."""

    def one(match: re.Match[str]) -> str:
        value = values.get(match[1] or match[4])
        if match[2] and (value is None or (match[2] == ":-" and not value)):
            return str(match[3])
        return value or ""

    return str(tool.VARIABLE_RE.sub(one, text))


def values_config(values: dict[str, str]) -> str:
    """Ответ `config --format json` с подстановками: окружение — карта, `$` в значениях удвоен
    (проба Г 2026-12-04T08:28Z, compose 5.7.1)."""
    services = {}
    for name, item in stack_files().items():
        env = {k: substituted(str(v), values) for k, v in item["environment"].items()}
        doubled = {k: v.replace("$", "$$") for k, v in env.items()}
        image = substituted(item["image"], values)
        services[name] = item | {"image": image, "environment": doubled}
    return json.dumps({"name": "ai-geo-audit", "services": services}, indent=2) + "\n"


def raw_config() -> str:
    """Ответ конфига без файла сервера и подстановок — запись `prod_config` (`up` берёт из него
    образы db и redis и том базы) с окружением и проверками здоровья слитых файлов: карта имён
    сверки 6."""
    config = json.loads(rec.prod_config(**base_images()))
    for name, item in stack_files().items():
        config["services"][name] |= {k: v for k, v in item.items() if k != "image"}
    return json.dumps(config, indent=2) + "\n"


def ours_line(name: str, values: dict[str, str], *, exit_code: int = 0, **env: str) -> str:
    """Запись `docker container inspect` формата наших контейнеров (`.Config.Env`): окружение —
    значения конфига как есть (контейнер получает байты, проба Г) и окружение образа; Id образа —
    по ссылке конфига; `env` — переменные контейнера не как в конфиге."""
    service = name.removeprefix("ai-geo-audit-").rsplit("-", 1)[0]
    item = stack_files()[service]
    have = {k: substituted(str(v), values) for k, v in item["environment"].items()} | env
    status = "exited" if service == "migrate" else "running"
    image = "sha256:" + rec.cid(substituted(item["image"], values))
    rows = [*IMAGE_ENV, *(f"{k}={v}" for k, v in have.items())]
    node = {"id": rec.cid(name), "env": rows, "image": image, "exit": exit_code}
    return json.dumps(node | {"status": status}, separators=(",", ":"))


def verify_machine(ctx: Any, read: dict[str, str] | None = None, **over: str) -> dict[str, str]:
    """Машина сразу после удачного `up`: файл сервера с образами прогона и образец клона, сосед
    разведки, наш стек поднят (`raised`)."""
    values = server_values(**(VERIFY_IMAGES | {"DB_PASSWORD": SUPERUSER} | over))
    write_env(ctx, values)
    shutil.copy(ROOT / ".env.example", ctx.paths.sample)
    ctx.runner.become(rec.server_machine())
    raised(ctx, values, read)
    return values


def stack_up(ctx: Any) -> None:
    """`up -d --wait` всего стека удался (крючок `make_ctx`, 6в-3): стек поднят по файлу сервера,
    что записал `up`, образец клона — в дереве, и сверка в конце `up` зелёная; отказ подъёма в
    ответе — машина прежняя."""
    answer = ctx.runner.answers.get("compose up")
    if not isinstance(answer, tuple) or answer[0] != 0:
        return
    if not ctx.paths.sample.exists():
        shutil.copy(ROOT / ".env.example", ctx.paths.sample)
    raised(ctx, tool.read_env(ctx.files, ctx.paths.env_file).values)


def raised(ctx: Any, values: dict[str, str], read: dict[str, str] | None = None) -> None:
    """Наш стек поднят по значениям файла сервера: соседи — как были, наши здоровы, migrate вышел
    с кодом 0, web — на петле и `WEB_PORT`, голова ревизий одна. `read` — значения, что compose
    прочёл из файла иначе, чем они записаны (проба Г 2026-12-04T08:40Z: `$`, кавычки, края, ` #`);
    их получают конфиг и контейнеры."""
    seen = values | (read or {})
    port, ours = values["WEB_PORT"], []
    loop = {WEB_TARGET: [{"HostIp": "127.0.0.1", "HostPort": port}]}
    for service in ("api", "web", "db", "redis", "migrate"):
        name = f"ai-geo-audit-{service}-1"
        ref = substituted(stack_files()[service]["image"], seen)
        status, health = ("exited", None) if service == "migrate" else ("running", "healthy")
        ports = loop if service == "web" else None
        line = rec.inspect_line(
            name, tool.PROJECT, status=status, health=health, ports=ports, image=ref
        )
        ours.append(line)
        ctx.runner.images[ref] = (0, "sha256:" + rec.cid(ref) + "\n")
        ctx.runner.envs[rec.cid(name)] = ours_line(name, seen)
    others = [line for key, line in ctx.runner.lines.items() if key not in ctx.runner.ours]
    ctx.runner.become(others + ours)
    ctx.runner.answers |= {
        "compose values": (0, values_config(seen)),
        "compose prod": (0, raw_config()),
        "heads": (0, rec.HEADS),
        "revision": (0, rec.REVISION),  # после разового migrate база — на голове образа
        "ss": (0, rec.listening() + rec.web_listening(port)),
    }
