"""Помощник воркера подпроцессом (`workertools.py`, L217): снятие с процессом задачи в своей
группе, уборка по метке владельца, окружение целиком."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import workertools

#: «Воркер» с «процессом задачи», как у rq: потомок после форка уходит в свою группу.
FORKS = (
    "import os, sys, time\n"
    "child = os.fork()\n"
    "if child == 0:\n"
    "    os.setpgrp()\n"
    "    time.sleep(60)\n"
    "    os._exit(0)\n"
    "open(sys.argv[1], 'w').write(str(child))\n"
    "time.sleep(60)\n"
)
#: Спящие процессы, которых уборка видит по командной строке: как вход и как обвязка.
SLEEPS = ("-c", "import time; time.sleep(60)", "ai_geo_audit.worker")
SLEEPS_AS_HARNESS = ("-c", "import time; time.sleep(60)", "tests/worker_jobs.py")
#: Адрес очереди без пароля: окружение его только переносит (A122 — пароль в адресе не нужен).
QUEUE_URL = "redis://127.0.0.1:1/0"


def gone(pid: int, limit: float = 5) -> bool:
    """Процесса нет (и зомби снят) не позже `limit` с."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        shown = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
        )
        if not shown.stdout.strip() or shown.stdout.strip().startswith("Z"):
            return True
        time.sleep(0.05)
    return False


def written(note: Path, limit: float = 10) -> int:
    """Номер, который «воркер» записал в файл, — не позже `limit` с."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if note.exists() and (text := note.read_text()):
            return int(text)
        time.sleep(0.05)
    raise AssertionError("потомок не записал номер")


def sleeper(owner: str, argv: tuple[str, ...] = SLEEPS) -> subprocess.Popen[bytes]:
    env = {"PATH": os.environ.get("PATH", ""), workertools.OWNER: owner}
    return subprocess.Popen([sys.executable, *argv], env=env, start_new_session=True)


def test_stop_takes_the_worker_and_its_task_process_in_its_own_group(tmp_path: Path) -> None:
    """Снятие: воркер и его процесс задачи в своей группе — оба сняты; группы воркера мало."""
    note = tmp_path / "child"
    worker = subprocess.Popen([sys.executable, "-c", FORKS, str(note)], start_new_session=True)
    try:
        child = written(note)
        assert os.getpgid(child) == child != os.getpgid(worker.pid)
        workertools.stop(worker)
    finally:
        if worker.poll() is None:
            worker.kill()
    assert worker.returncode == -signal.SIGKILL
    assert gone(child)


def test_sweep_takes_only_the_workers_of_this_owner() -> None:
    """Уборка снимает воркеры тестов — вход и обвязку — с меткой этого процесса тестов, чужие —
    нет."""
    mine = sleeper(workertools.label())
    harness = sleeper(workertools.label(), SLEEPS_AS_HARNESS)
    foreign = sleeper(workertools.label("чужая копия|1"))
    try:
        time.sleep(0.3)
        taken = workertools.sweep()
        assert mine.wait(timeout=5) == harness.wait(timeout=5) == -signal.SIGKILL
        assert foreign.poll() is None
    finally:
        for process in (mine, harness, foreign):
            process.kill()
            process.wait(timeout=5)
    assert sorted(taken) == sorted([mine.pid, harness.pid])


def test_worker_env_is_whole_and_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Окружение воркера — целиком: переменная разработчика не доходит, метка владельца — этого
    процесса тестов, переменная форк-безопасности — только на macOS (Р53)."""
    monkeypatch.setenv("DB_ECHO_SQL", "1")
    env = workertools.worker_env(QUEUE_URL, "/нет/ключа")
    assert "DB_ECHO_SQL" not in env
    assert (env["REDIS_URL"], env["KEYS_MASTER_KEY_FILE"]) == (QUEUE_URL, "/нет/ключа")
    assert (env["APP_ENV"], env["LOG_FORMAT"], env["ENV_FILE"]) == ("dev", "json", os.devnull)
    assert env[workertools.OWNER] == workertools.label()
    fork_safety = env.get("OBJC_DISABLE_INITIALIZE_FORK_SAFETY")
    assert fork_safety == ("YES" if sys.platform == "darwin" else None)
