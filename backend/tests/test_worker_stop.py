"""Мягкая остановка воркера (Ч3.2а, A502–A505): в процессе — методы подкласса rq с подставными
`os.kill` и номером процесса задачи и флаг процесса задачи (порчи судятся только ими, L175);
подпроцессом — вход и обвязка тестов с пробной задачей.
"""

from __future__ import annotations

import datetime
import logging
import os
import signal
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import masterkeys
import pytest
import redistools
import worker_jobs
import workertools
from redis import Redis
from rq import Retry
from rq.job import Job, JobStatus
from rq.utils import now

from ai_geo_audit.queue.contract import audit_queue
from ai_geo_audit.worker import service, stop

LOGGER = "ai_geo_audit.worker"
PASSED_ON = "воркер: просьба остановиться передана задаче {job} (процесс {pid})"
NO_TASK = "воркер: просьба остановиться, задачи нет — выхожу"
UNDER_WAY = "воркер: остановка уже идёт"
STOPPED = "воркер: остановлен"


@pytest.fixture
def signals() -> Iterator[None]:
    """Обработчики SIGINT и SIGTERM процесса тестов и флаг остановки — после теста прежние."""
    saved = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield
    finally:
        stop.arm()
        for number, handler in saved.items():
            signal.signal(number, handler)


@pytest.fixture
def client() -> Redis:
    """Клиент базы Redis сессии, база пустая."""
    db = redistools.session_db()
    redistools.flush(db)
    return redistools.client(db)


def logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


def raised(limit: float = 1) -> bool:
    """Флаг остановки поднят не позже `limit` с: сигнал себе обработчик Python видит не сразу."""
    end = time.monotonic() + limit
    while time.monotonic() < end and not stop.stop_requested():
        time.sleep(0.01)
    return stop.stop_requested()


def test_a504_task_process_sigterm_is_a_flag_and_sigint_does_nothing(signals: None) -> None:
    """A504 (2)–(3) в процессе: флаг рождается чистым; SIGTERM процессу задачи — флаг, не смерть;
    SIGINT не действует, как у rq; новый `arm()` флаг снимает."""
    stop.arm()
    assert not stop.stop_requested()
    assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    assert callable(signal.getsignal(signal.SIGTERM)), "SIGTERM по умолчанию снял бы процесс тестов"
    os.kill(os.getpid(), signal.SIGTERM)
    assert raised()
    stop.arm()
    assert not stop.stop_requested()


def test_a504_task_process_signals_are_the_stop_flag(signals: None, client: Redis) -> None:
    """A504 (2) в процессе: сигналы процесса задачи у воркера — флаг остановки, а не умолчание rq,
    у которого SIGTERM — смерть."""
    service.build(client).setup_work_horse_signals()
    assert callable(signal.getsignal(signal.SIGTERM))
    os.kill(os.getpid(), signal.SIGTERM)
    assert raised()


def test_a503_warm_stop_passes_sigterm_to_the_task_process(
    client: Redis, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A503 в процессе: первый сигнал главному при процессе задачи — SIGTERM ему одному и запись с
    номерами задачи и процесса."""
    worker = service.build(client)
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(service.os, "kill", lambda pid, number: sent.append((pid, number)))
    monkeypatch.setattr(worker, "_horse_pid", 4242)
    monkeypatch.setattr(worker, "get_current_job_id", lambda: "задача-1")
    with caplog.at_level(logging.INFO, logger=LOGGER):
        worker.handle_warm_shutdown_request()
    assert sent == [(4242, signal.SIGTERM)]
    assert logged(caplog) == [PASSED_ON.format(job="задача-1", pid=4242)]


def test_a502_warm_stop_without_a_task_process_only_says_so(
    client: Redis, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A502 в процессе: процесса задачи нет — сигналов никому, запись «задачи нет — выхожу»."""
    worker = service.build(client)
    monkeypatch.setattr(service.os, "kill", lambda pid, number: pytest.fail("сигнал без задачи"))
    with caplog.at_level(logging.INFO, logger=LOGGER):
        worker.handle_warm_shutdown_request()
    assert logged(caplog) == [NO_TASK]


def test_a505_second_sigterm_only_says_the_stop_is_under_way(
    client: Redis, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A505 (1) в процессе: второй SIGTERM главному — запись, без холодной остановки: процесс
    задачи не тронут, выхода нет."""
    worker = service.build(client)
    monkeypatch.setattr(worker, "_horse_pid", 4242)
    monkeypatch.setattr(worker, "_shutdown_requested_date", now() - datetime.timedelta(seconds=2))
    monkeypatch.setattr(worker, "kill_horse", lambda *args: pytest.fail("процесс задачи снят"))
    with caplog.at_level(logging.INFO, logger=LOGGER):
        worker.request_force_stop(signal.SIGTERM, None)
    assert logged(caplog) == [UNDER_WAY]


def test_a505_second_sigint_in_process_is_the_cold_stop_of_rq(
    client: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A505 (2) в процессе: второй SIGINT позже секунды — холодная остановка rq: процесс задачи
    снят, главный выходит."""
    worker = service.build(client)
    done: list[str] = []
    monkeypatch.setattr(worker, "_horse_pid", 4242)
    monkeypatch.setattr(worker, "_shutdown_requested_date", now() - datetime.timedelta(seconds=2))
    monkeypatch.setattr(worker, "kill_horse", lambda *args: done.append("снят"))
    monkeypatch.setattr(worker, "wait_for_horse", lambda: (done.append("дождался"), None, None))
    with pytest.raises(SystemExit):
        worker.request_force_stop(signal.SIGINT, None)
    assert done == ["снят", "дождался"]


# --- подпроцессом ---------------------------------------------------------------------------


def harness(master_file: masterkeys.MasterFile, logs: Path) -> subprocess.Popen[bytes]:
    """Воркер обвязки: пробные задачи в списке, тот же `main()` входа."""
    env = workertools.worker_env(redistools.current_url(), str(master_file.path))
    return workertools.start(env, logs, workertools.HARNESS)


def ready(client: Redis, process: subprocess.Popen[bytes], logs: Path) -> None:
    """Воркер зарегистрирован не позже 10 с, иначе отказ теста с его выводом."""
    assert workertools.wait_registered(client, process, 10), workertools.output(logs)[-1500:]


def listening(
    client: Redis, process: subprocess.Popen[bytes], logs: Path, limit: float = 10
) -> None:
    """Воркер ждёт задачу не позже `limit` с — `state=idle` в регистрации, иначе отказ теста с его
    выводом. rq ставит `idle` в `dequeue_job_and_maintain_ttl` (`rq/worker/base.py:1103`), после
    своих обработчиков сигналов (`:613`). Одной регистрации мало: её rq пишет в `bootstrap()`
    (`:958`), до обработчиков, и SIGTERM в этом окне — действие по умолчанию, код -15."""
    end = time.monotonic() + limit
    while time.monotonic() < end and process.poll() is None:
        if [r.get(b"state") for r in workertools.registrations(client)] == [b"idle"]:
            return
        time.sleep(0.05)
    raise AssertionError(workertools.output(logs)[-1500:])


def horse_of(client: Redis, label: str, job: str, limit: float = 10) -> int:
    """Номер процесса задачи `job` — как только задача его записала (её начало)."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if found := client.hget(worker_jobs.pids_key(label), job):
            return int(found)
        time.sleep(0.02)
    raise AssertionError(f"задача {job} не началась за {limit} с")


def counts(client: Redis, label: str, total: int) -> list[int]:
    """Счётчики шагов 1…`total` пробной задачи."""
    return [int(client.get(worker_jobs.step_key(label, n)) or 0) for n in range(1, total + 1)]


def counted(client: Redis, label: str, want: list[int], limit: float) -> list[int]:
    """Счётчики, как только стали `want`, — не дольше `limit` с."""
    end = time.monotonic() + limit
    while time.monotonic() < end and counts(client, label, len(want)) != want:
        time.sleep(0.05)
    return counts(client, label, len(want))


def waiting(client: Redis) -> list[Job]:
    """Задачи в очереди договора."""
    return audit_queue(client).get_jobs()


def stopped(
    process: subprocess.Popen[bytes], number: int, limit: float
) -> tuple[int | None, float]:
    """Сигнал главному процессу: код выхода (None — не вышел за `limit` с) и время до выхода."""
    signalled = time.monotonic()
    process.send_signal(number)
    try:
        code: int | None = process.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        code = None
    return code, time.monotonic() - signalled


def test_a502_idle_worker_leaves_on_sigterm(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A502: воркер ждёт пустую очередь (`state=idle`, не одна регистрация — `listening`);
    SIGTERM главному — код 0 не позже 3 с, записи «задачи нет — выхожу» и «воркер: остановлен»,
    регистрации в Redis нет."""
    logs = tmp_path / "idle"
    env = workertools.worker_env(redistools.current_url(), str(master_file.path))
    process = workertools.start(env, logs)
    try:
        listening(client, process, logs)
        code, took = stopped(process, signal.SIGTERM, 10)
    finally:
        workertools.stop(process)
    said = workertools.messages(logs)
    assert (code, took <= 3) == (0, True), said[-20:]
    ours = [m for m in said if m in (NO_TASK, STOPPED)]
    assert ours == [NO_TASK, STOPPED], said[-20:]
    assert workertools.registrations(client) == []


def test_a503_a504_task_stops_at_a_step_boundary_and_continues_once(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A503: задача 5 шагов по 1 с через договор с `Retry(max=2)`; SIGTERM главному через 1,5 с —
    шаг 2 доделан, шаг 3 не начат, задача `finished`, повторы целы, в очереди — продолжение с шага
    3, код 0 не позже 2,5 с; второй воркер доделывает 3–5, каждый шаг ровно раз. A504 (1): затем
    новая задача в новом процессе задачи проходит все шаги — флаг свой и рождается чистым."""
    first_logs = tmp_path / "first"
    first = harness(master_file, first_logs)
    try:
        ready(client, first, first_logs)
        job = audit_queue(client).enqueue(worker_jobs.steps, "a503", 5, 1.0, retry=Retry(max=2))
        horse = horse_of(client, "a503", job.id)
        time.sleep(1.5)
        code, took = stopped(first, signal.SIGTERM, 10)
    finally:
        workertools.stop(first)
    said = workertools.messages(first_logs)
    assert (code, took <= 2.5) == (0, True), said[-20:]
    assert PASSED_ON.format(job=job.id, pid=horse) in said
    assert counts(client, "a503", 5) == [1, 1, 0, 0, 0]
    job.refresh()
    assert (job.get_status(), job.retries_left) == (JobStatus.FINISHED, 2)
    [rest] = waiting(client)
    assert (rest.func_name, rest.args) == ("worker_jobs.steps", ["a503", 5, 1.0, 3])

    second_logs = tmp_path / "second"
    second = harness(master_file, second_logs)
    try:
        ready(client, second, second_logs)
        done = counted(client, "a503", [1, 1, 1, 1, 1], 10)
        fresh = audit_queue(client).enqueue(worker_jobs.steps, "a504-1", 3, 0.2)
        fresh_done = counted(client, "a504-1", [1, 1, 1], 10)
    finally:
        workertools.stop(second)
    assert done == [1, 1, 1, 1, 1], workertools.messages(second_logs)[-20:]
    assert fresh_done == [1, 1, 1]
    assert fresh.get_status(refresh=True) == JobStatus.FINISHED
    assert waiting(client) == []


def test_a504_signals_to_the_task_process_itself(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A504 (2): SIGTERM самому процессу задачи — задача кончается на границе шага, как в A503, и
    продолжение доделывает воркер; (3): SIGINT процессу задачи не действует — шаги идут до конца."""
    logs = tmp_path / "worker"
    process = harness(master_file, logs)
    try:
        ready(client, process, logs)
        termed = audit_queue(client).enqueue(worker_jobs.steps, "a504-2", 3, 1.0)
        os.kill(horse_of(client, "a504-2", termed.id), signal.SIGTERM)
        termed_done = counted(client, "a504-2", [1, 1, 1], 10)
        interrupted = audit_queue(client).enqueue(worker_jobs.steps, "a504-3", 3, 1.0)
        os.kill(horse_of(client, "a504-3", interrupted.id), signal.SIGINT)
        interrupted_done = counted(client, "a504-3", [1, 1, 1], 10)
        alive = process.poll() is None
    finally:
        workertools.stop(process)
    said = workertools.messages(logs)
    assert termed_done == interrupted_done == [1, 1, 1], said[-20:]
    assert (termed.return_value(), interrupted.return_value()) == (1, 3)
    pids = client.hgetall(worker_jobs.pids_key("a504-2"))
    assert len(pids) == 2
    assert alive


def test_a505_second_sigterm_is_not_a_cold_stop(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A505 (1): шаг 3 с; второй SIGTERM главному через 1,5 с после первого, пока задача
    сворачивается, — холодной остановки нет: шаг дошёл до границы, продолжение ровно одно, код 0,
    запись «воркер: остановка уже идёт»."""
    logs = tmp_path / "worker"
    process = harness(master_file, logs)
    try:
        ready(client, process, logs)
        job = audit_queue(client).enqueue(worker_jobs.steps, "a505-1", 3, 3.0)
        horse_of(client, "a505-1", job.id)
        time.sleep(0.5)
        process.send_signal(signal.SIGTERM)
        time.sleep(1.5)
        code, _took = stopped(process, signal.SIGTERM, 10)
    finally:
        workertools.stop(process)
    said = workertools.messages(logs)
    assert code == 0, said[-20:]
    assert UNDER_WAY in said
    assert counts(client, "a505-1", 3) == [1, 0, 0]
    assert job.get_status(refresh=True) == JobStatus.FINISHED
    [rest] = waiting(client)
    assert rest.args == ["a505-1", 3, 3.0, 2]


def test_a505_second_sigint_is_the_cold_stop_of_rq(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A505 (2): второй SIGINT главному (Ctrl+C дважды) — холодная остановка, как у rq: процесс
    задачи снят, задача не `finished`."""
    logs = tmp_path / "worker"
    process = harness(master_file, logs)
    try:
        ready(client, process, logs)
        job = audit_queue(client).enqueue(worker_jobs.steps, "a505-2", 3, 3.0)
        horse = horse_of(client, "a505-2", job.id)
        time.sleep(0.5)
        process.send_signal(signal.SIGINT)
        time.sleep(1.5)
        code, _took = stopped(process, signal.SIGINT, 10)
    finally:
        workertools.stop(process)
    said = workertools.messages(logs)
    assert code is not None, said[-20:]
    assert any(m.endswith("cold shut down") for m in said), said[-20:]
    with pytest.raises(ProcessLookupError):
        os.kill(horse, 0)
    assert job.get_status(refresh=True) != JobStatus.FINISHED
    assert counts(client, "a505-2", 3) == [0, 0, 0]
