"""Разбор robots.txt по RFC 9309 (Ч4.2): группы, имена, слияние, `Crawl-delay`, `Sitemap`, предел
512 КиБ; ответ для своего имени и для любого — значением.

Группа — строки `User-agent` подряд с общими правилами; закрывают её для новых имён только `Allow`
и `Disallow`: `Sitemap` (§2.2.4) и `Crawl-delay` её не рвут. Имя — начальная серия знаков `A–Z`,
`a–z`, `_`, `-` (§2.2.1; мягкое чтение строки по §2.3.1.5 — вывод), `*` — «любой»; строка без
годного имени среди строк `User-agent` подряд имени не даёт, а после правил открывает ничью группу.
Знак вне ASCII серию обрывает до смены регистра: знак кельвина в `lower()` — латинская `k` (L132).
Группа для имени — совпадение без учёта регистра целиком, одноимённые группы сливаются (§2.2.1);
нет своей — группа `*`; нет и её — правил нет. Правила до первой строки `User-agent` не действуют
(§2.2.2).

`Crawl-delay` — не из RFC 9309 (PHASES:341): только десятичное число из ASCII — `float()` берёт
`nan`, `inf`, `1e309`, `1_0` и арабские цифры (проба 2026-12-02); у слитых групп — наибольший;
больше потолка, в том числе бесконечность, — потолок и пометка «больше потолка»: JSON бесконечности
не пишет.

Разбирается начало файла до 512 КиБ — по байтам, до раскодирования (§2.5: не меньше 500 КиБ);
строка, которую разрезал предел, не читается: обрезанная `Allow: /private` открыла бы больше, чем
разрешил сайт. Строки режутся только по CR, LF и CRLF (решение 2026-12-04): `str.splitlines()`
режет и по U+2028, U+0085.
"""

from __future__ import annotations

import codecs
import logging
import string
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import takewhile
from typing import Final

from ai_geo_audit.crawl import robots_match
from ai_geo_audit.crawl.robots_match import Rule
from ai_geo_audit.net.url_parts import request_path

_log = logging.getLogger(__name__)

#: Предел разбора: начало файла до 512 КиБ (RFC 9309, §2.5 — не меньше 500 КиБ).
LIMIT: Final = 512 * 1024
#: Путь, который разрешён всегда (§2.2.2).
ROBOTS_PATH: Final = "/robots.txt"
#: Имя «любой» (§2.2, `product-token`).
ANY: Final = "*"
#: Знаки имени (§2.2.1).
_NAME_CHARS: Final = frozenset(string.ascii_letters + "_-")
#: Сколько знаков чужого значения уходит в журнал.
_LOGGED: Final = 100


class Applied(StrEnum):
    """Какая группа применилась к имени."""

    OWN = "своя"
    ANY = "группа *"
    NONE = "правил нет"


@dataclass(frozen=True, slots=True)
class Answer:
    """Ответ для одного имени: группа, правила, `Crawl-delay` не выше потолка и пометка «больше
    потолка»."""

    group: Applied
    rules: tuple[Rule, ...]
    crawl_delay: float | None
    over_ceiling: bool

    def allows(self, url: str) -> bool:
        """Можно ли адрес или путь — путь с запросом, как его шлёт httpx; `/robots.txt` — всегда;
        адрес, который httpx не разбирает, — нельзя: его и не запросить."""
        path = request_path(url)
        if path is None:
            return False
        return path == ROBOTS_PATH or robots_match.allowed(self.rules, path)


@dataclass(slots=True)
class _Group:
    """Группа при разборе: имена, правила, значения `Crawl-delay`; закрыта — новых имён не берёт."""

    names: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    delays: list[float] = field(default_factory=list)
    closed: bool = False


@dataclass(frozen=True, slots=True)
class Robots:
    """Разобранный robots.txt: группы, sitemap всего файла, текст до предела, отметка «обрезан»;
    своё имя и потолок `Crawl-delay` — аргументы разбора."""

    crawler: str
    ceiling: float
    groups: tuple[_Group, ...]
    sitemaps: tuple[str, ...]
    text: str
    truncated: bool

    def for_crawler(self) -> Answer:
        """Ответ для своего имени — раз на аудит, а не на адрес: на 27 593 правилах — 1,2 мс
        (проба 3 шага 0)."""
        return self.for_agent(self.crawler)

    def for_agent(self, agent: str) -> Answer:
        """Ответ для любого имени: своя группа — совпадение без учёта регистра целиком, слитая из
        одноимённых; нет её — группа `*`; нет и её — правил нет."""
        name = agent.lower()
        own = [group for group in self.groups if name in group.names]
        anyone = [group for group in self.groups if ANY in group.names]
        applied = Applied.OWN if own else Applied.ANY if anyone else Applied.NONE
        return self._answer(applied, own or anyone)

    def _answer(self, applied: Applied, groups: list[_Group]) -> Answer:
        """Правила слитых групп и наибольший `Crawl-delay` — не выше потолка, с пометкой."""
        rules = tuple(rule for group in groups for rule in group.rules)
        delay = max((value for group in groups for value in group.delays), default=None)
        if delay is None:
            return Answer(applied, rules, None, False)
        return Answer(applied, rules, min(delay, self.ceiling), delay > self.ceiling)


def _delay(value: str) -> float | None:
    """`Crawl-delay` — только десятичное число из ASCII: цифры и не больше одной точки; иное не
    применяется, строка в журнал."""
    digits = value.replace(".", "", 1)
    if digits.isascii() and digits.isdigit():
        return float(value)
    _log.info(
        "Crawl-delay не применён: не десятичное число", extra={"crawl_delay": value[:_LOGGED]}
    )
    return None


class _Reader:
    """Строки файла по порядку: группы и их правила, `Crawl-delay`, `Sitemap`."""

    def __init__(self) -> None:
        self.groups: list[_Group] = []
        self.sitemaps: list[str] = []

    def feed(self, line: str) -> None:
        """Строка файла: комментарий отрезан; без `:` и с чужим полем — пропущена."""
        key, colon, value = line.partition("#")[0].partition(":")
        if not colon:
            return
        handler = _HANDLERS.get(key.strip().lower())
        if handler is not None:
            handler(self, value.strip())

    def user_agent(self, value: str) -> None:
        """Строка `User-agent`: после правил — новая группа, подряд — та же; годное имя — в неё."""
        if not self.groups or self.groups[-1].closed:
            self.groups.append(_Group())
        name = ANY if value.startswith(ANY) else "".join(takewhile(_NAME_CHARS.__contains__, value))
        if name:
            self.groups[-1].names.append(name.lower())

    def allow(self, value: str) -> None:
        """Строка `Allow`."""
        self._rule(value, allow=True)

    def disallow(self, value: str) -> None:
        """Строка `Disallow`."""
        self._rule(value, allow=False)

    def _rule(self, value: str, *, allow: bool) -> None:
        """Правило — в текущую группу и закрывает её для новых имён; до первой группы — нет."""
        if self.groups:
            self.groups[-1].closed = True
            built = robots_match.rule(value, allow=allow)
            if built is not None:
                self.groups[-1].rules.append(built)

    def crawl_delay(self, value: str) -> None:
        """Строка `Crawl-delay` — в текущую группу, группу не рвёт."""
        if self.groups:
            delay = _delay(value)
            if delay is not None:
                self.groups[-1].delays.append(delay)

    def sitemap(self, value: str) -> None:
        """Строка `Sitemap` — в список всего файла, группу не рвёт (§2.2.4)."""
        if value:
            self.sitemaps.append(value)


#: Поля robots.txt по имени без учёта регистра; чужие поля разбору не мешают (§2.2.4).
_HANDLERS: Final[dict[str, Callable[[_Reader, str], None]]] = {
    "user-agent": _Reader.user_agent,
    "allow": _Reader.allow,
    "disallow": _Reader.disallow,
    "crawl-delay": _Reader.crawl_delay,
    "sitemap": _Reader.sitemap,
}


def parse(body: bytes, *, crawler: str, ceiling: float, cut: bool = False) -> Robots:
    """Разбор тела robots.txt: BOM снят, начало до 512 КиБ по байтам, разрезанная пределом
    строка не читается, битые байты — заменой. `cut` — тело уже обрезал потолок ответа
    (`guard_truncated`, [П]2): последняя строка разрезана и при длине не больше предела."""
    body = body.removeprefix(codecs.BOM_UTF8)
    truncated = cut or len(body) > LIMIT
    text = body[:LIMIT].decode(errors="replace")
    lines = text.replace("\r", "\n").split("\n")
    if truncated:
        lines.pop()
    reader = _Reader()
    for line in lines:
        reader.feed(line)
    return Robots(crawler, ceiling, tuple(reader.groups), tuple(reader.sitemaps), text, truncated)
