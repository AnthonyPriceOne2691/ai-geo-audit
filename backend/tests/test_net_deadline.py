"""Предел ответа целиком (A435; срез 2 — проверка, соединение и заголовки, тело — срезом 3):
служба принимает и молчит, распознаватель спит — `ResponseDeadlineError` в рамке времени (L226),
соединение закрыто; быстрый ответ — 200; чужой `TimeoutError` до предела — как есть. Предел ответа
0,3 с, пределы операций 5 с; адрес службы — публичный подменой правила."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from net_fakes import FakeDns, InnerService, Site, install_dns

from ai_geo_audit.net import addresses
from ai_geo_audit.net.transport import GuardedTransport, ResponseDeadlineError

CUT = "ответ дольше 0,3 с — оборван"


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
    """A435: служба отвечает сразу — 200."""
    async with InnerService() as service:
        guard = GuardedTransport(deadline=0.3)
        async with httpx.AsyncClient(transport=guard, timeout=5) as client:
            response = await client.get(f"http://127.0.0.1:{service.port}/")
    assert (response.status_code, response.text) == (200, "ok")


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
