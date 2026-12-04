"""Здоровье воркера (Ч3.2а, A506): `python -m ai_geo_audit.worker.health` — воркер этого хоста
зарегистрирован в очереди договора, и его признак жизни свежий; иначе код 1 и одна строка без
адреса и пароля. Проба делает то, что потребитель (L149): читает регистрацию и признак жизни, а не
`PING`. Разбор — функции, их зовут тесты в процессе (L175); запрос — свой клиент без повторов,
общий срок держит поток-демон и `join` от вызова, а не предел сокета (L83, L148).
"""

from __future__ import annotations

import datetime
import socket
import threading
from collections.abc import Iterable, Mapping
from typing import cast

from pydantic import ValidationError
from redis import Redis
from redis.exceptions import RedisError
from rq.utils import now, utcparse
from rq.worker_registration import WORKERS_BY_QUEUE_KEY

from ai_geo_audit.queue.contract import QUEUE_NAME
from ai_geo_audit.refusal import invalid_settings

try:
    from ai_geo_audit import config
except ValidationError as invalid:
    raise SystemExit(invalid_settings("worker", invalid)) from None

#: Порог свежести признака жизни: вдвое реже самого редкого признака — страж A506 (7) держит
#: признак в простое и под задачей не реже раза в 60 с (т[М]1).
FRESHNESS_SECONDS = 120
#: Общий срок команды от вызова (A506 (5)).
HEALTH_SECONDS = 5
NOT_REGISTERED = f"воркер не зарегистрирован в очереди {QUEUE_NAME}"
STALE = f"признак жизни воркера старше {FRESHNESS_SECONDS} с"
NO_QUEUE = "очередь не ответила"


def registrations(client: Redis) -> list[dict[bytes, bytes]]:
    """Регистрации воркеров очереди договора — поля по ключам её реестра в rq; ключ, чей срок
    истёк, даёт пустую регистрацию. Клиент без `decode_responses`: ключи и значения — байты."""
    keys = client.smembers(WORKERS_BY_QUEUE_KEY % QUEUE_NAME)
    return [cast("dict[bytes, bytes]", client.hgetall(key)) for key in keys]


def heartbeat(registration: Mapping[bytes, bytes]) -> datetime.datetime | None:
    """Последний признак жизни регистрации; поля нет или оно не разбирается — None."""
    try:
        return utcparse(registration[b"last_heartbeat"].decode())
    except (KeyError, UnicodeDecodeError, ValueError):
        return None


def verdict(found: Iterable[Mapping[bytes, bytes]], host: str, at: datetime.datetime) -> str | None:
    """None — воркер хоста `host` зарегистрирован и его признак жизни на момент `at` не старше
    порога; иначе причина одной строкой."""
    ours = [r for r in found if r.get(b"hostname") == host.encode()]
    if not ours:
        return NOT_REGISTERED
    beats = [beat for beat in map(heartbeat, ours) if beat is not None]
    if not beats or at - max(beats) > datetime.timedelta(seconds=FRESHNESS_SECONDS):
        return STALE
    return None


def _probe(url: str, host: str, found: list[str | None]) -> None:
    """Запрос и разбор — в потоке `check`. Клиент из `from_url` без `retry`: у его соединения
    `Retry(NoBackoff(), 0)` (decisions, L147); сбой клиента — «очередь не ответила»."""
    try:
        client = Redis.from_url(url)
    except ValueError:
        found.append(NO_QUEUE)
        return
    try:
        found.append(verdict(registrations(client), host, now()))
    except RedisError:
        found.append(NO_QUEUE)
    finally:
        client.close()


def check(url: str, host: str) -> str | None:
    """Причина нездоровья воркера хоста `host` или None — не дольше `HEALTH_SECONDS` от вызова:
    поток-демон, который не ответил к сроку, — «очередь не ответила»."""
    found: list[str | None] = []
    probe = threading.Thread(target=_probe, args=(url, host, found), daemon=True)
    probe.start()
    probe.join(HEALTH_SECONDS)
    return found[0] if found else NO_QUEUE


def main() -> None:
    """Здоров — код 0 без вывода; иначе код 1 и одна строка причины."""
    problem = check(config.storage.redis_url.get_secret_value(), socket.gethostname())
    if problem is not None:
        raise SystemExit(problem)


if __name__ == "__main__":
    main()
