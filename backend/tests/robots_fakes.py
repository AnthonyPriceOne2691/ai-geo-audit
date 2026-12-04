"""Сайт для чтения robots.txt (Ч4.2): ответы по «хост/путь» — по порядку запросов к нему, последний
повторяется; у ответа код, тело, заголовки и задержка — или исключение вместо ответа. Сайт встаёт
внутренним транспортом клиента защиты Ч4.1а с ложным DNS (`install_site`); время каждого запроса —
для пауз повтора (A447). Настройки обхода — переменными окружения (`crawl_env`)."""

from __future__ import annotations

import asyncio
import ssl
import time
from dataclasses import dataclass, field

import httpcore
import httpx
import pytest
from net_fakes import install_dns

from ai_geo_audit import config
from ai_geo_audit.net import transport

#: robots.txt Сайта — ключ ответов и начало аудита.
ROBOTS = "site.example/robots.txt"
START = "https://site.example/"


@dataclass(frozen=True)
class Reply:
    """Ответ Сайта: код, тело, заголовки, задержка до ответа в секундах."""

    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0


def moved(location: str, *, status: int = 301, delay: float = 0.0) -> Reply:
    """Перенаправление на `location`."""
    return Reply(status, headers={"Location": location}, delay=delay)


def bad_certificate() -> httpx.ConnectError:
    """Отказ TLS, как у httpx 0.28.1 (проба 9 шага 0): `httpx.ConnectError` — `__cause__` —
    `httpcore.ConnectError` — `__context__` — `ssl.SSLCertVerificationError`."""
    inner = httpcore.ConnectError("certificate verify failed")
    inner.__context__ = ssl.SSLCertVerificationError(1, "certificate verify failed")
    error = httpx.ConnectError("certificate verify failed")
    error.__cause__ = inner
    return error


class RobotsSite(httpx.AsyncBaseTransport):
    """Сайт: `serve` — ответы адреса по порядку; `requests` и `times` — запросы, дошедшие до
    внутреннего транспорта, и их время по `time.monotonic`. Адрес без ответов — `KeyError`: тест
    забыл его назвать."""

    def __init__(self) -> None:
        self.routes: dict[str, list[Reply | BaseException]] = {}
        self.requests: list[httpx.Request] = []
        self.times: list[float] = []

    def serve(self, where: str, *replies: Reply | BaseException) -> None:
        """Ответы адреса «хост/путь» по порядку запросов, последний — и дальше."""
        self.routes[where] = list(replies)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        where = f"{request.url.host}{request.url.path}"
        seen = sum(f"{done.url.host}{done.url.path}" == where for done in self.requests)
        self.requests.append(request)
        self.times.append(time.monotonic())
        replies = self.routes[where]
        reply = replies[min(seen, len(replies) - 1)]
        if isinstance(reply, BaseException):
            raise reply
        await asyncio.sleep(reply.delay)
        headers = {"Content-Length": str(len(reply.body)), **reply.headers}
        stream = httpx.ByteStream(reply.body)
        return httpx.Response(reply.status, headers=headers, stream=stream, request=request)


def install_site(monkeypatch: pytest.MonkeyPatch) -> RobotsSite:
    """Сайт вместо внутреннего транспорта клиента защиты и ложный DNS на время теста."""
    install_dns(monkeypatch)
    site = RobotsSite()
    monkeypatch.setattr(transport, "_public_only_transport", lambda verify: site)
    return site


def crawl_env(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    """Настройки обхода из переменных `CRAWL_<имя>` на время теста."""
    for name, value in env.items():
        monkeypatch.setenv(f"CRAWL_{name}", value)
    monkeypatch.setattr(config, "crawl", config.CrawlSettings())
