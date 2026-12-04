"""Пробные задачи воркера теста и обвязка (Ч3.2а; спека, «Воркер теста» и «Пробная задача»).

Задача `steps`: шаги по `seconds` с; после шага — счётчик шага в Redis и вопрос
`stop_requested()`; на «остановись» ставит продолжение со следующего шага через договор и кончается
штатно. Номер своего процесса задача пишет в Redis — тесты шлют ему сигнал (A504).

Обвязка: `python -B tests/worker_jobs.py` — пробные задачи в списке воркера, затем тот же `main()`
входа. Переменные `AGA_TEST_RQ_DEFAULT_TIMEOUT`, `AGA_TEST_MONITORING_SECONDS` и
`AGA_TEST_WORKER_TTL_SECONDS` подставляют умолчание срока rq, интервал признака жизни под задачей и
`worker_ttl` воркера (A508 (3), A506 (6)).
"""

from __future__ import annotations

import os
import time

import rq
from redis import Redis
from rq import get_current_job

from ai_geo_audit.queue.contract import audit_queue
from ai_geo_audit.worker import __main__ as entry
from ai_geo_audit.worker import jobs, service, stop

#: Имена пробных задач — в список воркера теста.
NAMES = frozenset({"worker_jobs.steps", "worker_jobs.ok"})
RQ_DEFAULT_TIMEOUT = "AGA_TEST_RQ_DEFAULT_TIMEOUT"
MONITORING = "AGA_TEST_MONITORING_SECONDS"
WORKER_TTL = "AGA_TEST_WORKER_TTL_SECONDS"


def step_key(label: str, step: int) -> str:
    """Счётчик шага `step` задачи с меткой `label`."""
    return f"worker-test:{label}:step:{step}"


def pids_key(label: str) -> str:
    """Хеш «номер задачи → номер процесса задачи» для метки `label`."""
    return f"worker-test:{label}:pids"


def ok() -> str:
    """Задача из списка без шагов: воркер жив и исполняет (A507 (3))."""
    return "ok"


def steps(label: str, count: int, seconds: float, start: int = 1) -> int:
    """Шаги `start`…`count`; → номер последнего сделанного шага."""
    job = get_current_job()
    if job is None:
        raise RuntimeError("пробная задача — только в процессе задачи rq")
    connection: Redis = job.connection
    connection.hset(pids_key(label), job.id, os.getpid())
    for number in range(start, count + 1):
        time.sleep(seconds)
        connection.incr(step_key(label, number))
        if stop.stop_requested() and number < count:
            audit_queue(connection).enqueue(steps, label, count, seconds, number + 1)
            return number
    return count


def harness() -> None:
    """Пробные задачи — в список воркера, подстановки чисел — из окружения, затем `main()`."""
    jobs.AuditJob.allowed = jobs.AuditJob.allowed | NAMES
    if seconds := os.environ.get(RQ_DEFAULT_TIMEOUT):
        rq.Queue.DEFAULT_TIMEOUT = int(seconds)
    if seconds := os.environ.get(MONITORING):
        service.JOB_MONITORING_INTERVAL_SECONDS = int(seconds)
    if seconds := os.environ.get(WORKER_TTL):
        service.WORKER_TTL_SECONDS = int(seconds)
    entry.main()


if __name__ == "__main__":
    harness()
