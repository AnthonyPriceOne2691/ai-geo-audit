"""Вход воркера (Ч3.2а, A500, A501): `python -m ai_geo_audit.worker` подпроцессом и функции входа и
сервиса в процессе — порчи копии судятся только ими (L175)."""

from __future__ import annotations

import datetime
import importlib
import json
import logging
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import masterkeys
import pytest
import redis_fakes
import redistools
import workertools
from redis import Redis
from rq import Queue
from rq.job import Job
from rq.serializers import JSONSerializer
from rq.worker import base as rq_base

from ai_geo_audit import config
from ai_geo_audit.queue.contract import JOB_TIMEOUT_SECONDS, AuditQueue, audit_queue
from ai_geo_audit.worker import service
from ai_geo_audit.worker.jobs import AuditJob

LISTENING = "воркер: слушаю очередь audits"
#: Годный боевой адрес базы для процесса `worker` (роль `audit_app`, пароль длиннее 12 знаков).
PROD_WORD = "prod-words-123456"
PROD_DSN = f"postgresql+asyncpg://audit_app:{PROD_WORD}@db:5432/audit"
NO_QUEUE = (
    "Процесс «worker» не стартует в боевом режиме:\n"
    "  REDIS_URL — в бою задаётся явно: умолчание ведёт на машину разработчика"
)


def output(logs: Path) -> str:
    return logs.with_suffix(".out").read_text("utf-8") + logs.with_suffix(".err").read_text("utf-8")


def ended(env: dict[str, str], logs: Path, limit: float) -> tuple[int | None, float, str]:
    """Воркер, который должен кончиться сам: код выхода (None — не кончился за `limit` с), время
    от запуска до выхода, весь вывод. Снятие — в самом тесте (L228)."""
    started = time.monotonic()
    process = workertools.start(env, logs)
    try:
        code: int | None = process.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        code = None
    took = time.monotonic() - started
    workertools.stop(process)
    return code, took, output(logs)


def in_thread(call: Callable[[], object], limit: float) -> tuple[object, float]:
    """Вызов в потоке-демоне с рамкой: итог и время; не кончился за `limit` с — отказ теста."""
    found: list[object] = []
    started = time.monotonic()
    worker = threading.Thread(target=lambda: found.append(call()), daemon=True)
    worker.start()
    worker.join(limit)
    took = time.monotonic() - started
    assert found, f"вызов не кончился за {limit} с"
    return found[0], took


def test_a500_worker_registers_writes_json_and_lives(
    tmp_path: Path, master_file: masterkeys.MasterFile
) -> None:
    """A500: годный конфиг разработки, `LOG_FORMAT=json` — не позже 10 с в Redis ровно один
    воркер очереди `audits` с `hostname` этой машины и `last_heartbeat` не старше 10 с; через 5 с
    процесс жив; каждая строка stdout и stderr — наш JSON (своего обработчика rq не ставит), среди
    них — «воркер: слушаю очередь audits» с `ts` на `+0000`."""
    db = redistools.session_db()
    redistools.flush(db)
    client = redistools.client(db)
    logs = tmp_path / "worker"
    env = workertools.worker_env(redistools.current_url(), str(master_file.path))
    process = workertools.start(env, logs)
    try:
        found = workertools.wait_registered(client, process, 10)
        seen = datetime.datetime.now(datetime.UTC)
        time.sleep(5)
        alive = process.poll() is None
    finally:
        workertools.stop(process)
    text = output(logs)
    assert len(found) == 1, text[-1500:]
    beat = datetime.datetime.fromisoformat(found[0][b"last_heartbeat"].decode())
    assert found[0][b"hostname"].decode() == socket.gethostname()
    assert datetime.timedelta(0) <= seen - beat <= datetime.timedelta(seconds=10)
    assert alive, text[-1500:]
    records = [json.loads(line) for line in text.splitlines() if line]
    assert all(isinstance(r, dict) for r in records), text[-1500:]
    [listening] = [r for r in records if r["message"] == LISTENING]
    assert listening["ts"].endswith("+0000")


def test_a500_rq_client_socket_outlasts_the_blocking_wait() -> None:
    """A500: у клиента, которого сервис отдаёт rq, срок сокета не меньше блокирующего ожидания
    задачи — `worker_ttl` − 15 = 45 с: ожидание не рвётся ошибкой сокета. Срок читается до воркера:
    rq сам поднимает срок сокета до 55 с (`rq/worker/base.py:426`)."""
    client = service.rq_client(redistools.current_url())
    try:
        limit = client.connection_pool.connection_kwargs["socket_timeout"]
        worker = service.build(client)
        assert worker.dequeue_timeout == 45
        assert limit >= worker.dequeue_timeout
    finally:
        client.close()


def test_a500_worker_takes_the_contract_queue_in_json() -> None:
    """A500: воркер очереди `audits` — на объекте договора: класс `AuditQueue` с классом задачи из
    списка `AuditJob` (их же берёт уборка реестров, A507 (5)) и у очереди, и у воркера (срок задачи
    без срока, A508 (3)); сериализатор JSON у очереди и у воркера; признак жизни — по `worker_ttl`
    60 с и раз в 30 с под задачей."""
    client = redistools.client(redistools.session_db())
    worker = service.build(client)
    queues = [(type(q), q.name, q.serializer, q.job_class) for q in worker.queues]
    assert queues == [(AuditQueue, "audits", JSONSerializer, AuditJob)]
    assert (worker.queue_class, worker.job_class) == (AuditQueue, AuditJob)
    assert (worker.serializer, worker.worker_ttl) == (JSONSerializer, 60)
    assert worker.job_monitoring_interval == 30


def test_a500_worker_numbers_come_from_the_service_at_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A500: `worker_ttl` и интервал признака жизни под задачей воркер берёт из констант сервиса
    при сборке — так до него доходят подстановки обвязки (A508 (3), A506 (6)); без аргумента он
    взял бы умолчание rq, а 30 с интервала с ним совпадают."""
    monkeypatch.setattr(service, "WORKER_TTL_SECONDS", 5)
    monkeypatch.setattr(service, "JOB_MONITORING_INTERVAL_SECONDS", 2)
    worker = service.build(redistools.client(redistools.session_db()))
    assert (worker.worker_ttl, worker.job_monitoring_interval) == (5, 2)


def test_a508_job_through_the_contract_carries_the_contract_term() -> None:
    """A508 (2): задача, поставленная через договор без `job_timeout`, несёт в Redis срок
    договора — 8 ч числом (спека, «Non-functional»; ТЗ:80), а не умолчание rq
    `Queue.DEFAULT_TIMEOUT` (180 с): срок ставит объект очереди при постановке."""
    db = redistools.session_db()
    client = redistools.client(db)
    try:
        job = audit_queue(client).enqueue("ai_geo_audit.worker.no_such_job")
        stored = Job.fetch(job.id, connection=client, serializer=JSONSerializer)
        assert stored.timeout == JOB_TIMEOUT_SECONDS == 8 * 3600 != Queue.DEFAULT_TIMEOUT
    finally:
        redistools.flush(db)


def test_worker_does_not_rename_its_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Имя процесса воркер не меняет: заглушка `setprocname` rq не вызвана — `setproctitle` на macOS
    роняет или вешает процесс задачи после форка (decisions, пробы 3б и 3в)."""
    called: list[str] = []
    monkeypatch.setattr(rq_base, "setprocname", called.append)
    service.build(redistools.client(redistools.session_db())).procline("проба")
    assert called == []


def test_a500_run_listens_without_scheduler_and_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A500: `run` отдаёт воркеру клиента rq этого адреса, слушает без планировщика (В6) и пишет
    «воркер: слушаю очередь audits» до работы и «воркер: остановлен» после."""
    built: list[Redis] = []
    works: list[dict[str, object]] = []

    class Worker:
        def work(self, **options: object) -> None:
            works.append(options)

    monkeypatch.setattr(service, "build", lambda connection: built.append(connection) or Worker())
    with caplog.at_level(logging.INFO, logger="ai_geo_audit.worker"):
        service.run(redistools.current_url())
    said = [r.getMessage() for r in caplog.records if r.name == "ai_geo_audit.worker"]
    assert said == [LISTENING, "воркер: остановлен"]
    assert works == [{"with_scheduler": False}]
    [client] = built
    assert client.connection_pool.connection_kwargs["socket_timeout"] >= 45
    client.close()


def test_a501_queue_check_passes_a_live_queue() -> None:
    """A501: живая очередь — проверка молчит (None)."""
    assert service.check_queue(redistools.current_url()) is None


def test_a501_queue_check_names_the_refused_connection() -> None:
    """A501 (3): свободный порт на петле — имя класса ошибки `ConnectionError`, без адреса."""
    assert service.check_queue(redis_fakes.url(redis_fakes.closed_port())) == "ConnectionError"


def test_a501_queue_check_cuts_a_silent_queue_by_its_limit() -> None:
    """A501 (4): «Redis» принимает и молчит — `TimeoutError` за предел проверки (5 с) одной
    попыткой: не раньше предела и не позже 7 с, без повторов."""
    with redis_fakes.running(silent=True) as fake:
        found, took = in_thread(lambda: service.check_queue(fake.url), 10)
    assert found == "TimeoutError"
    assert service.QUEUE_CHECK_SECONDS == 5
    assert service.QUEUE_CHECK_SECONDS - 0.5 <= took <= 7


def test_a501_queue_check_limit_is_the_code_constant(monkeypatch: pytest.MonkeyPatch) -> None:
    """A501 (4): предел проверки очереди — константа в коде, а не умолчание redis-py (тоже 5 с):
    подставленный предел 1 с обрывает молчащий «Redis» за 1 с."""
    monkeypatch.setattr(service, "QUEUE_CHECK_SECONDS", 1)
    with redis_fakes.running(silent=True) as fake:
        found, took = in_thread(lambda: service.check_queue(fake.url), 10)
    assert found == "TimeoutError"
    assert 0.5 <= took <= 2, f"{took:.1f} с"


@pytest.fixture
def entry(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Модуль входа в процессе; журналы и крючки процесса — подставные: тест не трогает
    обработчики процесса pytest."""
    module = importlib.import_module("ai_geo_audit.worker.__main__")
    monkeypatch.setattr(module, "setup_logging", lambda: None)
    monkeypatch.setattr(module, "guard_process", lambda: None)
    return module


def test_a501_entry_in_prod_without_queue_address_names_it(
    entry: ModuleType, monkeypatch: pytest.MonkeyPatch, master_file: masterkeys.MasterFile
) -> None:
    """A501 (2) в процессе: боевой режим без `REDIS_URL`, прочее годно — отказ ровно строкой
    проверки старта процесса «worker» с именем `REDIS_URL`; очередь не проверяется."""
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("DATABASE_URL", PROD_DSN)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(config, "app", config.AppSettings())
    monkeypatch.setattr(config, "storage", config.StorageSettings())
    monkeypatch.setattr(service, "check_queue", lambda url: pytest.fail("очередь до проверки"))
    with pytest.raises(SystemExit) as refusal:
        entry.main()
    assert str(refusal.value) == NO_QUEUE


def test_a501_entry_refuses_when_the_queue_does_not_answer(
    entry: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A501 (3)–(4) в процессе: очередь не ответила — отказ одной строкой с именем класса ошибки;
    проверяется адрес очереди из конфига, воркер не стартует."""
    checked: list[str] = []
    ran: list[str] = []
    monkeypatch.setattr(service, "check_queue", lambda url: checked.append(url) or "TimeoutError")
    monkeypatch.setattr(service, "run", ran.append)
    with pytest.raises(SystemExit) as refusal:
        entry.main()
    assert str(refusal.value) == "воркер: очередь не ответила — TimeoutError"
    assert (checked, ran) == ([config.storage.redis_url.get_secret_value()], [])


def test_a500_entry_runs_the_worker_on_the_config_queue(
    entry: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A500 в процессе: очередь ответила — воркер слушает адрес очереди из конфига."""
    ran: list[str] = []
    monkeypatch.setattr(service, "check_queue", lambda url: None)
    monkeypatch.setattr(service, "run", ran.append)
    entry.main()
    assert ran == [config.storage.redis_url.get_secret_value()]


def test_a500_entry_sets_logs_and_hooks_before_the_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """A500 в процессе: журналы и крючки процесса (`guard_process`, L55) — первыми, до проверки
    старта; проверка очереди — после неё, воркер — последним. Без крючков необработанное
    исключение процесса ушло бы в вывод мимо нашего формата."""
    module = importlib.import_module("ai_geo_audit.worker.__main__")
    seen: list[str] = []
    monkeypatch.setattr(module, "setup_logging", lambda: seen.append("журналы"))
    monkeypatch.setattr(module, "guard_process", lambda: seen.append("крючки"))
    monkeypatch.setattr(module, "check_startup", lambda process: seen.append(f"старт {process}"))
    monkeypatch.setattr(service, "check_queue", lambda url: seen.append("очередь"))
    monkeypatch.setattr(service, "run", lambda url: seen.append("воркер"))
    module.main()
    assert seen == ["журналы", "крючки", "старт worker", "очередь", "воркер"]


def test_a501_bad_setting_refuses_in_words(
    tmp_path: Path, master_file: masterkeys.MasterFile
) -> None:
    """A501 (1): `DB_TASK_POOL_SIZE=0` — код не 0 не позже 10 с, имя и причина словами, без
    трассировки и без введённого значения."""
    env = workertools.worker_env(redistools.current_url(), str(master_file.path))
    code, _took, text = ended(env | {"DB_TASK_POOL_SIZE": "0"}, tmp_path / "pool", 10)
    assert code not in (None, 0), text[-1500:]
    assert text.strip().splitlines() == [
        "Процесс «worker» не стартует, негодные настройки:",
        "  DB_TASK_POOL_SIZE — Input should be greater than or equal to 1",
    ]


def test_a501_prod_without_queue_address_refuses_by_the_startup_check(
    tmp_path: Path, master_file: masterkeys.MasterFile
) -> None:
    """A501 (2): `APP_ENV=prod` без `REDIS_URL`, прочее годно — код не 0 не позже 10 с, строка
    проверки старта процесса «worker» с именем `REDIS_URL`; ни трассировки, ни пароля базы."""
    env = workertools.worker_env(redistools.current_url(), str(master_file.path))
    env |= {"APP_ENV": "prod", "DATABASE_URL": PROD_DSN}
    del env["REDIS_URL"]
    code, _took, text = ended(env, tmp_path / "prod", 10)
    assert code not in (None, 0), text[-1500:]
    assert text.strip() == NO_QUEUE
    assert PROD_WORD not in text


def test_a501_closed_queue_port_is_one_line(
    tmp_path: Path, master_file: masterkeys.MasterFile
) -> None:
    """A501 (3): `REDIS_URL` с паролем на свободный порт петли — код не 0 не позже 10 с, одна
    строка «воркер: очередь не ответила — ConnectionError»; ни адреса, ни пароля."""
    port = redis_fakes.closed_port()
    env = workertools.worker_env(redis_fakes.url(port), str(master_file.path))
    code, _took, text = ended(env, tmp_path / "closed", 10)
    assert code not in (None, 0), text[-1500:]
    assert text.strip().splitlines() == ["воркер: очередь не ответила — ConnectionError"]
    assert redis_fakes.PASSWORD not in text and str(port) not in text


def test_a501_silent_queue_is_cut_by_the_check_limit(
    tmp_path: Path, master_file: masterkeys.MasterFile
) -> None:
    """A501 (4): «Redis» принимает соединение и молчит — та же строка с `TimeoutError` не позже
    7 с от запуска: своя проверка очереди со сроком 5 с, а не 55 с ожидания rq."""
    with redis_fakes.running(silent=True) as fake:
        env = workertools.worker_env(fake.url, str(master_file.path))
        code, took, text = ended(env, tmp_path / "silent", 10)
    assert code not in (None, 0), text[-1500:]
    assert text.strip().splitlines() == ["воркер: очередь не ответила — TimeoutError"]
    assert took <= 7, f"{took:.1f} с"
    assert redis_fakes.PASSWORD not in text and str(fake.port) not in text
