"""Пауза между страницами (A450) при исходе (б) развилки `Crawl-delay`: в срочном режиме — пауза
режима и с `Crawl-delay`, и при замедлении. Режимы — значения аудита Ч3.1 (`AuditMode`).

Сверх примеров — без номера: три ступени замедления — 8 с: ступень удваивает паузу, а не умножает
её на номер ступени; в экономном режиме ступень удваивает действующую паузу — и `Crawl-delay`
(порча T3 2026-12-04)."""

from __future__ import annotations

import pytest
from robots_fakes import ROBOTS, START, Reply, crawl_env, install_site

from ai_geo_audit.audits.models import AuditMode
from ai_geo_audit.crawl.pace import pause_for
from ai_geo_audit.crawl.robots import parse
from ai_geo_audit.crawl.robots_read import read_robots

URGENT, ECONOMY = AuditMode.URGENT, AuditMode.ECONOMY
#: Режим, `Crawl-delay`, ступеней замедления, пауза.
A450 = {
    "economy": (ECONOMY, None, 0, 1),
    "urgent": (URGENT, None, 0, 0.25),
    "urgent-delay-2": (URGENT, 2, 0, 0.25),
    "economy-delay-0,5": (ECONOMY, 0.5, 0, 1),
    "economy-delay-0": (ECONOMY, 0, 0, 1),
    "economy-delay-120": (ECONOMY, 120, 0, 10),
    "economy-slow-1": (ECONOMY, None, 1, 2),
    "economy-slow-2": (ECONOMY, None, 2, 4),
    "economy-slow-5": (ECONOMY, None, 5, 10),
    "urgent-delay-2-slow-1": (URGENT, 2, 1, 0.5),
}


@pytest.mark.parametrize(("mode", "delay", "slowdown", "pause"), A450.values(), ids=A450.keys())
def test_a450_pause_by_mode_delay_and_slowdown(
    mode: AuditMode, delay: float | None, slowdown: int, pause: float
) -> None:
    """A450: пауза режима, `Crawl-delay` больше неё — только в экономном режиме (при (б));
    `Crawl-delay: 0` — пауза режима; потолок 10 с; замедление удваивает действующую паузу — в
    срочном при (б) паузу режима."""
    assert pause_for(mode, delay, slowdown=slowdown) == pause


def test_a450_parsed_overflow_delay_is_the_ceiling() -> None:
    """A450: `economy` с `Crawl-delay` 10 из разбора 400 девяток (A444) — 10 с."""
    body = b"User-agent: *\nCrawl-delay: " + b"9" * 400
    delay = parse(body, crawler="AIGeoAuditBot", ceiling=10).for_crawler().crawl_delay
    assert (delay, pause_for(ECONOMY, delay)) == (10, 10)


async def test_a450_without_robots_delay_stays_and_urgent_keeps_its_pause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A450: `urgent` с `Crawl-delay: 2` и без robots.txt — при (б) 0,25 с: `Crawl-delay` без
    robots.txt остаётся (по вопросу 2) и действует в экономном режиме."""
    crawl_env(monkeypatch, ROBOTS_RETRY_SECONDS="0.1")
    install_site(monkeypatch).serve(ROBOTS, Reply(200, b"User-agent: *\nCrawl-delay: 2\n"))
    record = await read_robots(START, ignore_robots=True)
    delay = record.crawl_delay()
    assert (delay, pause_for(URGENT, delay), pause_for(ECONOMY, delay)) == (2, 0.25, 2)


def test_three_slowdown_steps_double_three_times() -> None:
    """Без номера: `economy`, три ступени замедления — 8 с, а не 6."""
    assert pause_for(ECONOMY, slowdown=3) == 8


def test_slowdown_doubles_the_crawl_delay_in_economy() -> None:
    """Без номера: в экономном режиме ступень замедления удваивает действующую паузу — max(режим,
    `Crawl-delay`) ([М]9): `Crawl-delay: 2`, одна ступень — 4 с, а не 2."""
    assert pause_for(ECONOMY, 2, slowdown=1) == 4
