"""Предел ответа целиком (A435): один срок по часам цикла на проверку, соединение, заголовки и
каждый кусок тела — служба молчит, капает по байту, замирает посреди тела, распознаватель спит:
`ResponseDeadlineError` в рамке времени (L226), соединение закрыто, отказ несёт свой запрос и без
клиента; быстрый ответ — 200; чужой `TimeoutError` до предела — до заголовков и посреди тела — как
есть. Предел ответа 0,3 с, пределы операций 5 с; адрес службы — публичный подменой правила."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

import httpx
import pytest
from net_fakes import FakeDns, InnerService, Script, Site, install_dns

from ai_geo_audit.net import addresses
from ai_geo_audit.net.body import ResponseDeadlineError
from ai_geo_audit.net.transport import GuardedTransport

CUT = "ответ дольше 0,3 с — оборван"


async def drip(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Заголовки, затем по байту каждые 50 мс 2 с."""
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 40\r\n\r\n")
    for _ in range(40):
        await writer.drain()
        await asyncio.sleep(0.05)
        writer.write(b"x")
    await writer.drain()


async def freeze(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Заголовки и половина тела — и тишина, пока клиент не закроет соединение."""
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + b"x" * 500)
    await writer.drain()
    await reader.read()


@pytest.fixture
def public(monkeypatch: pytest.MonkeyPatch) -> None:
    """Правило адреса считает службу на петле публичной: она играет сайт."""
    monkeypatch.setattr(addresses, "is_inner", lambda address: False)


@pytest.mark.usefixtures("public")
async def test_a435_silent_service_is_cut_at_the_deadline() -> None:
    """A435: служба принимает и молчит — «ответ дольше 0,3 с — оборван», это
    `httpx.TimeoutException`, не раньше 0,3 с и не позже 1 с, соединение закрыто."""
    async with InnerService(silent=True) as service:
        guard = GuardedTransport(deadline=0.3)
        async with httpx.AsyncClient(transport=guard, timeout=5) as client:
            started = time.monotonic()
            with pytest.raises(ResponseDeadlineError) as caught:
                await client.get(f"http://127.0.0.1:{service.port}/")
            elapsed = time.monotonic() - started
        await asyncio.wait_for(service.client_closed.wait(), timeout=1)
    assert str(caught.value) == CUT
    assert isinstance(caught.value, httpx.TimeoutException)
    assert 0.3 <= elapsed <= 1


async def test_a435_slow_resolver_is_cut_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """A435: распознаватель теста спит 1 с — тот же отказ в той же рамке; внутренний транспорт не
    вызван."""
    dns: FakeDns = install_dns(monkeypatch)
    dns.delay = 1
    site = Site()
    async with httpx.AsyncClient(transport=GuardedTransport(site, deadline=0.3)) as client:
        started = time.monotonic()
        with pytest.raises(ResponseDeadlineError) as caught:
            await client.get("https://site.example/")
        elapsed = time.monotonic() - started
    assert str(caught.value) == CUT
    assert 0.3 <= elapsed <= 1
    assert site.requests == []


@pytest.mark.usefixtures("public")
async def test_a435_quick_answer_passes() -> None:
    """A435: служба отвечает сразу — 200; расширения ответа внутреннего транспорта на месте
    (`network_stream` — для адреса собеседника у записи страниц)."""
    async with InnerService() as service:
        guard = GuardedTransport(deadline=0.3)
        async with httpx.AsyncClient(transport=guard, timeout=5) as client:
            response = await client.get(f"http://127.0.0.1:{service.port}/")
    assert (response.status_code, response.text) == (200, "ok")
    assert "network_stream" in response.extensions


SLOW_BODY = {"капает": drip, "замирает посреди тела": freeze}


@pytest.mark.usefixtures("public")
@pytest.mark.parametrize("answer", list(SLOW_BODY.values()), ids=list(SLOW_BODY))
async def test_a435_slow_body_is_cut_at_the_deadline(answer: Script) -> None:
    """A435: служба шлёт заголовки, затем байт каждые 50 мс 2 с; шлёт заголовки и половину тела и
    замирает — «ответ дольше 0,3 с — оборван», не раньше 0,3 с и не позже 1 с, соединение
    закрыто."""
    async with InnerService(answer=answer) as service:
        guard = GuardedTransport(deadline=0.3)
        async with httpx.AsyncClient(transport=guard, timeout=5) as client:
            started = time.monotonic()
            with pytest.raises(ResponseDeadlineError) as caught:
                await client.get(f"http://127.0.0.1:{service.port}/")
            elapsed = time.monotonic() - started
        await asyncio.wait_for(service.client_closed.wait(), timeout=2.5)
    assert str(caught.value) == CUT
    assert 0.3 <= elapsed <= 1


class TimesOut(httpx.AsyncBaseTransport):
    """Внутренний транспорт, у которого истёк свой срок: `TimeoutError` не от предела ответа."""

    def __init__(self) -> None:
        self.error = TimeoutError("свой срок внутреннего транспорта")

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise self.error


async def test_a435_foreign_timeout_passes_as_is(monkeypatch: pytest.MonkeyPatch) -> None:
    """A435: внутренний транспорт бросил свой `TimeoutError` до предела ответа — вызывающий видит
    его же, а не отказ по сроку."""
    install_dns(monkeypatch)
    inner = TimesOut()
    async with httpx.AsyncClient(transport=GuardedTransport(inner, deadline=5)) as client:
        with pytest.raises(TimeoutError) as caught:
            await client.get("https://site.example/")
    assert caught.value is inner.error


class StalledBody(httpx.AsyncByteStream):
    """Тело: первый кусок, затем свой `TimeoutError` источника — не от предела ответа."""

    def __init__(self) -> None:
        self.error = TimeoutError("свой срок тела")

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"x"
        raise self.error


async def test_a435_foreign_timeout_in_the_body_passes_as_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A435: тело бросило свой `TimeoutError` посреди чтения до предела ответа — вызывающий видит
    его же, а не отказ по сроку."""
    install_dns(monkeypatch)
    body = StalledBody()
    inner = httpx.MockTransport(lambda request: httpx.Response(200, stream=body, request=request))
    async with httpx.AsyncClient(transport=GuardedTransport(inner, deadline=5)) as client:
        with pytest.raises(TimeoutError) as caught:
            await client.get("https://site.example/")
    assert caught.value is body.error


class Stalls(httpx.AsyncByteStream):
    """Тело: первый кусок, затем тишина дольше любого предела теста."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"x"
        await asyncio.sleep(5)
        yield b"y"


async def test_a435_deadline_refusal_carries_its_request_without_a_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A435: транспорт без клиента — ответ и отказ по сроку посреди тела и до заголовков
    (распознаватель спит 1 с) несут свой запрос: httpx клиента его бы приписал, транспорт — сам."""
    dns = install_dns(monkeypatch)
    request = httpx.Request("GET", "https://site.example/")
    inner = httpx.MockTransport(lambda sent: httpx.Response(200, stream=Stalls(), request=sent))
    guard = GuardedTransport(inner, deadline=0.3)
    response = await guard.handle_async_request(request)
    assert response.request is request
    with pytest.raises(ResponseDeadlineError) as in_body:
        async for _ in response.stream:  # type: ignore[union-attr]
            pass
    dns.delay = 1
    with pytest.raises(ResponseDeadlineError) as before_headers:
        await guard.handle_async_request(request)
    assert in_body.value.request is request
    assert before_headers.value.request is request
