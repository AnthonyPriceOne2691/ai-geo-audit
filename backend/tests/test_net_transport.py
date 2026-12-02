"""Транспорт защиты (A428–A430): проверка на каждом шаге перенаправления — клиентом фабрики над
Сайтом; адрес открытого соединения до первого байта — настоящий сокет на петле (подмена DNS,
соединение без адреса, адрес, который правило считает публичным); распознавание — в потоке, цикл
событий не стоит. Тексты отказов — строками спеки, целиком."""

from __future__ import annotations

import asyncio
import threading

import httpcore
import httpx
import pytest
from net_fakes import PUBLIC, FakeDns, InnerService, Site, install_dns

from ai_geo_audit.net import addresses, transport
from ai_geo_audit.net.addresses import UnsafeUrlError
from ai_geo_audit.net.transport import GuardedTransport, guarded_client

LOOP = {f"site.example/loop{n}": (302, {"Location": f"/loop{n + 1}"}) for n in range(11)}
ROUTES = {
    "site.example/": (302, {"Location": "http://169.254.169.254/latest/meta-data/"}),
    "site.example/chain": (301, {"Location": "/a"}),
    "site.example/a": (302, {"Location": "https://other.example/b"}),
    "other.example/b": (307, {"Location": "http://db.inner.test/"}),
    "site.example/file": (302, {"Location": "file:///etc/passwd"}),
    "site.example/local": (302, {"Location": "http://localhost./admin"}),
    "site.example/old": (301, {"Location": "/new"}),
    **LOOP,
}


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    """Ложный DNS на время теста."""
    return install_dns(monkeypatch)


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    """Сайт вместо внутреннего транспорта клиента фабрики."""
    fake = Site(ROUTES)
    monkeypatch.setattr(transport, "_public_only_transport", lambda verify: fake)
    return fake


STEPS = {
    "метаданные": ("/", "внутренний адрес 169.254.169.254 запрещён"),
    "цепочка": ("/chain", "имя db.inner.test ведёт на внутренний адрес 10.1.2.3"),
    "file": ("/file", "схема file не годится — только http и https"),
    "localhost": ("/local", "служебное имя localhost запрещено"),
}


@pytest.mark.parametrize(("path", "expected"), list(STEPS.values()), ids=list(STEPS))
async def test_a428_every_redirect_step_is_checked(
    dns: FakeDns, site: Site, path: str, expected: str
) -> None:
    """A428: шаг перенаправления Сайта на адрес метаданных, на имя, ведущее внутрь, после двух
    шагов, на чужую схему и на служебное имя — отказ с причиной своего шага; до внутренних
    адресов — ни одного запроса."""
    async with guarded_client() as client:
        with pytest.raises(UnsafeUrlError) as caught:
            await client.get(f"https://site.example{path}")
    assert str(caught.value) == expected
    assert {request.url.host for request in site.requests} <= {"site.example", "other.example"}


async def test_a428_good_redirect_and_the_redirect_limit(dns: FakeDns, site: Site) -> None:
    """A428: `/old` → 301 `/new` → 200, в истории один шаг; 11 перенаправлений при пределе 10 —
    `httpx.TooManyRedirects`."""
    async with guarded_client() as client:
        response = await client.get("https://site.example/old")
        assert (response.status_code, len(response.history)) == (200, 1)
        with pytest.raises(httpx.TooManyRedirects):
            await client.get("https://site.example/loop0")


async def test_a429_rebound_dns_gives_the_inner_service_zero_bytes(dns: FakeDns) -> None:
    """A429: ложный DNS отвечает `rebound.example` проверке публичным адресом, соединению —
    `127.0.0.1`: «имя rebound.example привело соединение на адрес 127.0.0.1», служба не получила
    ни байта."""
    dns.answers["rebound.example"] = iter([[PUBLIC], ["127.0.0.1"]])
    async with InnerService() as service:
        async with httpx.AsyncClient(transport=GuardedTransport()) as client:
            with pytest.raises(UnsafeUrlError) as caught:
                await client.get(f"http://rebound.example:{service.port}/secret")
    assert str(caught.value) == "имя rebound.example привело соединение на адрес 127.0.0.1"
    assert dns.calls == ["rebound.example", "rebound.example"]
    assert service.received == 0


class _Addressless:
    """Соединение, которое не называет адреса; `closed` — закрыто вызывающим."""

    closed = False

    def get_extra_info(self, info: str) -> None:
        return None

    async def aclose(self) -> None:
        self.closed = True


async def test_a429_connection_without_address_is_closed(
    dns: FakeDns, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A429: соединение без адреса — «соединение с site.example не назвало адреса», закрыто
    нами."""
    stream = _Addressless()

    async def connect(*_: object, **__: object) -> _Addressless:
        return stream

    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", connect)
    async with httpx.AsyncClient(transport=GuardedTransport()) as client:
        with pytest.raises(UnsafeUrlError) as caught:
            await client.get("http://site.example/")
    assert str(caught.value) == "соединение с site.example не назвало адреса"
    assert stream.closed


async def test_a429_peer_the_rule_calls_public_gets_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A429: соединение, чей адрес правило считает публичным (подмена правила), — запрос доходит
    до службы, ответ «ok»."""
    monkeypatch.setattr(addresses, "is_inner", lambda address: False)
    async with InnerService() as service:
        async with httpx.AsyncClient(transport=GuardedTransport()) as client:
            response = await client.get(f"http://127.0.0.1:{service.port}/")
    assert response.text == "ok"
    assert service.connections == 1


async def test_a430_name_is_resolved_off_the_event_loop(dns: FakeDns, site: Site) -> None:
    """A430: распознаватель ждёт событие, которое ставит корутина того же цикла, — запрос 200:
    цикл событий не стоял, пока искалось имя; затем Сайт `/` → 302 `http://db.inner.test/` —
    «имя db.inner.test ведёт на внутренний адрес 10.1.2.3»."""
    gate = threading.Event()
    dns.gate = gate

    async def release() -> None:
        await asyncio.sleep(0.05)
        gate.set()

    site.routes["site.example/"] = (302, {"Location": "http://db.inner.test/"})
    async with guarded_client() as client:
        response, _ = await asyncio.gather(client.get("https://site.example/plain"), release())
        assert response.status_code == 200
        with pytest.raises(UnsafeUrlError) as caught:
            await client.get("https://site.example/")
    assert str(caught.value) == "имя db.inner.test ведёт на внутренний адрес 10.1.2.3"
