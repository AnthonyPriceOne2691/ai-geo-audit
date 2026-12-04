"""Мягкая остановка в процессе задачи (A503, A504): SIGTERM — не смерть, а флаг «остановись на
границе шага»; флаг свой у каждого процесса задачи и рождается чистым. Шаг спрашивает
`stop_requested()` на границе и перед каждым внешним запросом (договор шага, В4).
"""

from __future__ import annotations

import signal
import threading
from types import FrameType

_requested = threading.Event()


def stop_requested() -> bool:
    """Просили ли этот процесс задачи остановиться."""
    return _requested.is_set()


def _on_term(signum: int, frame: FrameType | None) -> None:
    """Обработчик SIGTERM процесса задачи — только флаг: без журнала и без исключения."""
    _requested.set()


def arm() -> None:
    """В процессе задачи после форка: флаг чистый, SIGTERM — флаг, SIGINT не действует, как у rq
    (A504)."""
    _requested.clear()
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, _on_term)
