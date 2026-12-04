"""Проверка адреса исходящего запроса (A423–A426; A427 — `check_url`): только `http` и `https`,
внутренний адрес строкой, служебные имена и зоны, каждый адрес ответа DNS, сбой распознавания —
отказ. Ложный DNS пишет вызовы: отказ до распознавания — ни одного; числовые формы раскрывает
настоящий распознаватель с `AI_NUMERICHOST`. Тексты отказов — строками спеки, целиком."""

from __future__ import annotations

import socket
from collections.abc import Callable

import httpx
import pytest
from net_fakes import PUBLIC, Answer, FakeDns

from ai_geo_audit.net.addresses import NameNotResolvedError, UnsafeUrlError, check_url, lookup


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    """Ложный DNS вместо `socket.getaddrinfo` на время теста."""
    fake = FakeDns()
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    return fake


def refusal(url: str) -> str:
    """Текст отказа защиты: `UnsafeUrlError` — это `httpx.RequestError`, его ловит
    `except httpx.HTTPError`."""
    with pytest.raises(httpx.HTTPError) as caught:
        check_url(url)
    assert type(caught.value) is UnsafeUrlError
    assert isinstance(caught.value, httpx.RequestError)
    return str(caught.value)


SCHEMES = {
    name: (url, f"схема {name} не годится — только http и https")
    for name, url in [
        ("file", "file:///etc/passwd"),
        ("ftp", "ftp://site.example/x"),
        ("gopher", "gopher://site.example/"),
        ("ws", "ws://site.example/"),
        ("wss", "wss://site.example/"),
        ("data", "data:text/html,x"),
    ]
}
SCHEMES["без схемы"] = ("//site.example/", "в адресе нет схемы — только http и https")
SCHEMES["без хоста"] = ("http:///127.0.0.1/", "в адресе нет хоста")


@pytest.mark.parametrize(("url", "expected"), list(SCHEMES.values()), ids=list(SCHEMES))
def test_a423_only_web_schemes_with_a_host(dns: FakeDns, url: str, expected: str) -> None:
    """A423: схема не `http` и не `https`, адрес без схемы, адрес без хоста — отказ словами;
    распознаватель не спрошен."""
    assert refusal(url) == expected
    assert dns.calls == []


def test_a423_web_scheme_in_any_case_passes(dns: FakeDns) -> None:
    """A423: `HTTP://Site.Example/` проходит; ложный DNS стоит — спрошен один раз, именем в нижнем
    регистре."""
    check_url("HTTP://Site.Example/")
    assert dns.calls == ["site.example"]


INNER_ADDRESSES = [
    *("127.0.0.1", "127.255.255.254", "0.0.0.0", "10.0.0.5", "172.16.0.1", "192.168.1.1"),
    *("100.64.0.1", "169.254.169.254", "192.0.2.1", "198.18.0.1", "224.0.0.1", "240.0.0.1"),
    *("255.255.255.255", "[::1]", "[::]", "[fe80::1%25eth0]", "[fc00::1]", "[fd00:ec2::254]"),
    *("[ff02::1]", "[::ffff:127.0.0.1]", "[::127.0.0.1]", "[64:ff9b::7f00:1]", "[2002:7f00:1::]"),
    "[2001:0:4136:e378:8000:63bf:80ff:fffe]",
    # Сверх спеки: зону IPv6 httpx в регистре не снимает (приёмка третьей, 2026-12-02).
    "[fe80::1%X]",
]


@pytest.mark.parametrize("address", INNER_ADDRESSES)
def test_a424_inner_address_in_url_is_refused(dns: FakeDns, address: str) -> None:
    """A424: каждый из 24 адресов строкой и `[fe80::1%X]` — «внутренний адрес X запрещён»,
    распознаватель не спрошен; отказ — `httpx.RequestError`, ловится `except httpx.HTTPError`."""
    assert refusal(f"http://{address}/") == f"внутренний адрес {address.strip('[]')} запрещён"
    assert dns.calls == []


@pytest.mark.parametrize("address", ["93.184.216.34", "[2606:4700::1111]"])
def test_a424_public_address_in_url_passes(dns: FakeDns, address: str) -> None:
    """A424: публичный адрес строкой проходит, распознаватель не спрошен."""
    check_url(f"https://{address}/")
    assert dns.calls == []


SERVICE = {
    "localhost": "localhost",
    "LOCALHOST.": "localhost",
    "api.localhost": "api.localhost",
    "metadata": "metadata",
    "metadata.google.internal": "metadata.google.internal",
    "metadata.goog": "metadata.goog",
    "db.internal": "db.internal",
    "printer.local": "printer.local",
    "router.home.arpa": "router.home.arpa",
}


@pytest.mark.parametrize(("name", "shown"), list(SERVICE.items()), ids=list(SERVICE))
def test_a425_service_names_and_zones_are_refused(dns: FakeDns, name: str, shown: str) -> None:
    """A425: служебные имена и имена под зонами — «служебное имя X запрещено», имя — в нижнем
    регистре, без точки в конце; распознаватель не спрошен."""
    assert refusal(f"http://{name}/admin") == f"служебное имя {shown} запрещено"
    assert dns.calls == []


@pytest.mark.parametrize("name", ["internal.example", "notlocal"])
def test_a425_name_outside_service_zones_passes(dns: FakeDns, name: str) -> None:
    """A425: `internal.example` — не зона `internal`, `notlocal` — не зона `local`: слово зоны без
    точки перед ним — не зона; проходит, ложный DNS — публичный."""
    check_url(f"http://{name}/")
    assert dns.calls == [name]


CARRIER = "100.100.100.200"
LEADS_INSIDE = {
    "db.inner.test": "10.1.2.3",
    "mixed.example": "127.0.0.1",
    "carrier.example": CARRIER,
    **dict.fromkeys(("2130706433", "0x7f000001", "127.1", "0x7f.1", "017700000001"), "127.0.0.1"),
    "0": "0.0.0.0",
}


@pytest.mark.parametrize(("name", "inner"), list(LEADS_INSIDE.items()), ids=list(LEADS_INSIDE))
def test_a426_every_address_of_the_answer_is_checked(dns: FakeDns, name: str, inner: str) -> None:
    """A426: ложный DNS — `db.inner.test` → `10.1.2.3`, `mixed.example` → публичный и `127.0.0.1`,
    `carrier.example` → `100.100.100.200`; числовые формы — настоящим распознавателем: «имя X ведёт
    на внутренний адрес Y»."""
    dns.answers.update({"mixed.example": [PUBLIC, "127.0.0.1"], "carrier.example": [CARRIER]})
    assert refusal(f"http://{name}/") == f"имя {name} ведёт на внутренний адрес {inner}"
    assert dns.calls == [name]


def test_a426_public_name_passes(dns: FakeDns) -> None:
    """A426: `site.example` → `93.184.216.34` — проходит."""
    check_url("https://site.example/")
    assert dns.calls == ["site.example"]


FAILURES: dict[str, Callable[[], Answer]] = {
    "gaierror": lambda: socket.gaierror(socket.EAI_NONAME, "nodename nor servname provided"),
    "UnicodeError": lambda: UnicodeError("label too long"),
    "пустой ответ": list,
}


@pytest.mark.parametrize("failure", list(FAILURES.values()), ids=list(FAILURES))
def test_a427_name_not_resolved_is_refused(dns: FakeDns, failure: Callable[[], Answer]) -> None:
    """A427 (`check_url`): ложный DNS для `gone.example` — `socket.gaierror`, `UnicodeError`,
    пустой ответ: «имя gone.example не распознаётся — страница не открыта» —
    `NameNotResolvedError`, это `httpx.ConnectError`."""
    dns.answers["gone.example"] = failure()
    with pytest.raises(httpx.ConnectError) as caught:
        check_url("https://gone.example/")
    assert type(caught.value) is NameNotResolvedError
    assert str(caught.value) == "имя gone.example не распознаётся — страница не открыта"
    assert dns.calls == ["gone.example"]


def test_a427_real_lookup_through_the_test_network_guard() -> None:
    """A427, настоящий распознаватель без подмены (L217): адрес петли и `localhost` проходят запрет
    сети тестов; имя вне петли запрет отказывает `socket.gaierror` — ответ пуст."""
    assert lookup("127.0.0.1") == ["127.0.0.1"]
    assert "127.0.0.1" in lookup("localhost")
    assert lookup("gone.example") == []
