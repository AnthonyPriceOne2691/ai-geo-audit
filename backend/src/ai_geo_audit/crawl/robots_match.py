"""Сравнение пути с образцами robots.txt (RFC 9309, §2.2.2–§2.2.3) без регулярных выражений.

Проценты — одним правилом для образца и пути: знаки вне печатных ASCII — процентом UTF-8, как путь
шлёт httpx (`/a b` — `/a%20b`); `%xx` незарезервированного знака раскрывается — RFC велит это
для URI, в образце — так же (вывод); остальные `%XX` — заглавными: нормализация RFC 3986, §6.2.2.1
(вывод); `%2F` и `/` — разное. `%2A` и `%24` — буквальные `*` и `$`: в пути `*` и `%2A` — один
знак, `$` и `%24` — тоже (§2.2.3; одно правило для обеих сторон — вывод).

Образец режется по `*` на куски: первый — с первого октета пути (§2.2.2), следующие ищутся по
порядку слева; при `$` в конце последний кусок стоит в конце пути и не налезает на предыдущие;
`$` не в конце — буквальный (вывод). Время сравнения линейно по длине пути на правило, перебора с
возвратами нет (A451). Побеждает самое длинное совпадение — длина образца в октетах после
нормализации, со знаками `*` и `$` (вывод: §2.2.2 не уточняет, у чего); при равной — `Allow`.
"""

from __future__ import annotations

import string
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final
from urllib.parse import quote

#: Незарезервированные знаки (RFC 3986, §2.3): их `%xx` раскрывается.
_UNRESERVED: Final = frozenset(string.ascii_letters + string.digits + "-._~")
#: Буквальные `*` и `$` пути — тем же процентом, что в образце (§2.2.3).
_PATH_LITERALS: Final = str.maketrans({"*": "%2A", "$": "%24"})
#: `$` внутри образца — буквальный: концом адреса он служит только последним знаком.
_PATTERN_LITERALS: Final = str.maketrans({"$": "%24"})
#: Конец адреса и «любые знаки» в образце.
_END: Final = "$"
_ANY: Final = "*"


@dataclass(frozen=True, slots=True)
class Rule:
    """Правило группы: `Allow` или `Disallow`, куски образца между `*`, `$` в конце и длина."""

    allow: bool
    chunks: tuple[str, ...]
    anchored: bool
    length: int


def normalize(text: str) -> str:
    """Проценты пути или куска образца: знаки вне печатных ASCII — процентом UTF-8, `%xx`
    незарезервированного знака — сам знак, остальные `%XX` — заглавными."""
    head, *tail = quote(text, safe=string.punctuation).split("%")
    return head + "".join(map(_escape, tail))


def _escape(part: str) -> str:
    """Кусок после `%`: годный `%xx` незарезервированного знака — знак, иной — заглавными; `%` без
    двух шестнадцатеричных знаков — как есть."""
    code = part[:2]
    if len(code) == 2 and all(char in string.hexdigits for char in code):
        char = chr(int(code, 16))
        return (char if char in _UNRESERVED else "%" + code.upper()) + part[2:]
    return "%" + part


def rule(value: str, *, allow: bool) -> Rule | None:
    """Правило из значения строки `Allow` или `Disallow`; пустое — не правило: запретов нет."""
    if not value:
        return None
    anchored = value.endswith(_END)
    pieces = value.removesuffix(_END).split(_ANY)
    chunks = tuple(normalize(piece).translate(_PATTERN_LITERALS) for piece in pieces)
    length = sum(map(len, chunks)) + value.count(_ANY) + anchored
    return Rule(allow, chunks, anchored, length)


def matches(pattern: Rule, path: str) -> bool:
    """Совпал ли образец с нормализованным путём: первый кусок — с начала пути, средние — слева
    по порядку, последний при `$` — в конце пути, не налезая на предыдущие."""
    first, *rest = pattern.chunks
    if not path.startswith(first):
        return False
    if not rest:
        return not pattern.anchored or path == first
    *middle, last = rest
    pos = len(first)
    for chunk in middle:
        found = path.find(chunk, pos)
        if found < 0:
            return False
        pos = found + len(chunk)
    if pattern.anchored:
        return path.endswith(last) and len(path) - len(last) >= pos
    return last in path[pos:]


def allowed(rules: Iterable[Rule], path: str) -> bool:
    """Можно ли путь: самое длинное совпадение, при равной длине — `Allow`; совпадений нет —
    можно."""
    key = normalize(path).translate(_PATH_LITERALS)
    matched = [(item.length, item.allow) for item in rules if matches(item, key)]
    return not matched or max(matched)[1]
