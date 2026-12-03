"""Клиент фабрики (A427 — клиент, A431, A432, A437): сбой распознавания — отказ без соединения,
следующий запрос того же клиента проходит; настройки обхода с границами с обеих сторон и клиент
при умолчаниях; набор ловушек тремя путями — внутрь ни одного соединения; белый список аргументов
фабрики, `verify` доходит до TLS; окружение — ни прокси, ни корни сертификатов — не читают ни
клиент, ни транспорт. Сверх примеров спеки: закрытый клиент закрывает соединения своего пула.
Тексты — строками спеки, целиком."""

from __future__ import annotations

import asyncio
import contextlib
import ssl
from collections.abc import Callable
from pathlib import Path

import certifi
import httpx
import pytest
from net_fakes import Answer, FakeDns, InnerService, Router, Site, install_dns
from pydantic import ValidationError
from test_net_addresses import FAILURES, INNER_ADDRESSES, SERVICE

from ai_geo_audit import config
from ai_geo_audit.net import addresses, transport
from ai_geo_audit.net.addresses import NameNotResolvedError, UnsafeUrlError
from ai_geo_audit.net.transport import NOT_OPENED, GuardedTransport, guarded_client
from ai_geo_audit.refusal import invalid_settings

NUMERIC = ["2130706433", "0x7f000001", "127.1", "0x7f.1", "017700000001", "0"]
ALLOWED = "можно только verify, headers, default_encoding, follow_redirects"
REFUSED = "— защиту исходящих аргументом не снять"


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    """Ложный DNS на время теста."""
    return install_dns(monkeypatch)


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    """Сайт вместо внутреннего транспорта клиента фабрики; `/moved` — 302 на `/`."""
    fake = Site({"site.example/moved": (302, {"Location": "/"})})
    monkeypatch.setattr(transport, "_public_only_transport", lambda verify: fake)
    return fake


@pytest.mark.parametrize("failure", list(FAILURES.values()), ids=list(FAILURES))
async def test_a427_client_refuses_an_unresolved_name_and_goes_on(
    dns: FakeDns, site: Site, failure: Callable[[], Answer]
) -> None:
    """A427 (клиент): ложный DNS для `gone.example` — `socket.gaierror`, `UnicodeError`, пустой
    ответ: «имя gone.example не распознаётся — страница не открыта»; внутренний транспорт для
    `gone.example` не вызван; следующий запрос того же клиента — 200."""
    dns.answers["gone.example"] = failure()
    async with guarded_client() as client:
        with pytest.raises(NameNotResolvedError) as caught:
            await client.get("https://gone.example/")
        assert str(caught.value) == "имя gone.example не распознаётся — страница не открыта"
        assert site.requests == []
        assert (await client.get("https://site.example/")).status_code == 200


async def test_a427_not_opened_catches_each_way_a_page_does_not_open(
    dns: FakeDns, site: Site
) -> None:
    """A427: «не открылась» обход ловит одним `NOT_OPENED` — сбой распознавания, отказ защиты и
    адрес, который не разбирает сам httpx (`httpx.InvalidURL` до транспорта)."""
    dns.answers["gone.example"] = []
    async with guarded_client() as client:
        for url in ("https://gone.example/", "http://169.254.169.254/", "http://[::1"):
            with pytest.raises(NOT_OPENED):
                await client.get(url)
    assert site.requests == []


def test_a431_crawl_settings_defaults_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A431: без переменных — 10485760, 15, 30, 10; переменные читаются по имени."""
    defaults = config.CrawlSettings()
    assert (
        defaults.max_response_bytes,
        defaults.timeout_seconds,
        defaults.deadline_seconds,
        defaults.max_redirects,
    ) == (10_485_760, 15, 30, 10)
    monkeypatch.setenv("CRAWL_MAX_RESPONSE_BYTES", "65536")
    monkeypatch.setenv("CRAWL_TIMEOUT_SECONDS", "2")
    monkeypatch.setenv("CRAWL_DEADLINE_SECONDS", "5")
    monkeypatch.setenv("CRAWL_MAX_REDIRECTS", "3")
    read = config.CrawlSettings()
    assert (read.max_response_bytes, read.timeout_seconds, read.deadline_seconds) == (65536, 2, 5)
    assert read.max_redirects == 3


BAD = {
    "потолок 65535": (
        {"CRAWL_MAX_RESPONSE_BYTES": "65535"},
        "CRAWL_MAX_RESPONSE_BYTES — от 65536 до 104857600 байт, а не 65535",
    ),
    "потолок 104857601": (
        {"CRAWL_MAX_RESPONSE_BYTES": "104857601"},
        "CRAWL_MAX_RESPONSE_BYTES — от 65536 до 104857600 байт, а не 104857601",
    ),
    "операция 0,5": (
        {"CRAWL_TIMEOUT_SECONDS": "0.5"},
        "CRAWL_TIMEOUT_SECONDS — от 1 до 120 с, а не 0,5",
    ),
    "операция 121": (
        {"CRAWL_TIMEOUT_SECONDS": "121"},
        "CRAWL_TIMEOUT_SECONDS — от 1 до 120 с, а не 121",
    ),
    "ответ 601": (
        {"CRAWL_DEADLINE_SECONDS": "601"},
        "CRAWL_DEADLINE_SECONDS — от 1 до 600 с, а не 601",
    ),
    "ответ 2 при операции 3": (
        {"CRAWL_TIMEOUT_SECONDS": "3", "CRAWL_DEADLINE_SECONDS": "2"},
        "CRAWL_DEADLINE_SECONDS — не меньше CRAWL_TIMEOUT_SECONDS (3), а не 2",
    ),
    "перенаправлений 0": ({"CRAWL_MAX_REDIRECTS": "0"}, "CRAWL_MAX_REDIRECTS — от 1 до 20, а не 0"),
    "перенаправлений 21": (
        {"CRAWL_MAX_REDIRECTS": "21"},
        "CRAWL_MAX_REDIRECTS — от 1 до 20, а не 21",
    ),
}
GOOD = {
    "потолок 65536": {"CRAWL_MAX_RESPONSE_BYTES": "65536"},
    "потолок 104857600": {"CRAWL_MAX_RESPONSE_BYTES": "104857600"},
    "операция 1": {"CRAWL_TIMEOUT_SECONDS": "1"},
    "операция 120": {"CRAWL_TIMEOUT_SECONDS": "120", "CRAWL_DEADLINE_SECONDS": "120"},
    "ответ 1 при операции 1": {"CRAWL_TIMEOUT_SECONDS": "1", "CRAWL_DEADLINE_SECONDS": "1"},
    "ответ 3 при операции 3": {"CRAWL_TIMEOUT_SECONDS": "3", "CRAWL_DEADLINE_SECONDS": "3"},
    "ответ 600": {"CRAWL_DEADLINE_SECONDS": "600"},
    "перенаправлений 1": {"CRAWL_MAX_REDIRECTS": "1"},
    "перенаправлений 20": {"CRAWL_MAX_REDIRECTS": "20"},
}


@pytest.mark.parametrize(("env", "expected"), list(BAD.values()), ids=list(BAD))
def test_a431_bad_edge_is_refused_name_and_reason(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: str
) -> None:
    """A431: негодный край — отказ проверки старта строкой «имя — причина»; случай ломает ровно
    одно условие (L225)."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as caught:
        config.CrawlSettings()
    assert invalid_settings("api", caught.value).split("\n")[1:] == [f"  {expected}"]


@pytest.mark.parametrize("env", list(GOOD.values()), ids=list(GOOD))
def test_a431_good_edge_passes(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    """A431: годный край — проходит, значение — из переменной."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    settings = config.CrawlSettings()
    fields = {
        "CRAWL_TIMEOUT_SECONDS": "timeout_seconds",
        "CRAWL_DEADLINE_SECONDS": "deadline_seconds",
    }
    fields["CRAWL_MAX_REDIRECTS"] = "max_redirects"
    fields["CRAWL_MAX_RESPONSE_BYTES"] = "max_response_bytes"
    assert {name: getattr(settings, fields[name]) for name in env} == {
        name: float(value) for name, value in env.items()
    }


async def test_a431_client_takes_its_limits_from_crawl_settings() -> None:
    """A431: клиент при умолчаниях — транспорт `GuardedTransport`, переходы включены, предел 10,
    пределы операций — 15 с, ответа — 30 с, потолок — 10 МБ, проверка сертификата —
    `CERT_REQUIRED` с проверкой имени; у транспорта без аргументов — тоже."""
    async with guarded_client() as client:
        guard = client._transport
        assert isinstance(guard, GuardedTransport)
        assert (client.follow_redirects, client.max_redirects) == (True, 10)
        assert (client.timeout, guard.deadline) == (httpx.Timeout(15), 30)
        assert guard.max_response_bytes == 10_485_760
        context = guard._inner._pool._ssl_context  # type: ignore[attr-defined]
        assert (context.verify_mode, context.check_hostname) == (ssl.CERT_REQUIRED, True)
    bare = GuardedTransport()
    assert bare._inner._pool._ssl_context.verify_mode == ssl.CERT_REQUIRED  # type: ignore[attr-defined]
    await bare.aclose()


async def keep_alive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """«ok» без `Connection: close`: соединение остаётся в пуле, пока клиент его не закроет."""
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
    await writer.drain()
    await reader.read()


async def test_closed_client_closes_the_connection_its_pool_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """После ответа пул транспорта держит свободное соединение со службой; клиент фабрики закрыт —
    служба видит закрытие в пределах 1 с: закрытие клиента доходит через транспорт защиты до пула.
    Адрес службы — публичный подменой правила. Сверх примеров спеки."""
    monkeypatch.setattr(addresses, "is_inner", lambda address: False)
    async with InnerService(answer=keep_alive) as service:
        async with guarded_client() as client:
            assert (await client.get(f"http://127.0.0.1:{service.port}/")).text == "ok"
            kept = client._transport._inner._pool.connections  # type: ignore[attr-defined]
            kept_idle = [connection.is_idle() for connection in kept]
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(service.client_closed.wait(), timeout=1)
        closed_with_the_client = service.client_closed.is_set()
    assert kept_idle == [True]
    assert closed_with_the_client


async def test_a432_trap_set_never_reaches_inside(
    dns: FakeDns, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A432: внутренняя служба на `127.0.0.1:<порт>`; ловушки с её портом — внутренние адреса,
    числовые формы и служебные имена наборов адреса — тремя путями: прямым адресом, шагом
    перенаправления Сайта, для адресов — ещё именем `trap.example`: все отказаны `UnsafeUrlError`
    до соединения; до настоящего транспорта не дошёл ни один запрос; у службы 0 соединений и 0
    байт."""
    async with InnerService() as service:
        traps = [
            (f"http://{address}:{service.port}/", address.strip("[]"))
            for address in INNER_ADDRESSES
        ]
        traps += [(f"http://{name}:{service.port}/", "") for name in NUMERIC + list(SERVICE)]
        site = Site(
            {f"site.example/t{n}": (302, {"Location": url}) for n, (url, _) in enumerate(traps)}
        )
        router = Router(site, transport._public_only_transport(True))
        monkeypatch.setattr(transport, "_public_only_transport", lambda verify: router)
        async with guarded_client() as client:
            for number, (url, address) in enumerate(traps):
                paths = [url, f"https://site.example/t{number}"]
                if address:
                    dns.answers["trap.example"] = [address]
                    paths.append(f"http://trap.example:{service.port}/")
                for path in paths:
                    with pytest.raises(UnsafeUrlError):
                        await client.get(path)
    assert len(traps) == 40
    assert router.passed == []
    assert (service.connections, service.received) == (0, 0)


FOREIGN: dict[str, dict[str, object]] = {
    "transport": {"transport": httpx.MockTransport(lambda request: httpx.Response(200))},
    "mounts": {"mounts": {"all://": httpx.MockTransport(lambda request: httpx.Response(200))}},
    "proxy": {"proxy": "http://proxy.example:3128"},
    "trust_env": {"trust_env": True},
    "timeout": {"timeout": None},
    "max_redirects": {"max_redirects": 100},
}


@pytest.mark.parametrize(("name", "options"), list(FOREIGN.items()), ids=list(FOREIGN))
def test_a437_argument_outside_the_list_is_refused(name: str, options: dict[str, object]) -> None:
    """A437: `transport=`, `mounts=`, `proxy=`, `trust_env=True`, `timeout=None`,
    `max_redirects=100` — `TypeError` словами, клиента нет."""
    with pytest.raises(TypeError) as caught:
        guarded_client(**options)  # type: ignore[arg-type]
    assert str(caught.value) == f"guarded_client не берёт {name}: {ALLOWED} {REFUSED}"


def test_a437_two_foreign_arguments_are_named_at_once() -> None:
    """A437: `proxy` и `mounts` разом — оба имени одной строкой."""
    with pytest.raises(TypeError) as caught:
        guarded_client(proxy="http://proxy.example:3128", mounts={})
    assert str(caught.value) == f"guarded_client не берёт mounts, proxy: {ALLOWED} {REFUSED}"


async def test_a437_proxy_in_the_environment_is_not_taken(
    dns: FakeDns, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A437: `HTTPS_PROXY`, `HTTP_PROXY` и `ALL_PROXY` в окружении — запрос прошёл через защиту к
    Сайту, монтирований у клиента нет, окружение клиент не читает (`trust_env` выключен)."""
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://proxy.example:3128")
    async with guarded_client() as client:
        assert (await client.get("https://site.example/")).status_code == 200
        assert (client._mounts, client.trust_env) == ({}, False)
    assert [str(request.url) for request in site.requests] == ["https://site.example/"]


def tls_context(client: httpx.AsyncClient) -> ssl.SSLContext:
    """SSL-контекст внутреннего транспорта у клиента фабрики."""
    guard = client._transport
    assert isinstance(guard, GuardedTransport)
    return guard._inner._pool._ssl_context  # type: ignore[attr-defined, no-any-return]


def roots(context: ssl.SSLContext) -> frozenset[bytes]:
    """Корни проверки сертификата у контекста — сертификаты байтами DER."""
    return frozenset(context.get_ca_certs(binary_form=True))


@pytest.mark.parametrize("variable", ["SSL_CERT_FILE", "SSL_CERT_DIR"])
async def test_a437_certificate_roots_are_not_taken_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, variable: str
) -> None:
    """A437: в окружении `SSL_CERT_FILE` — файла нет, или `SSL_CERT_DIR` — пустая папка: клиент
    создаётся, корни проверки сертификата — certifi; у транспорта httpx свой `trust_env`, и
    окружение не читает и он (проба 12)."""
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)
    place = tmp_path / "ca.pem" if variable == "SSL_CERT_FILE" else tmp_path
    monkeypatch.setenv(variable, str(place))
    certifi_roots = roots(ssl.create_default_context(cafile=certifi.where()))
    async with guarded_client() as client:
        assert roots(tls_context(client)) == certifi_roots


async def test_a437_verify_reaches_the_tls_context() -> None:
    """A437: `verify=False` — у SSL-контекста транспорта `CERT_NONE` без проверки имени; по
    умолчанию — `CERT_REQUIRED` с проверкой имени."""
    async with guarded_client(verify=False) as loose, guarded_client() as strict:
        unchecked, checked = tls_context(loose), tls_context(strict)
    assert (unchecked.verify_mode, unchecked.check_hostname) == (ssl.CERT_NONE, False)
    assert (checked.verify_mode, checked.check_hostname) == (ssl.CERT_REQUIRED, True)


async def test_a437_allowed_arguments_pass(dns: FakeDns, site: Site) -> None:
    """A437: `headers={"Accept-Language": "en"}`, `default_encoding="cp1251"`,
    `follow_redirects=False` к Сайту с 302 — заголовок дошёл до Сайта, текст — cp1251, ответ —
    сам 302; без аргументов, обратная сторона, — переход по 302 и текст utf-8."""
    site.body = "привет".encode()
    async with guarded_client() as default:
        plain = await default.get("https://site.example/moved")
    assert (plain.status_code, plain.text, len(plain.history)) == (200, "привет", 1)
    site.requests.clear()
    site.body = "привет".encode("cp1251")
    client = guarded_client(
        headers={"Accept-Language": "en"}, default_encoding="cp1251", follow_redirects=False
    )
    async with client:
        response = await client.get("https://site.example/moved")
    assert (response.status_code, response.text) == (302, "привет")
    assert site.requests[0].headers["Accept-Language"] == "en"
