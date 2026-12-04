"""Список задач воркера и срок задачи (Ч3.2а, A507, A508): в процессе — класс задачи со списком и
свой `execute_job` (порчи судятся только ими, L175); подпроцессом — обвязка тестов с модулем-меткой
`worker_marker` и пробной задачей.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
import zlib
from pathlib import Path

import masterkeys
import pytest
import redistools
import worker_jobs
import workertools
from redis import Redis
from rq import Callback, Worker
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from rq.serializers import JSONSerializer

from ai_geo_audit.queue.contract import JOB_TIMEOUT_SECONDS, audit_queue
from ai_geo_audit.worker import service
from ai_geo_audit.worker.jobs import AuditJob, JobRefusedError

MARKER = "worker_marker.touch"
#: Папка меток модуля-метки — переменная процесса воркера (`worker_marker.MARKS`); модуль в
#: процессе тестов не импортируем: его импорт — тоже метка.
MARKS = "AGA_TEST_MARKS"
CALLBACK_FIELDS = ("success_callback_name", "failure_callback_name", "stopped_callback_name")
#: pickle, который при распаковке импортирует модуль-метку и зовёт `touch()` (A507 (2)).
PICKLE = b"cworker_marker\ntouch\n(tR."
REFUSED_TASK = f"задача не из списка: {MARKER}"
REFUSED_CALLBACK = f"колбэк не из списка: {MARKER}"
SETTLED = (JobStatus.FINISHED, JobStatus.FAILED)


@pytest.fixture
def client() -> Redis:
    """Клиент базы Redis сессии, база пустая."""
    db = redistools.session_db()
    redistools.flush(db)
    return redistools.client(db)


@pytest.fixture
def unimported(monkeypatch: pytest.MonkeyPatch) -> None:
    """Модуля-метки в процессе тестов нет до теста: тест судит свой импорт, а не импорт соседа."""
    monkeypatch.delitem(sys.modules, "worker_marker", raising=False)


def make(client: Redis, func: str, **options: object) -> AuditJob:
    """Задача класса воркера — без постановки."""
    return AuditJob.create(func, connection=client, serializer=JSONSerializer, **options)


def test_a507_task_outside_the_list_is_refused_before_import(unimported: None) -> None:
    """A507 (1) в процессе: функция вне списка — отказ до импорта, причина — имя функции."""
    job = make(redistools.client(redistools.session_db()), MARKER)
    with pytest.raises(JobRefusedError, match=f"^{REFUSED_TASK}$"):
        job.perform()
    assert "worker_marker" not in sys.modules


def test_a507_callbacks_outside_the_list_are_none_and_a_log_line(
    unimported: None,
    client: Redis,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A507 (4)–(5) в процессе: свойство колбэка вне списка — «колбэка нет» и строка журнала, без
    импорта и без исключения (его зовут и пути главного процесса); у задачи из списка с колбэком вне
    списка отказ — по колбэку, раньше функции."""
    monkeypatch.setattr(AuditJob, "allowed", frozenset({"worker_jobs.ok"}))
    callbacks = {f"on_{kind}": Callback(MARKER) for kind in ("success", "failure", "stopped")}
    job = make(client, "worker_jobs.ok", **callbacks)
    with caplog.at_level(logging.WARNING, logger="ai_geo_audit.worker"):
        found = (job.success_callback, job.failure_callback, job.stopped_callback)
    assert found == (None, None, None)
    assert [r.getMessage() for r in caplog.records] == [REFUSED_CALLBACK] * 3
    with pytest.raises(JobRefusedError, match=f"^{REFUSED_CALLBACK}$"):
        job.perform()
    assert "worker_marker" not in sys.modules


@pytest.mark.parametrize("kind", ["success", "failure", "stopped"])
def test_a507_any_one_callback_outside_the_list_refuses_before_the_function(
    kind: str, unimported: None, client: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A507 (4) в процессе: у задачи из списка вне списка один колбэк — любой из трёх — отказ по
    нему раньше функции, без импорта: сверка в `perform` — у каждого колбэка, а не у первого."""
    monkeypatch.setattr(AuditJob, "allowed", frozenset({"worker_jobs.ok"}))
    job = make(client, "worker_jobs.ok", **{f"on_{kind}": Callback(MARKER)})
    with pytest.raises(JobRefusedError, match=f"^{REFUSED_CALLBACK}$"):
        job.perform()
    assert "worker_marker" not in sys.modules


def test_a507_listed_task_and_callback_run_as_in_rq(
    client: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A507 (3) в процессе: функция и колбэк из списка — как у rq: колбэк импортирован, задача
    исполнена."""
    monkeypatch.setattr(AuditJob, "allowed", frozenset({"worker_jobs.ok"}))
    job = make(client, "worker_jobs.ok", on_success=Callback("worker_jobs.ok"))
    assert job.success_callback is worker_jobs.ok
    assert job.perform() == "ok"


def test_a508_task_without_a_term_gets_the_contract_term_before_the_fork(
    client: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A508 (3) в процессе: задаче вовсе без срока свой `execute_job` даёт срок договора до форка и
    монитора rq и отдаёт rq ту же задачу и очередь; свой срок задачи не трогает."""
    worker = service.build(client)
    queue = worker.queues[0]
    seen: list[tuple[int | None, object]] = []
    monkeypatch.setattr(
        Worker, "execute_job", lambda self, job, queue: seen.append((job.timeout, queue))
    )
    for timeout in (None, 7):
        worker.execute_job(make(client, "worker_jobs.ok", timeout=timeout), queue)
    assert seen == [(JOB_TIMEOUT_SECONDS, queue), (7, queue)]


# --- подпроцессом ---------------------------------------------------------------------------


def harness(
    master_file: masterkeys.MasterFile, logs: Path, **extra: str
) -> subprocess.Popen[bytes]:
    """Воркер обвязки: пробные задачи в списке, тот же `main()` входа."""
    env = workertools.worker_env(redistools.current_url(), str(master_file.path))
    return workertools.start(env | extra, logs, workertools.HARNESS)


def ready(client: Redis, process: subprocess.Popen[bytes], logs: Path) -> None:
    """Воркер зарегистрирован не позже 10 с, иначе отказ теста с его выводом."""
    assert workertools.wait_registered(client, process, 10), workertools.output(logs)[-1500:]


def fetched(client: Redis, job: str) -> Job:
    """Задача — заново из Redis."""
    return Job.fetch(job, connection=client, serializer=JSONSerializer)


def status(client: Redis, job: str) -> JobStatus | None:
    """Состояние задачи; задачи нет — None."""
    try:
        return fetched(client, job).get_status()
    except NoSuchJobError:
        return None


def settled(client: Redis, jobs: list[str], limit: float) -> list[JobStatus | None]:
    """Состояния задач, как только все кончились (или их нет), — не дольше `limit` с."""
    end = time.monotonic() + limit
    while time.monotonic() < end and any(status(client, j) not in (*SETTLED, None) for j in jobs):
        time.sleep(0.05)
    return [status(client, j) for j in jobs]


def reason(client: Redis, job: str) -> str:
    """Текст сбоя задачи — последний результат rq; результата или сбоя нет — пусто."""
    result = fetched(client, job).latest_result()
    return (result.exc_string or "") if result else ""


def plant_pickle(client: Redis) -> str:
    """Задача, чьи данные в Redis — pickle с полезной нагрузкой, а не JSON договора (A507 (2))."""
    job = audit_queue(client).enqueue(worker_jobs.ok)
    client.hset(job.key, "data", zlib.compress(PICKLE))
    return job.id


def plant_callbacks(client: Redis, job: Job) -> str:
    """Три имени колбэков задачи — `worker_marker.touch` строками хеша задачи, мимо сериализатора
    (A507 (4)–(5); `rq/job.py:994–1007`)."""
    client.hset(job.key, mapping=dict.fromkeys(CALLBACK_FIELDS, MARKER))
    return job.id


def step_done(client: Redis, label: str, step: int, limit: float) -> bool:
    """Шаг `step` пробной задачи с меткой `label` сделан — ждём не дольше `limit` с."""
    end = time.monotonic() + limit
    while time.monotonic() < end and not client.exists(worker_jobs.step_key(label, step)):
        time.sleep(0.05)
    return bool(client.exists(worker_jobs.step_key(label, step)))


def test_a507_list_refuses_foreign_functions_data_and_callbacks(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A507 (1)–(4): функция вне списка — `failed` с причиной, модуль не импортирован; данные
    pickle не распакованы — `failed` с ошибкой сериализатора; задача из списка с аргументами JSON
    следом — исполнена; колбэки вне списка строками хеша у задачи из списка и вне его — обе
    `failed` по колбэку. Файла-метки нет нигде, воркер жив."""
    marks = tmp_path / "marks"
    marks.mkdir()
    queue = audit_queue(client)
    foreign = queue.enqueue(MARKER).id
    pickled = plant_pickle(client)
    listed = queue.enqueue(worker_jobs.steps, "a507-3", 1, 0.0).id
    listed_cb = plant_callbacks(client, queue.enqueue(worker_jobs.ok))
    foreign_cb = plant_callbacks(client, queue.enqueue(MARKER))
    logs = tmp_path / "worker"
    process = harness(master_file, logs, **{MARKS: str(marks)})
    try:
        ready(client, process, logs)
        found = settled(client, [foreign, pickled, listed, listed_cb, foreign_cb], 15)
        alive = process.poll() is None
    finally:
        workertools.stop(process)
    said = workertools.messages(logs)
    failed = [found[0], found[1], found[3], found[4]]
    assert failed == [JobStatus.FAILED] * 4, said[-20:]
    assert found[2] == JobStatus.FINISHED
    assert REFUSED_TASK in reason(client, foreign)
    assert "DeserializationError" in reason(client, pickled)
    assert REFUSED_CALLBACK in reason(client, listed_cb)
    assert REFUSED_CALLBACK in reason(client, foreign_cb)
    assert sorted(p.name for p in marks.iterdir()) == []
    assert alive


def test_a507_abandoned_job_callbacks_are_not_imported_on_maintenance(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A507 (5): брошенная задача из списка с колбэками вне списка, без повторов, в реестре
    начатых с истёкшим сроком; старт воркера — обслуживание на первом проходе: задача — в упавших с
    `AbandonedJobError`, файла-метки нет, в журнале — «колбэк не из списка»; через 5 с после уборки
    воркер жив и зарегистрирован."""
    marks = tmp_path / "marks"
    marks.mkdir()
    job = make(client, "worker_jobs.ok", origin="audits", status=JobStatus.STARTED)
    job.save()
    plant_callbacks(client, job)
    client.zadd("rq:wip:audits", {f"{job.id}:брошенное-выполнение": time.time() - 100})
    logs = tmp_path / "worker"
    process = harness(master_file, logs, **{MARKS: str(marks)})
    try:
        ready(client, process, logs)
        found = settled(client, [job.id], 10)
        time.sleep(5)
        alive = process.poll() is None
        registered = workertools.registrations(client)
    finally:
        workertools.stop(process)
    said = workertools.messages(logs)
    assert found == [JobStatus.FAILED], said[-20:]
    assert "AbandonedJobError" in reason(client, job.id)
    assert job.id in audit_queue(client).failed_job_registry.get_job_ids()
    assert REFUSED_CALLBACK in said
    assert sorted(p.name for p in marks.iterdir()) == []
    assert alive
    assert len(registered) == 1


def test_a508_long_task_runs_to_its_end_and_waiting_ones_are_untouched(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A508 (1): задача 3 шага по 4 с через договор, за ней ждут ещё 3. Посреди первой ждущие —
    `queued` с прежним `enqueued_at`; первая доходит до конца, ждущие до её конца не начаты."""
    queue = audit_queue(client)
    long = queue.enqueue(worker_jobs.steps, "a508-1", 3, 4.0)
    waiting = [queue.enqueue(worker_jobs.steps, f"a508-w{n}", 1, 0.0) for n in range(3)]
    logs = tmp_path / "worker"
    process = harness(master_file, logs)
    try:
        ready(client, process, logs)
        midway = step_done(client, "a508-1", 1, 10)
        held = [(status(client, w.id), fetched(client, w.id).enqueued_at) for w in waiting]
        found = settled(client, [long.id, *(w.id for w in waiting)], 25)
    finally:
        workertools.stop(process)
    said = workertools.messages(logs)
    assert midway, said[-20:]
    assert held == [(JobStatus.QUEUED, w.enqueued_at) for w in waiting]
    assert found == [JobStatus.FINISHED] * 4, said[-20:]
    long.refresh()
    assert long.return_value() == 3
    for job in waiting:
        job.refresh()
        assert job.started_at is not None and long.ended_at is not None
        assert job.started_at >= long.ended_at


def test_a508_contract_term_holds_with_a_short_rq_default(
    tmp_path: Path, master_file: masterkeys.MasterFile, client: Redis
) -> None:
    """A508 (3): умолчание rq `Queue.DEFAULT_TIMEOUT` = 2 с и признак жизни под задачей раз в 1 с;
    две задачи по 3 шага по 2 с — через договор без `job_timeout` и записанная в очередь мимо
    постановки вовсе без срока — обе доходят до конца; главный процесс жив, регистрация на месте и
    по ходу задач, и после."""
    queue = audit_queue(client)
    contracted = queue.enqueue(worker_jobs.steps, "a508-3a", 3, 2.0)
    bypass = make(
        client,
        "worker_jobs.steps",
        args=["a508-3b", 3, 2.0],
        origin="audits",
        status=JobStatus.QUEUED,
    )
    bypass.save()
    queue.push_job_id(bypass.id)
    logs = tmp_path / "worker"
    short = {worker_jobs.RQ_DEFAULT_TIMEOUT: "2", worker_jobs.MONITORING: "1"}
    process = harness(master_file, logs, **short)
    try:
        ready(client, process, logs)
        time.sleep(3)
        during = workertools.registrations(client)
        found = settled(client, [contracted.id, bypass.id], 25)
        alive = process.poll() is None
        after = workertools.registrations(client)
    finally:
        workertools.stop(process)
    assert found == [JobStatus.FINISHED] * 2, workertools.messages(logs)[-20:]
    assert (len(during), len(after), alive) == (1, 1, True)
