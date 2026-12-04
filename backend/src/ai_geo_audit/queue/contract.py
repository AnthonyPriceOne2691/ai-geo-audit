"""Договор очереди аудитов (Ч3.2): имя, сериализатор, сроки и имена задач; постановка — Ч3.3.

Задачу ставят только через фабрику `audit_queue()`: срок задаче даёт объект очереди при постановке
(`rq/queue.py:598–601`), у простого `rq.Queue` это 180 с.
"""

from __future__ import annotations

from redis import Redis
from rq import Queue
from rq.serializers import JSONSerializer

QUEUE_NAME = "audits"
#: Внешний предел задачи, пока нет живости Ч3.4: самый долгий аудит по ТЗ — около 6 ч, плюс треть.
#: Срок по объёму работы ставит постановка Ч3.3, ниже этой константы.
JOB_TIMEOUT_SECONDS = 8 * 3600
#: Предел шага (В4): шаг спрашивает `stop_requested()` на границе и перед каждым внешним запросом.
LONGEST_STEP_SECONDS = 60
#: Имена задач договора; функции — у воркера (`worker/jobs.py`). В Ч3.2а пусто: первую задачу
#: ставит Ч3.3.
JOB_NAMES: frozenset[str] = frozenset()
SERIALIZER = JSONSerializer


class AuditQueue(Queue):
    """Очередь договора: срок задачи по умолчанию — `JOB_TIMEOUT_SECONDS`, а не 180 с rq."""

    DEFAULT_TIMEOUT = JOB_TIMEOUT_SECONDS


def audit_queue(connection: Redis) -> AuditQueue:
    """Объект очереди договора: имя, сериализатор JSON и срок договора."""
    return AuditQueue(QUEUE_NAME, connection=connection, serializer=SERIALIZER)
