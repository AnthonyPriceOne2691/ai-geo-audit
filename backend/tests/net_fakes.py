"""Подделки сети для тестов пакета `net` (Ч4.1а). Ложный DNS отвечает формой `getaddrinfo` и
пишет вызовы: тест видит, что подмена стоит (L38). Числовые формы он отдаёт настоящему
распознавателю с `AI_NUMERICHOST` — мимо запрета сети тестов (A30), без запроса в DNS."""

from __future__ import annotations

import socket
from typing import Any

import netguard

INNER = "10.1.2.3"
PUBLIC = "93.184.216.34"
#: Свой ответ имени: адреса или исключение распознавателя.
Answer = list[str] | BaseException


class FakeDns:
    """Распознаватель теста: имя на `.inner.test` — `10.1.2.3`, прочие — `93.184.216.34`;
    `answers` — свой ответ имени; `calls` — имена по порядку вызовов."""

    def __init__(self) -> None:
        self.answers: dict[str, Answer] = {}
        self.calls: list[str] = []

    def __call__(self, host: str, port: Any, *_: Any, **__: Any) -> list[tuple[Any, ...]]:
        self.calls.append(host)
        try:
            return list(
                netguard.REAL["getaddrinfo"](
                    host, port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST
                )
            )
        except socket.gaierror:
            pass
        answer = self.answers.get(host, [INNER] if host.endswith(".inner.test") else [PUBLIC])
        if isinstance(answer, BaseException):
            raise answer
        return [_info(address, port) for address in answer]


def _info(address: str, port: Any) -> tuple[Any, ...]:
    """Строка ответа `getaddrinfo` для адреса: семейство, тип, протокол, имя, адрес сокета."""
    if ":" in address:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port or 0, 0, 0))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port or 0))
