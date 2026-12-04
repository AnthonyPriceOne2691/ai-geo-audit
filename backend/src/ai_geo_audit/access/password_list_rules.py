"""Правила отбора строки списка частых и утёкших паролей (A142, A143).

Строка источника становится строкой данных так: NFC, нижний регистр, без пробелов по краям. Годна
строка от 15 до 256 знаков — длина по строке данных: у нижнего регистра `İ` (U+0130) — две точки,
и 256 таких знаков дают 512. Не годны адрес — `://`, начало `www.` или кусок `имя@домен.зона` — и
строка с `#` в начале: так начинается шапка файла списка. Повтор — первая встреча; порядок — как
шли строки, без порядка `set`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator

#: Длина строки данных в знаках — от и до (A142, A143).
MIN_CHARS = 15
MAX_CHARS = 256
#: Адрес — `://`, начало `www.` или кусок `имя@домен.зона` (спека, «Обозначения»).
ADDRESS = re.compile(r"://|^www\.|[^\s@]+@[^\s@]+\.[a-z]{2,}")
#: Начало строки шапки файла списка.
HEADER = "#"


def clean(raw: str) -> str:
    """Строка данных из строки источника: NFC, нижний регистр, без пробелов по краям."""
    return unicodedata.normalize("NFC", raw).lower().strip()


def fits(line: str) -> bool:
    """Годна ли строка данных: 15–256 знаков, без `#` в начале, не адрес."""
    return (
        MIN_CHARS <= len(line) <= MAX_CHARS
        and not line.startswith(HEADER)
        and ADDRESS.search(line) is None
    )


def pick(lines: Iterable[str]) -> Iterator[str]:
    """Годные строки данных в порядке источника; из повторов — первая встреча."""
    seen: set[str] = set()
    for raw in lines:
        line = clean(raw)
        if fits(line) and line not in seen:
            seen.add(line)
            yield line
