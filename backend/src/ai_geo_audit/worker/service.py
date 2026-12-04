"""Воркер очереди аудитов (Ч3.2а): подкласс `rq.Worker` на очереди договора — мягкая остановка и
срок задачи; клиент rq и проверка очереди на входе. Это функции и методы: их зовут тесты в процессе
(L175).
"""

from __future__ import annotations

import logging
import os
import signal
from types import FrameType

from redis import Redis
from redis.exceptions import RedisError
from rq import Queue, Worker
from rq.job import Job

from ai_geo_audit.queue.contract import QUEUE_NAME, SERIALIZER, AuditQueue
from ai_geo_audit.worker import stop
from ai_geo_audit.worker.jobs import AuditJob

log = logging.getLogger("ai_geo_audit.worker")

#: Признак жизни в простое — раз в `WORKER_TTL_SECONDS` − 15 с (ожидание задачи rq): 45 с.
WORKER_TTL_SECONDS = 60
#: Признак жизни под задачей — раз в 30 с, как умолчание rq (`rq/defaults.py:38`), явно: его же
#: подставляет обвязка тестов срока (A508 (3)).
JOB_MONITORING_INTERVAL_SECONDS = 30
#: Срок сокета клиента rq — не меньше ожидания задачи (`worker_ttl` − 15 = 45 с, A500).
RQ_SOCKET_TIMEOUT_SECONDS = WORKER_TTL_SECONDS
#: Предел проверки очереди на входе (A501 (4)): молчащий Redis — отказ словами, а не 55 с rq.
QUEUE_CHECK_SECONDS = 5


class AuditWorker(Worker):
    """Воркер очереди договора: первый сигнал главному — передача SIGTERM процессу задачи, второй
    SIGTERM — без холодной остановки, второй SIGINT — холодная, как у rq (A502–A505)."""

    def procline(self, message: str) -> None:
        """Имя процесса не меняем: `setproctitle` (в окружении разработки — от `mutmut`) на macOS
        роняет или вешает процесс задачи после форка, переменная Р53 не спасает (пробы 3б и 3в,
        decisions); в образе пакета нет."""

    def setup_work_horse_signals(self) -> None:
        """В процессе задачи: SIGTERM — флаг «остановись на границе шага», SIGINT не действует."""
        stop.arm()

    def handle_warm_shutdown_request(self) -> None:
        """Первый сигнал главному (`request_stop` rq): процесс задачи есть — передать ему SIGTERM,
        он кончит задачу на границе шага (A503); нет — выход прямо из ожидания (A502)."""
        if self.horse_pid:
            os.kill(self.horse_pid, signal.SIGTERM)
            log.info(
                "воркер: просьба остановиться передана задаче %s (процесс %s)",
                self.get_current_job_id(),
                self.horse_pid,
            )
        else:
            log.info("воркер: просьба остановиться, задачи нет — выхожу")

    def request_force_stop(self, signum: int, frame: FrameType | None) -> None:
        """Второй сигнал главному — его `request_stop` rq ставит на оба: SIGTERM — запись, без
        холодной остановки (A505 (1)); SIGINT — холодная остановка rq (A505 (2))."""
        if signum == signal.SIGTERM:
            log.info("воркер: остановка уже идёт")
            return
        super().request_force_stop(signum, frame)

    def execute_job(self, job: Job, queue: Queue) -> None:
        """Задаче вовсе без срока — срок договора до форка и монитора: монитор rq считает от
        `job.timeout`, а процесс задачи берёт умолчание класса очереди (т2[П]1, A508 (3))."""
        job.timeout = job.timeout or self.queue_class.DEFAULT_TIMEOUT
        super().execute_job(job, queue)


def rq_client(url: str) -> Redis:
    """Клиент, которого получает rq: срок сокета не меньше ожидания задачи (A500)."""
    return Redis.from_url(url, socket_timeout=RQ_SOCKET_TIMEOUT_SECONDS)


def build(connection: Redis) -> AuditWorker:
    """Воркер на очереди договора, переданной именем: rq строит её с классом очереди договора и
    классом задачи из списка, их же берёт уборка реестров (`rq/worker/base.py:190–203`,
    `rq/registry.py:598–600`); сериализатор JSON, признак жизни — по `WORKER_TTL_SECONDS`."""
    return AuditWorker(
        [QUEUE_NAME],
        connection=connection,
        queue_class=AuditQueue,
        job_class=AuditJob,
        serializer=SERIALIZER,
        worker_ttl=WORKER_TTL_SECONDS,
        job_monitoring_interval=JOB_MONITORING_INTERVAL_SECONDS,
    )


def check_queue(url: str) -> str | None:
    """Проверка очереди своим клиентом без повторов (у соединения клиента из `from_url` без
    `retry` — `Retry(NoBackoff(), 0)`, redis-py 8.1), срок — `QUEUE_CHECK_SECONDS`. None — очередь
    ответила, иначе имя класса ошибки: без адреса, его несёт текст ошибки клиента (A501 (3)–(4))."""
    client = Redis.from_url(url, socket_timeout=QUEUE_CHECK_SECONDS)
    try:
        client.ping()
    except RedisError as error:
        return type(error).__name__
    finally:
        client.close()
    return None


def run(url: str) -> None:
    """Слушать очередь до остановки; планировщик выключен (В6)."""
    worker = build(rq_client(url))
    log.info("воркер: слушаю очередь %s", QUEUE_NAME)
    worker.work(with_scheduler=False)
    log.info("воркер: остановлен")
