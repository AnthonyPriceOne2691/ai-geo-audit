"""Подделки сети для тестов пакета `net` (Ч4.1а). Ложный DNS отвечает формой `getaddrinfo` и
пишет вызовы: тест видит, что подмена стоит (L38). Числовые формы он отдаёт настоящему
распознавателю с `AI_NUMERICHOST` — мимо запрета сети тестов (A30), без запроса в DNS. Сайт —
подмена внутреннего транспорта; внутренняя служба — настоящий сокет на петле. Службу и клиентов
тест закрывает сам, `async with` (L150, L228)."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

import httpx
import netguard
import pytest

INNER = "10.1.2.3"
PUBLIC = "93.184.216.34"
#: Свой ответ имени: адреса или исключение распознавателя.
Answer = list[str] | BaseException


class FakeDns:
    """Распознаватель теста: имя на `.inner.test` — `10.1.2.3`, прочие — `93.184.216.34`;
    `answers` — свой ответ имени или итератор ответов по вызовам (L187); `calls` — имена по
    порядку вызовов. `gate` — событие, которого распознаватель ждёт до 2 с, `delay` — его сон."""

    def __init__(self) -> None:
        self.answers: dict[str, Answer | Iterator[Answer]] = {}
        self.calls: list[str] = []
        self.gate: threading.Event | None = None
        self.delay = 0.0

    def __call__(self, name: str | bytes, port: Any, *_: Any, **__: Any) -> list[tuple[Any, ...]]:
        # Соединение anyio спрашивает имя байтами IDNA, проверка — строкой: как и настоящий.
        host = name.decode() if isinstance(name, bytes) else name
        self.calls.append(host)
        if self.gate is not None and not self.gate.wait(timeout=2):
            raise socket.gaierror(socket.EAI_AGAIN, "распознаватель теста не дождался события")
        time.sleep(self.delay)
        try:
            return list(
                netguard.REAL["getaddrinfo"](
                    host, port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST
                )
            )
        except socket.gaierror:
            pass
        answer = self.answers.get(host, [INNER] if host.endswith(".inner.test") else [PUBLIC])
        if isinstance(answer, Iterator):
            answer = next(answer)
        if isinstance(answer, BaseException):
            raise answer
        return [_info(address, port) for address in answer]


def install_dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    """Ложный DNS вместо `socket.getaddrinfo` на время теста."""
    fake = FakeDns()
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    return fake


def _info(address: str, port: Any) -> tuple[Any, ...]:
    """Строка ответа `getaddrinfo` для адреса: семейство, тип, протокол, имя, адрес сокета."""
    if ":" in address:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port or 0, 0, 0))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port or 0))


class Slices(httpx.AsyncByteStream):
    """Тело кусками по `size` байт — как с сети мелкими пакетами."""

    def __init__(self, body: bytes, size: int) -> None:
        self.body, self.size = body, size

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for start in range(0, len(self.body), self.size):
            yield self.body[start : start + self.size]


class Site(httpx.AsyncBaseTransport):
    """Сайт: ответ по «хост/путь» — код и заголовки, тело — `body`; иного пути нет — 200.
    `requests` — запросы, которые дошли до внутреннего транспорта. Тело — потоком, как с сети, с
    `Content-Length`: ответ с `content=` httpx читает и распаковывает сразу, сам (проба 13);
    `piece` — кусок сети в байтах, 0 — тело одним куском."""

    def __init__(self, routes: dict[str, tuple[int, dict[str, str]]] | None = None) -> None:
        self.routes = dict(routes or {})
        self.body = b"ok"
        self.piece = 0
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, headers = self.routes.get(f"{request.url.host}{request.url.path}", (200, {}))
        headers = {"Content-Length": str(len(self.body)), **headers}
        stream = Slices(self.body, self.piece) if self.piece else httpx.ByteStream(self.body)
        return httpx.Response(status, headers=headers, stream=stream, request=request)


class Router(httpx.AsyncBaseTransport):
    """Внутренний транспорт теста: `site.example` — Сайт, прочие имена — настоящий транспорт
    защиты; `passed` — адреса запросов, ушедших в настоящий."""

    def __init__(self, site: Site, real: httpx.AsyncBaseTransport) -> None:
        self.site, self.real = site, real
        self.passed: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "site.example":
            return await self.site.handle_async_request(request)
        self.passed.append(str(request.url))
        return await self.real.handle_async_request(request)

    async def aclose(self) -> None:
        await self.real.aclose()


#: Ответ службы сценарием: читает и пишет сам, возвращается, когда клиент закрыл соединение.
Script = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


class InnerService:
    """Внутренняя служба: настоящий сокет на `127.0.0.1`, считает соединения и принятые байты;
    отвечает `ok`, или, с `silent`, принимает и молчит, или — сценарием `answer`; `client_closed` —
    клиент закрыл соединение, пока служба молчала или шла по сценарию."""

    def __init__(self, *, silent: bool = False, answer: Script | None = None) -> None:
        self.silent = silent
        self.answer = answer
        self.connections = 0
        self.received = 0
        self.client_closed = asyncio.Event()
        self.port = 0
        self._server: asyncio.Server | None = None
        self._writers: list[asyncio.StreamWriter] = []

    async def __aenter__(self) -> InnerService:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        assert self._server is not None
        self._server.close()
        for writer in self._writers:
            writer.close()
        await self._server.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.append(writer)
        try:
            self.received += len(await reader.readuntil(b"\r\n\r\n"))
        except (asyncio.IncompleteReadError, ConnectionError) as cut:
            self.received += len(getattr(cut, "partial", b""))
            return
        if self.silent:
            if not await reader.read():
                self.client_closed.set()
            return
        if self.answer is not None:
            with contextlib.suppress(ConnectionError):
                await self.answer(reader, writer)
            self.client_closed.set()
            return
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
