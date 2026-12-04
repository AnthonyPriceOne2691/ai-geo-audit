"""Чтение robots.txt (A446, A447, A449, A452): исходы по кодам и классам ошибок, повтор с паузой,
«без robots.txt», предел адреса целиком. Сайт — подмена внутреннего транспорта клиента защиты Ч4.1а;
пауза повтора — 0,1 с, попыток — 3, если тест не сказал иного.

Сверх примеров — без номера: код 400 — «недоступен», как прочие 4xx; ошибка сети без текста —
именем класса; строка, которую разрезал потолок ответа, не читается; без аргумента предел адреса —
из настроек; 301, 303, 307 и 308 без `Location` — как 302 (приёмка третьей 2026-12-04)."""

from __future__ import annotations

import time

import httpx
import pytest
from pydantic import ValidationError
from robots_fakes import (
    ROBOTS,
    START,
    Reply,
    RobotsSite,
    bad_certificate,
    crawl_env,
    install_site,
    moved,
)

from ai_geo_audit import config
from ai_geo_audit.crawl.robots import LIMIT
from ai_geo_audit.crawl.robots_read import (
    ChainDeadlineError,
    Outcome,
    fetch_within,
    read_robots,
)
from ai_geo_audit.net import addresses
from ai_geo_audit.net.transport import guarded_client
from ai_geo_audit.refusal import invalid_settings

FILE = b"User-agent: *\nDisallow: /private\n"
ROBOTS_URL = f"https://{ROBOTS}"


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> RobotsSite:
    """Сайт и пауза повтора 0,1 с."""
    crawl_env(monkeypatch, ROBOTS_RETRY_SECONDS="0.1")
    return install_site(monkeypatch)


def not_read(cause: str) -> str:
    """Причина исхода «не прочитан»."""
    return f"не прочитан: {cause} — обход не начат"


def unavailable(code: int) -> str:
    """Причина исхода «недоступен» у 4xx."""
    return f"недоступен (4xx): robots.txt ответил {code} — ограничений нет"


async def test_a446_200_is_read_with_its_rules(site: RobotsSite) -> None:
    """A446: 200 с файлом — «прочитан», правила действуют; запрос — `/robots.txt` начала аудита."""
    site.serve(ROBOTS, Reply(200, FILE))
    record = await read_robots("https://site.example/shop/?q=1")
    assert (record.outcome, record.reason, record.status) == ("прочитан", "", 200)
    assert (record.final_url, [str(sent.url) for sent in site.requests]) == (
        ROBOTS_URL,
        [ROBOTS_URL],
    )
    assert (record.allows("/"), record.allows("/private"), record.starts_crawl()) == (
        True,
        False,
        True,
    )
    assert record.robots is not None
    assert record.robots.truncated is False


async def test_a446_redirect_to_another_site_is_read_for_the_start(site: RobotsSite) -> None:
    """A446: 301 на `https://other.example/robots.txt`, там 200 с `Disallow: /x` — «прочитан»,
    `/x` у `site.example` — нельзя, конечный адрес — `other.example`."""
    site.serve(ROBOTS, moved("https://other.example/robots.txt"))
    site.serve("other.example/robots.txt", Reply(200, b"User-agent: *\nDisallow: /x\n"))
    record = await read_robots(START)
    assert (record.outcome, record.final_url) == (Outcome.READ, "https://other.example/robots.txt")
    assert record.allows("https://site.example/x") is False


#: Ответы Сайта, причина, число запросов к Сайту, код ответа в записи.
A446 = {
    "redirects-11": (
        [moved("/robots.txt")],
        "недоступен: перенаправлений больше 10 — ограничений нет",
        11,
        None,
    ),
    "404": ([Reply(404)], unavailable(404), 1, 404),
    "410": ([Reply(410)], unavailable(410), 1, 410),
    "401": ([Reply(401)], unavailable(401), 1, 401),
    "403": ([Reply(403)], unavailable(403), 1, 403),
    "429": ([Reply(429)], not_read("robots.txt ответил 429"), 3, 429),
    "500": ([Reply(500)], not_read("robots.txt ответил 500"), 3, 500),
    "503": ([Reply(503)], not_read("robots.txt ответил 503"), 3, 503),
    "connect": (
        [httpx.ConnectError("соединение сброшено")],
        not_read("соединение сброшено"),
        3,
        None,
    ),
    "inner-redirect": (
        [moved("http://169.254.169.254/robots.txt")],
        not_read("внутренний адрес 169.254.169.254 запрещён"),
        1,
        None,
    ),
    "302-no-location": ([Reply(302)], not_read("robots.txt ответил 302 без Location"), 1, 302),
    "bad-location": ([moved("http://[::1")], not_read("негодный адрес перенаправления"), 1, None),
    "300": ([moved("/other", status=300)], not_read("robots.txt ответил 300"), 1, 300),
    "304": ([moved("/other", status=304)], not_read("robots.txt ответил 304"), 1, 304),
    "600": ([Reply(600)], not_read("robots.txt ответил 600"), 1, 600),
    "certificate": (
        [bad_certificate()],
        not_read("сертификат robots.txt не прошёл проверку"),
        1,
        None,
    ),
    "invalid-url": ([httpx.InvalidURL("адрес")], not_read("негодный адрес robots.txt"), 1, None),
}


@pytest.mark.parametrize(
    ("replies", "reason", "requests", "status"), A446.values(), ids=A446.keys()
)
async def test_a446_outcome_by_code_and_error_class(
    site: RobotsSite,
    replies: list[Reply | BaseException],
    reason: str,
    requests: int,
    status: int | None,
) -> None:
    """A446: «недоступен» — ограничений нет, обход идёт; «не прочитан» — нельзя ничего, обход не
    начат; повтор — у 429, 5xx и сбоя, без повтора — перенаправлений больше предела и все случаи от
    отказа защиты до ошибки разбора адреса; у ответа — код и конечный адрес в записи."""
    site.serve(ROBOTS, *replies)
    record = await read_robots(START)
    open_site = reason.startswith("недоступен")
    outcome = "недоступен" if open_site else "не прочитан"
    assert (record.outcome, record.reason, len(site.requests)) == (outcome, reason, requests)
    assert (record.status, record.final_url) == (status, status and ROBOTS_URL)
    assert (record.allows("/"), record.starts_crawl()) == (open_site, open_site)
    assert record.cause == ("сертификат" if "сертификат" in reason else None)


@pytest.mark.parametrize("code", [301, 303, 307, 308])
async def test_followed_code_without_location_is_named(site: RobotsSite, code: int) -> None:
    """Без номера: 301, 303, 307 и 308 без `Location` — как 302 примера: «не прочитан» со словами
    «без Location», одна попытка, код — в записи."""
    site.serve(ROBOTS, Reply(code))
    record = await read_robots(START)
    told = not_read(f"robots.txt ответил {code} без Location")
    assert (record.outcome, record.reason, len(site.requests)) == ("не прочитан", told, 1)
    assert record.status == code


async def test_a446_answer_longer_than_the_response_limit_is_not_read(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A446: ответ дольше предела Ч4.1а (1 с) — «не прочитан» с причиной; одна попытка."""
    crawl_env(monkeypatch, TIMEOUT_SECONDS="1", DEADLINE_SECONDS="1", ROBOTS_ATTEMPTS="1")
    site.serve(ROBOTS, Reply(200, FILE, delay=2))
    record = await read_robots(START)
    assert (record.reason, len(site.requests)) == (not_read("ответ дольше 1 с — оборван"), 1)


async def test_a446_broken_gzip_body_is_not_read_without_retry(site: RobotsSite) -> None:
    """A446: тело `Content-Encoding: gzip` с битыми байтами — «не прочитан: сжатый ответ (gzip) не
    распаковывается: … — обход не начат», одной попыткой."""
    site.serve(ROBOTS, Reply(200, b"not gzip", {"Content-Encoding": "gzip"}))
    record = await read_robots(START)
    head, _, tail = record.reason.partition("сжатый ответ (gzip) не распаковывается: ")
    assert (head, tail.endswith(" — обход не начат"), len(site.requests)) == (
        "не прочитан: ",
        True,
        1,
    )


async def test_a446_file_cut_by_the_response_cap_is_marked(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A446: файл 600 КиБ при `CRAWL_MAX_RESPONSE_BYTES=524288` — «прочитан», отметка «обрезан» по
    `guard_truncated`."""
    crawl_env(monkeypatch, MAX_RESPONSE_BYTES="524288")
    site.serve(ROBOTS, Reply(200, FILE + b"#" * 600 * 1024))
    record = await read_robots(START)
    assert record.outcome is Outcome.READ
    assert record.robots is not None
    assert record.robots.truncated is True


async def test_a447_third_attempt_reads_after_pauses(site: RobotsSite) -> None:
    """A447: 503, 503, 200 — «прочитан» с третьей попытки, паузы 0,1 и 0,2 с."""
    site.serve(ROBOTS, Reply(503), Reply(503), Reply(200, FILE))
    record = await read_robots(START)
    first, second, third = site.times
    assert (record.outcome, second - first >= 0.1, third - second >= 0.2) == (
        Outcome.READ,
        True,
        True,
    )


async def test_a447_three_503_are_not_read_after_three_requests(site: RobotsSite) -> None:
    """A447: 503 трижды — «не прочитан» после трёх запросов, не раньше 0,3 с; 404 — один запрос."""
    site.serve(ROBOTS, Reply(503))
    started = time.monotonic()
    record = await read_robots(START)
    assert time.monotonic() - started >= 0.3
    assert (record.reason, len(site.requests)) == (not_read("robots.txt ответил 503"), 3)
    site.serve(ROBOTS, Reply(404))
    site.requests.clear()
    assert ((await read_robots(START)).outcome, len(site.requests)) == (Outcome.UNAVAILABLE, 1)


async def test_a447_guard_refusal_is_one_check_and_no_request(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A447: отказ защиты — один вызов проверки, ни одного запроса."""
    checked: list[str] = []
    check = addresses.check_url

    def spy(url: httpx.URL | str) -> None:
        checked.append(str(url))
        check(url)

    monkeypatch.setattr(addresses, "check_url", spy)
    record = await read_robots("http://10.0.0.7/")
    assert record.reason == not_read("внутренний адрес 10.0.0.7 запрещён")
    assert (checked, site.requests) == (["http://10.0.0.7/robots.txt"], [])


DELAYED = (
    b"User-agent: AIGeoAuditBot\nDisallow: /\nCrawl-delay: 5\nSitemap: https://site.example/s\n"
)


async def test_a449_without_robots_allows_all_and_keeps_file_and_delay(site: RobotsSite) -> None:
    """A449: без robots.txt `allows("/")` — можно, текст, sitemap и `crawl_delay` 5 — на месте,
    отметка «без robots.txt»; иначе — нельзя."""
    site.serve(ROBOTS, Reply(200, DELAYED))
    record = await read_robots(START, ignore_robots=True)
    assert (record.ignore_robots, record.allows("/"), record.crawl_delay()) == (True, True, 5)
    assert record.robots is not None
    assert (record.robots.text, record.robots.sitemaps) == (
        DELAYED.decode(),
        ("https://site.example/s",),
    )
    held = await read_robots(START)
    assert (held.ignore_robots, held.allows("/"), held.crawl_delay()) == (False, False, 5)


async def test_a449_not_read_does_not_hold_the_crawl_without_robots(site: RobotsSite) -> None:
    """A449: 503 трижды при `ignore_robots=True` — «не прочитан» обход не держит: `allows("/")` —
    можно, `crawl_delay` нет — пауза режима, исход и причина — в записи."""
    site.serve(ROBOTS, Reply(503))
    record = await read_robots(START, ignore_robots=True)
    assert (record.outcome, record.reason) == (Outcome.NOT_READ, not_read("robots.txt ответил 503"))
    assert (record.starts_crawl(), record.allows("/"), record.crawl_delay()) == (True, True, None)


def chain(site: RobotsSite, hops: int, delay: float) -> None:
    """Цепочка: robots.txt и `hops - 1` шагов отвечают перенаправлением через `delay` с, затем
    файл."""
    path = ROBOTS
    for hop in range(hops):
        site.serve(path, moved(f"/hop{hop}", delay=delay))
        path = f"site.example/hop{hop}"
    site.serve(path, Reply(200, FILE))


async def test_a452_chain_longer_than_its_limit_is_cut(site: RobotsSite) -> None:
    """A452: предел адреса 0,5 с аргументом обёртки; три перенаправления по 0,2 с — «адрес дольше
    0,5 с с перенаправлениями — оборван», это `httpx.TimeoutException`, не раньше 0,5 с и не позже
    1,5 с."""
    chain(site, 3, 0.2)
    async with guarded_client() as client:
        started = time.monotonic()
        with pytest.raises(ChainDeadlineError) as caught:
            await fetch_within(client, ROBOTS_URL, seconds=0.5)
        elapsed = time.monotonic() - started
    assert str(caught.value) == "адрес дольше 0,5 с с перенаправлениями — оборван"
    assert isinstance(caught.value, httpx.TimeoutException)
    assert 0.5 <= elapsed <= 1.5


async def test_a452_robots_is_read_under_the_chain_limit(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A452: robots.txt под пределом 0,5 с аргументом чтения — «не прочитан» после попыток; два
    перенаправления по 0,1 с — «прочитан»."""
    crawl_env(monkeypatch, ROBOTS_ATTEMPTS="2")
    chain(site, 3, 0.2)
    record = await read_robots(START, seconds=0.5)
    assert (record.reason, len(site.requests)) == (
        not_read("адрес дольше 0,5 с с перенаправлениями — оборван"),
        6,
    )
    chain(site, 2, 0.1)
    assert (await read_robots(START, seconds=0.5)).outcome is Outcome.READ


def test_a452_page_limit_below_the_response_limit_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A452: `CRAWL_PAGE_SECONDS=20` при `CRAWL_DEADLINE_SECONDS=30` — отказ проверки старта."""
    monkeypatch.setenv("CRAWL_PAGE_SECONDS", "20")
    monkeypatch.setenv("CRAWL_DEADLINE_SECONDS", "30")
    with pytest.raises(ValidationError) as caught:
        config.CrawlSettings()
    assert invalid_settings("api", caught.value).split("\n")[1:] == [
        "  CRAWL_PAGE_SECONDS — не меньше CRAWL_DEADLINE_SECONDS (30), а не 20"
    ]


async def test_chain_limit_comes_from_settings_without_an_argument(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Без номера: без аргумента предел адреса — `CRAWL_PAGE_SECONDS`: 1 с при пределах операции и
    ответа 1 с, три перенаправления по 0,4 с — оборван."""
    crawl_env(monkeypatch, TIMEOUT_SECONDS="1", DEADLINE_SECONDS="1", PAGE_SECONDS="1")
    chain(site, 3, 0.4)
    async with guarded_client() as client:
        with pytest.raises(ChainDeadlineError) as caught:
            await fetch_within(client, ROBOTS_URL)
    assert str(caught.value) == "адрес дольше 1 с с перенаправлениями — оборван"


async def test_code_400_is_unavailable_like_other_4xx(site: RobotsSite) -> None:
    """Без номера: нижний край 4xx — 400 — «недоступен», одним запросом."""
    site.serve(ROBOTS, Reply(400))
    record = await read_robots(START)
    assert (record.reason, len(site.requests)) == (unavailable(400), 1)


async def test_network_error_without_text_is_named_by_its_class(site: RobotsSite) -> None:
    """Без номера: сбой сети без текста — причина именем класса, с повтором."""
    site.serve(ROBOTS, httpx.ReadError(""))
    record = await read_robots(START)
    assert (record.reason, len(site.requests)) == (not_read("ReadError"), 3)


async def test_line_cut_by_the_response_cap_is_not_read(
    site: RobotsSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Без номера: потолок ответа — ровно предел разбора, и он режет `Allow: /private` на
    `Allow: /p`: разрезанная строка не читается — `/pub` нельзя (`Disallow: /`)."""
    crawl_env(monkeypatch, MAX_RESPONSE_BYTES=str(LIMIT))
    head = b"User-agent: *\nDisallow: /\n#"
    pad = b"x" * (LIMIT - len(head) - len(b"\nAllow: /p"))
    site.serve(ROBOTS, Reply(200, head + pad + b"\nAllow: /private\n"))
    record = await read_robots(START)
    assert record.robots is not None
    assert (record.robots.truncated, record.allows("/pub")) == (True, False)
