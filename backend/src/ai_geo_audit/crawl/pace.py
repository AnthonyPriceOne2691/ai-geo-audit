"""Пауза между страницами одного сайта (Ч4.2) — чистая функция: исполняет её общий ограничитель
Ч3.8 (по вопросу 1), связь — Ч4.5.

Пауза режима: срочный — `CRAWL_URGENT_PAUSE_SECONDS`, экономный — `CRAWL_ECONOMY_PAUSE_SECONDS`
(ТЗ:79). `Crawl-delay` больше паузы режима берётся только в экономном режиме — исход (б) развилки
владельца 2026-12-02; «без robots.txt» его не снимает (по вопросу 2), `Crawl-delay: 0` — пауза
режима. Ступень замедления здоровья (Ч4.5) удваивает действующую паузу ([М]9); всё — не выше
`CRAWL_MAX_DELAY_SECONDS`.
"""

from __future__ import annotations

from typing import Final

from ai_geo_audit import config

#: Экономный режим аудита (Ч3.1, `AuditMode.ECONOMY`): в нём действует `Crawl-delay`.
ECONOMY: Final = "economy"


def pause_for(mode: str, crawl_delay: float | None = None, *, slowdown: int = 0) -> float:
    """Пауза в секундах перед следующей страницей сайта: режим, `Crawl-delay` в экономном режиме,
    ступени замедления; не выше потолка."""
    settings = config.crawl
    pause = settings.economy_pause_seconds if mode == ECONOMY else settings.urgent_pause_seconds
    if mode == ECONOMY and crawl_delay is not None:
        pause = max(pause, crawl_delay)
    return min(pause * 2.0**slowdown, settings.max_delay_seconds)
