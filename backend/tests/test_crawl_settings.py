"""Настройки обхода Ч4.2 (A448): заголовок `User-Agent` у запроса robots.txt, края восьми настроек с
обеих сторон, проверка настроек у чтения robots.txt; настройки Ч4.1а загружаются при любом значении
своих диапазонов. Тексты — строками спеки, целиком.

Сверх примеров — без номера: адрес страницы о роботе, который не разбирает httpx, — отказ; обе
настройки ниже требований RFC разом — обе причины; предел адреса по умолчанию — 60 с, но не меньше
предела ответа, а заданный ниже умолчания предела ответа — отказ; имя из настроек — в `User-Agent`
запроса и в выборе своей группы."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from robots_fakes import ROBOTS, START, Reply, RobotsSite, crawl_env, install_site

from ai_geo_audit import config
from ai_geo_audit.crawl.robots_read import Outcome, bot_headers, check_robots_settings, read_robots
from ai_geo_audit.refusal import invalid_settings

AGENT = "Mozilla/5.0 (compatible; AIGeoAuditBot/1.0)"
NAME = "CRAWL_BOT_NAME — 1–64 знака A–Z, a–z, _, -, а не "
PAGE = "CRAWL_BOT_INFO_URL — пусто или https:// с хостом, а не "
REDIRECTS = "CRAWL_MAX_REDIRECTS — не меньше 5 для robots.txt (RFC 9309, §2.3.1.2), а не 4"
CAP = "CRAWL_MAX_RESPONSE_BYTES — не меньше 524288 для robots.txt (RFC 9309, §2.5), а не 524287"


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> RobotsSite:
    """Сайт с пустым robots.txt и пауза повтора 0,1 с."""
    crawl_env(monkeypatch, ROBOTS_RETRY_SECONDS="0.1")
    fake = install_site(monkeypatch)
    fake.serve(ROBOTS, Reply(200))
    return fake


async def test_a448_robots_request_carries_the_open_name(site: RobotsSite) -> None:
    """A448: запрос robots.txt без настроек — `User-Agent: Mozilla/5.0 (compatible;
    AIGeoAuditBot/1.0)`."""
    await read_robots(START)
    assert site.requests[0].headers["User-Agent"] == AGENT
    assert bot_headers() == {"User-Agent": AGENT}


async def test_a448_info_page_follows_the_name(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A448: с `CRAWL_BOT_INFO_URL=https://agency.example/bot` — `…; +https://agency.example/bot)`."""
    crawl_env(monkeypatch, BOT_INFO_URL="https://agency.example/bot")
    await read_robots(START)
    agent = "Mozilla/5.0 (compatible; AIGeoAuditBot/1.0; +https://agency.example/bot)"
    assert (site.requests[0].headers["User-Agent"], bot_headers()) == (agent, {"User-Agent": agent})


#: Переменные окружения и строка отказа: случай ломает ровно одно условие (L225).
BAD = {
    "имя с пробелом": ({"CRAWL_BOT_NAME": "AI Geo"}, NAME + "«AI Geo»"),
    "имя с косой чертой": ({"CRAWL_BOT_NAME": "Bot/1"}, NAME + "«Bot/1»"),
    "имя пустое": ({"CRAWL_BOT_NAME": ""}, NAME + "«»"),
    "имя 65": ({"CRAWL_BOT_NAME": "a" * 65}, NAME + f"«{'a' * 65}»"),
    "страница http": (
        {"CRAWL_BOT_INFO_URL": "http://agency.example/bot"},
        PAGE + "«http://agency.example/bot»",
    ),
    "страница без хоста": ({"CRAWL_BOT_INFO_URL": "https://"}, PAGE + "«https://»"),
    "попыток 0": ({"CRAWL_ROBOTS_ATTEMPTS": "0"}, "CRAWL_ROBOTS_ATTEMPTS — от 1 до 5, а не 0"),
    "попыток 6": ({"CRAWL_ROBOTS_ATTEMPTS": "6"}, "CRAWL_ROBOTS_ATTEMPTS — от 1 до 5, а не 6"),
    "шаг 0,09": (
        {"CRAWL_ROBOTS_RETRY_SECONDS": "0.09"},
        "CRAWL_ROBOTS_RETRY_SECONDS — от 0,1 до 30 с, а не 0,09",
    ),
    "шаг 31": (
        {"CRAWL_ROBOTS_RETRY_SECONDS": "31"},
        "CRAWL_ROBOTS_RETRY_SECONDS — от 0,1 до 30 с, а не 31",
    ),
    "шаг nan": (
        {"CRAWL_ROBOTS_RETRY_SECONDS": "nan"},
        "CRAWL_ROBOTS_RETRY_SECONDS — от 0,1 до 30 с, а не nan",
    ),
    "срочная 0,04": (
        {"CRAWL_URGENT_PAUSE_SECONDS": "0.04"},
        "CRAWL_URGENT_PAUSE_SECONDS — от 0,05 до 5 с, а не 0,04",
    ),
    "срочная 6": (
        {"CRAWL_URGENT_PAUSE_SECONDS": "6", "CRAWL_ECONOMY_PAUSE_SECONDS": "6"},
        "CRAWL_URGENT_PAUSE_SECONDS — от 0,05 до 5 с, а не 6",
    ),
    "экономная 31": (
        {"CRAWL_ECONOMY_PAUSE_SECONDS": "31", "CRAWL_MAX_DELAY_SECONDS": "31"},
        "CRAWL_ECONOMY_PAUSE_SECONDS — до 30 с, а не 31",
    ),
    "экономная меньше срочной": (
        {"CRAWL_URGENT_PAUSE_SECONDS": "0.5", "CRAWL_ECONOMY_PAUSE_SECONDS": "0.4"},
        "CRAWL_ECONOMY_PAUSE_SECONDS — не меньше CRAWL_URGENT_PAUSE_SECONDS (0,5), а не 0,4",
    ),
    "потолок 0,9": (
        {"CRAWL_MAX_DELAY_SECONDS": "0.9", "CRAWL_ECONOMY_PAUSE_SECONDS": "0.5"},
        "CRAWL_MAX_DELAY_SECONDS — от 1 до 60 с, а не 0,9",
    ),
    "потолок 61": (
        {"CRAWL_MAX_DELAY_SECONDS": "61"},
        "CRAWL_MAX_DELAY_SECONDS — от 1 до 60 с, а не 61",
    ),
    "потолок меньше экономной": (
        {"CRAWL_ECONOMY_PAUSE_SECONDS": "20", "CRAWL_MAX_DELAY_SECONDS": "10"},
        "CRAWL_MAX_DELAY_SECONDS — не меньше CRAWL_ECONOMY_PAUSE_SECONDS (20), а не 10",
    ),
    "адрес 601": ({"CRAWL_PAGE_SECONDS": "601"}, "CRAWL_PAGE_SECONDS — до 600 с, а не 601"),
}
GOOD = {
    "имя 1": {"CRAWL_BOT_NAME": "a"},
    "имя 64": {"CRAWL_BOT_NAME": "a" * 64},
    "попыток 1": {"CRAWL_ROBOTS_ATTEMPTS": "1"},
    "попыток 5": {"CRAWL_ROBOTS_ATTEMPTS": "5"},
    "шаг 0,1": {"CRAWL_ROBOTS_RETRY_SECONDS": "0.1"},
    "шаг 30": {"CRAWL_ROBOTS_RETRY_SECONDS": "30"},
    "срочная 0,05": {"CRAWL_URGENT_PAUSE_SECONDS": "0.05"},
    "срочная 5": {"CRAWL_URGENT_PAUSE_SECONDS": "5", "CRAWL_ECONOMY_PAUSE_SECONDS": "5"},
    "экономная 30": {"CRAWL_ECONOMY_PAUSE_SECONDS": "30", "CRAWL_MAX_DELAY_SECONDS": "30"},
    "потолок 1": {"CRAWL_MAX_DELAY_SECONDS": "1"},
    "потолок 60": {"CRAWL_MAX_DELAY_SECONDS": "60"},
    "адрес 1": {
        "CRAWL_PAGE_SECONDS": "1",
        "CRAWL_TIMEOUT_SECONDS": "1",
        "CRAWL_DEADLINE_SECONDS": "1",
    },
    "адрес 600": {"CRAWL_PAGE_SECONDS": "600"},
}
#: Поле настроек по имени переменной.
FIELDS = {
    str(info.validation_alias): name for name, info in config.CrawlSettings.model_fields.items()
}


@pytest.mark.parametrize(("env", "expected"), BAD.values(), ids=BAD.keys())
def test_a448_bad_edge_is_refused_name_and_reason(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: str
) -> None:
    """A448: негодный край — отказ проверки старта «имя — причина», у `nan` — «…, а не nan»."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as caught:
        config.CrawlSettings()
    assert invalid_settings("api", caught.value).split("\n")[1:] == [f"  {expected}"]


@pytest.mark.parametrize("env", GOOD.values(), ids=GOOD.keys())
def test_a448_good_edge_passes(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    """A448: годный край — проходит, значение — из переменной."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    settings = config.CrawlSettings()
    read = {name: getattr(settings, FIELDS[name]) for name in env}
    assert read == {name: type(read[name])(value) for name, value in env.items()}


@pytest.mark.parametrize(
    ("env", "problem"),
    [({"MAX_REDIRECTS": "4"}, REDIRECTS), ({"MAX_RESPONSE_BYTES": "524287"}, CAP)],
    ids=["перенаправлений 4", "потолок 524287"],
)
async def test_a448_settings_below_rfc_stop_reading_before_a_request(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], problem: str
) -> None:
    """A448: `check_robots_settings()` — текст «имя — причина»; чтение — «не прочитан» с тем же
    текстом, без исключения, у Сайта ни одного запроса."""
    crawl_env(monkeypatch, **env)
    assert check_robots_settings() == [problem]
    record = await read_robots(START)
    assert (record.outcome, record.reason) == (
        Outcome.NOT_READ,
        f"не прочитан: {problem} — обход не начат",
    )
    assert site.requests == []


async def test_a448_settings_at_rfc_edges_read(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A448: при 5 и 524 288 — пусто, чтение идёт."""
    crawl_env(monkeypatch, MAX_REDIRECTS="5", MAX_RESPONSE_BYTES="524288")
    assert check_robots_settings() == []
    assert ((await read_robots(START)).outcome, len(site.requests)) == (Outcome.READ, 1)


def test_a448_ch401a_settings_load_below_robots_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A448: настройки Ч4.1а загружаются при любом значении своих диапазонов — и ниже требований
    чтения robots.txt."""
    monkeypatch.setenv("CRAWL_MAX_REDIRECTS", "1")
    monkeypatch.setenv("CRAWL_MAX_RESPONSE_BYTES", "65536")
    settings = config.CrawlSettings()
    assert (settings.max_redirects, settings.max_response_bytes) == (1, 65536)


def test_info_page_httpx_cannot_parse_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Без номера: адрес страницы о роботе, который не разбирает httpx (порт не числом), —
    отказ."""
    monkeypatch.setenv("CRAWL_BOT_INFO_URL", "https://agency.example:bot/")
    with pytest.raises(ValidationError) as caught:
        config.CrawlSettings()
    assert invalid_settings("api", caught.value).split("\n")[1:] == [
        f"  {PAGE}«https://agency.example:bot/»"
    ]


async def test_both_settings_below_rfc_give_both_reasons(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Без номера: обе настройки ниже требований RFC разом — обе причины через «; »."""
    crawl_env(monkeypatch, MAX_REDIRECTS="4", MAX_RESPONSE_BYTES="524287")
    record = await read_robots(START)
    assert record.reason == f"не прочитан: {REDIRECTS}; {CAP} — обход не начат"


def test_page_limit_default_is_not_below_the_response_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Без номера: без `CRAWL_PAGE_SECONDS` предел адреса — 60 с, при пределе ответа 120 с —
    120 с."""
    assert config.CrawlSettings().page_seconds == 60
    monkeypatch.setenv("CRAWL_DEADLINE_SECONDS", "120")
    assert config.CrawlSettings().page_seconds == 120


def test_page_limit_below_the_default_response_limit_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Без номера: `CRAWL_PAGE_SECONDS=20` без `CRAWL_DEADLINE_SECONDS` — отказ по умолчанию предела
    ответа, 30 с: умолчание приходит в перекрёстный край числом с точкой — его проверяет
    `BaseSettings` (заметка третьей 2026-12-04)."""
    monkeypatch.delenv("CRAWL_DEADLINE_SECONDS", raising=False)
    monkeypatch.setenv("CRAWL_PAGE_SECONDS", "20")
    with pytest.raises(ValidationError) as caught:
        config.CrawlSettings()
    assert invalid_settings("api", caught.value).split("\n")[1:] == [
        "  CRAWL_PAGE_SECONDS — не меньше CRAWL_DEADLINE_SECONDS (30), а не 20"
    ]


async def test_name_from_settings_is_sent_and_picks_its_group(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Без номера: имя из `CRAWL_BOT_NAME` — в `User-Agent` запроса и в выборе своей группы: при
    `Other_Bot` действует запрет группы `other_bot`, а запрет группы `*` — нет."""
    crawl_env(monkeypatch, BOT_NAME="Other_Bot")
    rules = b"User-agent: other_bot\nDisallow: /own\n\nUser-agent: *\nDisallow: /any\n"
    site.serve(ROBOTS, Reply(200, rules))
    record = await read_robots(START)
    assert site.requests[0].headers["User-Agent"] == "Mozilla/5.0 (compatible; Other_Bot/1.0)"
    assert (record.allows("/own"), record.allows("/any")) == (False, True)
