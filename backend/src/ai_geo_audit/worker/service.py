"""Воркер очереди аудитов (Ч3.2а): подкласс `rq.Worker` на очереди договора, клиент rq и проверка
очереди на входе. Это функции: их зовут тесты в процессе (L175).
"""

from __future__ import annotations

import logging

from redis import Redis
from redis.exceptions import RedisError
from rq import Worker

from ai_geo_audit.queue.contract import QUEUE_NAME, SERIALIZER, audit_queue

log = logging.getLogger("ai_geo_audit.worker")

#: Признак жизни в простое — раз в `WORKER_TTL_SECONDS` − 15 с (ожидание задачи rq): 45 с.
WORKER_TTL_SECONDS = 60
#: Срок сокета клиента rq — не меньше ожидания задачи (`worker_ttl` − 15 = 45 с, A500).
RQ_SOCKET_TIMEOUT_SECONDS = WORKER_TTL_SECONDS
#: Предел проверки очереди на входе (A501 (4)): молчащий Redis — отказ словами, а не 55 с rq.
QUEUE_CHECK_SECONDS = 5


class AuditWorker(Worker):
    """Воркер очереди договора."""

    def procline(self, message: str) -> None:
        """Имя процесса не меняем: `setproctitle` (в окружении разработки — от `mutmut`) на macOS
        роняет или вешает процесс задачи после форка, переменная Р53 не спасает (пробы 3б и 3в,
        decisions); в образе пакета нет."""


def rq_client(url: str) -> Redis:
    """Клиент, которого получает rq: срок сокета не меньше ожидания задачи (A500)."""
    return Redis.from_url(url, socket_timeout=RQ_SOCKET_TIMEOUT_SECONDS)


def build(connection: Redis) -> AuditWorker:
    """Воркер на очереди договора: сериализатор JSON, признак жизни — по `WORKER_TTL_SECONDS`."""
    return AuditWorker(
        [audit_queue(connection)],
        connection=connection,
        serializer=SERIALIZER,
        worker_ttl=WORKER_TTL_SECONDS,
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
