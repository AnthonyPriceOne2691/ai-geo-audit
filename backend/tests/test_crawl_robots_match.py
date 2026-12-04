"""Проценты и сравнение образцов robots.txt (A443, A451): знаки вне ASCII процентом, `%xx`
незарезервированного знака раскрыт, `%2F` и `/` разные, `%2A` и `%24` — буквальные `*` и `$` в
образце и в пути, регистр пути важен, путь — как его шлёт httpx; сравнение без перебора с возвратами
в рамке времени.

Сверх примеров — без номера: ветки сравнения кусками (последний кусок не налезает на предыдущие,
средний — самый левый, в том числе с первого октета, пропавший средний), длина образца со знаками
`*` и `$`, вид нормализации."""

from __future__ import annotations

import time

import pytest

from ai_geo_audit.crawl import robots_match
from ai_geo_audit.crawl.robots import parse

OWN = "AIGeoAuditBot"
#: `/café`: «é» — U+00E9, в UTF-8 — `%C3%A9`.
CAFE = "/caf" + chr(0xE9)


def own_allows(lines: tuple[str, ...], path: str) -> bool:
    """«Можно» своей группы из строк правил для пути или адреса."""
    body = "\n".join((f"User-agent: {OWN}", *lines)).encode()
    return parse(body, crawler=OWN, ceiling=10.0).for_crawler().allows(path)


A443 = {
    "pattern-encoded": ("Disallow: /caf%C3%A9", CAFE, False),
    "path-encoded": (f"Disallow: {CAFE}", "/caf%c3%a9", False),
    "unreserved-decoded": ("Disallow: /%7Euser", "/~user", False),
    "encoded-slash-differs": ("Disallow: /a%2Fb", "/a/b", True),
    "star-literal-raw": ("Disallow: /file-%2A.html", "/file-*.html", False),
    "star-literal-encoded": ("Disallow: /file-%2A.html", "/file-%2A.html", False),
    "star-literal-other": ("Disallow: /file-%2A.html", "/file-x.html", True),
    "dollar-literal-raw": ("Disallow: /foo-%24", "/foo-$", False),
    "dollar-literal-encoded": ("Disallow: /foo-%24", "/foo-%24", False),
    "path-case": ("Disallow: /Shop", "/shop", True),
    "path-as-httpx-sends": ("Disallow: /a%20b", "https://site.example/a b", False),
}


@pytest.mark.parametrize(("line", "path", "allowed"), A443.values(), ids=A443.keys())
def test_a443_percent_encoding_of_pattern_and_path(line: str, path: str, allowed: bool) -> None:
    """A443: проценты по RFC 9309 (§2.2.2, §2.2.3): знаки вне ASCII — процентом с обеих сторон;
    `%7E` — `~`; `%2F` и `/` разные; `%2A` и `%24` — буквальные `*` и `$` и в образце, и в пути;
    регистр пути важен; путь сравнивается в том виде, в каком его шлёт httpx, — `/a%20b`."""
    assert own_allows((line,), path) is allowed


def test_a451_matching_is_linear_not_backtracking() -> None:
    """A451: своя группа из 200 правил `Disallow: /*a*a*a*a*a*a*a*a*a*a*a*a*b`, путь — `/` и 2000
    знаков `a`: ответ «можно»; на путь — не дольше 50 мс, тысяча — не дольше 5 с (у регулярного
    выражения соседа путь из 40 знаков — дольше 20 с, проба 2 шага 0)."""
    body = f"User-agent: {OWN}\n" + "Disallow: /*a*a*a*a*a*a*a*a*a*a*a*a*b\n" * 200
    answer = parse(body.encode(), crawler=OWN, ceiling=10.0).for_crawler()
    path = "/" + "a" * 2000
    started = time.perf_counter()
    assert answer.allows(path) is True
    assert time.perf_counter() - started <= 0.05
    started = time.perf_counter()
    assert all(answer.allows(path) for _ in range(1000))
    assert time.perf_counter() - started <= 5


MATCHES = {
    "last-not-over-first": ("/a*a", "/a", False),
    "middle-not-over-first": ("/a*a*b", "/ab", False),
    "last-not-over-middle": ("/*ab*b", "/ab", False),
    "last-after-middle": ("/*ab*b", "/abb", True),
    "end-not-over-middle": ("/*ab*b$", "/ab", False),
    "end-right-after-middle": ("/*ab*b$", "/abb", True),
    "middle-at-first-octet": ("*/x*z", "/xyz", True),
    "middle-leftmost": ("/*a*b", "/aba", True),
    "middle-missing": ("/a*b*c", "/ac", False),
}


@pytest.mark.parametrize(("pattern", "path", "expected"), MATCHES.values(), ids=MATCHES.keys())
def test_chunk_matching_branches(pattern: str, path: str, expected: bool) -> None:
    """Без номера: средний и последний кусок не налезают на предыдущие, последний с `$` — стоит
    сразу за средним; средний кусок — самый левый, в том числе с первого октета при `*` первым;
    пропавший средний кусок — не совпал."""
    rule = robots_match.rule(pattern, allow=False)
    assert rule is not None
    assert robots_match.matches(rule, path) is expected


@pytest.mark.parametrize(
    ("lines", "path", "allowed"),
    [(("Allow: /a$", "Disallow: /a"), "/a", True), (("Disallow: /*x", "Allow: /x"), "/x", False)],
    ids=["end-counts", "star-counts"],
)
def test_length_counts_star_and_end(lines: tuple[str, ...], path: str, allowed: bool) -> None:
    """Без номера: длина образца — со знаками `$` и `*`: `/a$` длиннее `/a`, `/*x` длиннее `/x`."""
    assert own_allows(lines, path) is allowed


@pytest.mark.parametrize(
    ("text", "normal"),
    [
        ("/caf%c3%a9", "/caf%C3%A9"),
        ("/%7e%41", "/~A"),
        ("/%zz%", "/%zz%"),
        (CAFE + " b", "/caf%C3%A9%20b"),
    ],
    ids=["hex-upper", "unreserved", "not-hex", "non-ascii-and-space"],
)
def test_normalized_form(text: str, normal: str) -> None:
    """Без номера: `%XX` — заглавными, незарезервированный знак — раскрыт, `%` без двух
    шестнадцатеричных — как есть, знаки вне ASCII и пробел — процентом UTF-8."""
    assert robots_match.normalize(text) == normal
