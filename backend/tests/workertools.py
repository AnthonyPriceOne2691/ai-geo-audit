"""Воркер подпроцессом для тестов (Ч3.2а): `python -m ai_geo_audit.worker` в своём сеансе (L85),
окружение — целиком, а не «копия плюс добавки» (L6, L12, L37). Снимает воркер сам тест (L228); что
тест не снял, снимает уборка на `atexit` по метке владельца в окружении процесса (L96, L152).

У процесса задачи своя группа (`os.setpgrp()` после форка, rq `worker/worker_classes.py:67`): после
смерти воркера он живёт дальше. Его номера — `pgrep -P` до снятия воркера, затем SIGKILL каждому
(decisions); осиротевшие находит уборка: окружение у процесса задачи — воркера, с той же меткой.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import dbtools
import redis
import redistools

#: Метка владельца в окружении воркера: корень копии и pid процесса тестов, как у баз Redis; в
#: угловых скобках — чтобы pid 1234 не совпал подстрокой с 12345.
OWNER = "AGA_TEST_WORKER_OWNER"
#: Р53: rq форкает процесс задачи — на macOS переменная форк-безопасности, в Linux её нет.
FORK_SAFETY = {"OBJC_DISABLE_INITIALIZE_FORK_SAFETY": "YES"} if sys.platform == "darwin" else {}
COMMAND = (sys.executable, "-B", "-m", "ai_geo_audit.worker")
#: Обвязка тестов (A502–A508): пробные задачи в списке воркера и тот же `main()` входа.
HARNESS = (sys.executable, "-B", str(Path(__file__).with_name("worker_jobs.py")))
#: Команда здоровья воркера (A506).
HEALTH = (sys.executable, "-B", "-m", "ai_geo_audit.worker.health")
#: Воркеры тестов по командной строке — вход и обвязка (`pgrep -f`, расширенное выражение).
WORKER_COMMANDS = "ai_geo_audit[.]worker|worker_jobs[.]py"
#: Реестр воркеров очереди договора: rq держит в нём ключи регистраций (`rq:workers:<очередь>`).
WORKERS_KEY = "rq:workers:audits"
#: `ps` и `pgrep` — с `LC_ALL=C` (L116).
_TOOLS_ENV = {"LC_ALL": "C", "PATH": os.environ.get("PATH", "")}


def label(owner: str | None = None) -> str:
    """Значение метки владельца: по умолчанию — этот процесс тестов."""
    return f"<{owner or redistools.owner()}>"


def worker_env(redis_url: str, master_key: str) -> dict[str, str]:
    """Окружение воркера: конфиг разработки (база копии, Redis, файл мастер-ключа теста), журнал
    JSON, метка владельца, Р53; `.env` не читается, переменные разработчика не доходят;
    `PYTHONPATH` и `COVERAGE_*` проходят — порчам и покрытию."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "ENV_FILE": os.devnull,
        "APP_ENV": "dev",
        "LOG_FORMAT": "json",
        "DATABASE_URL": dbtools.own_url(),
        "REDIS_URL": redis_url,
        "KEYS_MASTER_KEY_FILE": master_key,
        OWNER: label(),
        **FORK_SAFETY,
    }
    return env | {k: v for k, v in os.environ.items() if k == "PYTHONPATH" or "COVERAGE_" in k}


def start(
    env: dict[str, str], logs: Path, command: tuple[str, ...] = COMMAND
) -> subprocess.Popen[bytes]:
    """Воркер в своём сеансе: сигнал — главному процессу, снятие — группе (L85). Вывод — в файлы
    `<logs>.out` и `<logs>.err`: трубу, которую никто не читает, процесс переполнил бы."""
    with logs.with_suffix(".out").open("wb") as out, logs.with_suffix(".err").open("wb") as err:
        return subprocess.Popen(
            command, cwd=dbtools.BACKEND, env=env, stdout=out, stderr=err, start_new_session=True
        )


def output(logs: Path) -> str:
    """Весь вывод воркера: stdout, затем stderr."""
    return logs.with_suffix(".out").read_text("utf-8") + logs.with_suffix(".err").read_text("utf-8")


def messages(logs: Path) -> list[str]:
    """Тексты записей журнала воркера — поле `message` строк JSON; строка не JSON — как есть."""
    found: list[str] = []
    for line in output(logs).splitlines():
        try:
            found.append(str(json.loads(line)["message"]))
        except (ValueError, KeyError, TypeError):
            found.append(line)
    return found


def registrations(client: redis.Redis) -> list[dict[bytes, bytes]]:
    """Регистрации воркеров очереди договора — поля по ключам реестра очереди."""
    return [client.hgetall(key) for key in sorted(client.smembers(WORKERS_KEY))]


def wait_registered(
    client: redis.Redis, process: subprocess.Popen[bytes], limit: float
) -> list[dict[bytes, bytes]]:
    """Регистрации, как только появились, — не дольше `limit` с; вышел процесс — сразу."""
    end = time.monotonic() + limit
    while time.monotonic() < end and process.poll() is None:
        if found := registrations(client):
            return found
        time.sleep(0.1)
    return registrations(client)


def children(pid: int) -> list[int]:
    """Прямые потомки процесса — `pgrep -P`."""
    found = subprocess.run(
        ["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False, env=_TOOLS_ENV
    )
    return [int(x) for x in found.stdout.split()]


def _kill(pid: int, group: bool = False) -> None:
    """SIGKILL процессу или его группе; группа с зомби на macOS даёт EPERM (L115) — тогда
    процессу."""
    with contextlib.suppress(ProcessLookupError):
        try:
            (os.killpg if group else os.kill)(pid, signal.SIGKILL)
        except PermissionError:
            os.kill(pid, signal.SIGKILL)


def stop(process: subprocess.Popen[bytes]) -> None:
    """Снять воркер с процессами задачи: SIGSTOP главному (нового не форкнет), номера процессов
    задачи — `pgrep -P`, SIGKILL группе главного, затем каждому процессу задачи."""
    if process.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            os.kill(process.pid, signal.SIGSTOP)
        horses = children(process.pid)
        _kill(process.pid, group=True)
        for pid in horses:
            _kill(pid)
    process.wait(timeout=10)


def environ(pid: int) -> str:
    """Окружение процесса текстом: в Linux — `/proc/<pid>/environ`, в macOS — `ps -E`."""
    linux = Path(f"/proc/{pid}/environ")
    with contextlib.suppress(OSError):
        return linux.read_bytes().decode("utf-8", "replace").replace("\0", "\n")
    shown = subprocess.run(
        ["ps", "-E", "-ww", "-o", "command=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
        env=_TOOLS_ENV,
    )
    return shown.stdout


def sweep(owner: str | None = None) -> list[int]:
    """Уборка: SIGKILL каждому воркеру тестов (вход и обвязка, с процессами задачи) с меткой
    владельца `owner` (по умолчанию — этот процесс тестов). → номера снятых."""
    mark = f"{OWNER}={label(owner)}"
    found = subprocess.run(
        ["pgrep", "-f", WORKER_COMMANDS],
        capture_output=True,
        text=True,
        check=False,
        env=_TOOLS_ENV,
    )
    taken = [pid for pid in map(int, found.stdout.split()) if mark in environ(pid)]
    for pid in taken:
        _kill(pid)
    return taken


atexit.register(sweep)
