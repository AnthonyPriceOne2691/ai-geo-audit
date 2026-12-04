"""Разбор адреса без исключений (A440): `split_url` и `join_url` — битый адрес `None`, годный — как
у `urllib.parse`; `clean_url` — края, табуляция и переводы строки, управляющие знаки, порт. Сверх
примера — без номера: края из управляющих знаков, которые `str.strip()` не берёт, табуляция и
переводы строки внутри адреса, `request_path` — путь, как его шлёт httpx; DEL — управляющий знак,
как C0 (приёмка третьей 2026-12-04)."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from ai_geo_audit.net.url_parts import clean_url, join_url, request_path, split_url

#: Полноширинная косая черта (U+FF0F): после NFKC — `/`, имя хоста меняется.
FULLWIDTH_SLASH = chr(0xFF0F)
#: Управляющие знаки C0, которых `str.strip()` без аргумента не срезает.
SOH, STX = chr(0x01), chr(0x02)
#: DEL (0x7F) — управляющий знак ASCII вне C0.
DEL = chr(0x7F)
GOOD = "https://site.example/a?b=1"
BROKEN = {
    "unpaired-bracket": "http://[broken",
    "bracket-in-host": "https://exa[mple.com/",
    "fullwidth-slash": f"https://site.example{FULLWIDTH_SLASH}x/",
}
CLEAN = {
    "edges": (" https://site.example/a b\t\n", "https://site.example/a b"),
    "control-in-path": (f"https://site.example/a{STX}b", "https://site.example/a%02b"),
    "control-in-host": (f"https://site{STX}.example/", None),
    "port-not-number": ("https://site.example:abc/", None),
}


@pytest.mark.parametrize("url", BROKEN.values(), ids=BROKEN.keys())
def test_a440_broken_address_is_none_without_exception(url: str) -> None:
    """A440: битый адрес — `None` у `split_url` и у `join_url`, без исключения."""
    assert split_url(url) is None
    assert join_url("https://site.example/", url) is None


def test_a440_good_address_is_as_urlsplit() -> None:
    """A440: годный адрес — как у `urlsplit` и `urljoin`."""
    assert split_url(GOOD) == urlsplit(GOOD)
    assert join_url("https://site.example/x/", "/a?b=1") == GOOD


@pytest.mark.parametrize(("url", "cleaned"), CLEAN.values(), ids=CLEAN.keys())
def test_a440_clean_url_reads_as_a_browser(url: str, cleaned: str | None) -> None:
    """A440: края, табуляция и перевод строки срезаны, пробел внутри остался; управляющий знак в
    пути — процентом, в имени хоста — `None`; порт не числом — `None`."""
    assert clean_url(url) == cleaned


def test_clean_url_cuts_control_edges_and_inner_tabs() -> None:
    """Без номера: с краёв срезаются и управляющие знаки, что `str.strip()` не берёт, и пробел;
    табуляция и переводы строки внутри адреса выбрасываются."""
    assert clean_url(f"{SOH} https://site.example/x {STX}") == "https://site.example/x"
    assert clean_url("https://site.example/a\tb\nc\rd") == "https://site.example/abcd"


def test_clean_url_treats_del_as_a_control_character() -> None:
    """Без номера: DEL — управляющий знак, как C0: в пути — процентом, в имени хоста — `None`."""
    assert clean_url(f"https://site.example/a{DEL}b") == "https://site.example/a%7Fb"
    assert clean_url(f"https://site{DEL}.example/") is None


def test_request_path_is_as_httpx_sends_it() -> None:
    """Без номера: путь с запросом без якоря, как его шлёт httpx; адрес, который httpx не
    разбирает, — `None`."""
    assert request_path("https://site.example/a b?q=1#top") == "/a%20b?q=1"
    assert request_path("http://[::1") is None
