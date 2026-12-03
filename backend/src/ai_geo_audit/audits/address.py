"""Адрес (Ч3.1а): разборщик и нормализатор хоста — общие для домена и страниц — и путь страницы.

Функции чистые: только стандартная библиотека. Отказ — причиной `Reason` (у страницы —
`PageRefusal`), без текста: тексты — у вызывающего. Знаки-отклонения UTS #46 и класс невидимых
знаков — до кодека; пустая метка и длина — своим счётом; кодек — `nameprep` и punycode метки.
"""

from __future__ import annotations

import enum
import re
import stringprep
import unicodedata
from encodings import idna
from typing import Final
from urllib.parse import SplitResult, quote, urlsplit

#: Управляющие знаки адреса: C0 (с TAB, LF, CR и U+0000) и DEL — отказ до обрезки и разбора.
CONTROL: Final = re.compile("[\x00-\x1f\x7f]")
#: Суррогат: UTF-8 его не запишет — у страниц тот же отказ, что управляющий знак.
SURROGATE: Final = re.compile("[\ud800-\udfff]")
#: Четыре точки кодека: U+002E, U+3002, U+FF0E, U+FF61.
DOTS: Final = re.compile("[.\u3002\uff0e\uff61]")
#: Знаки-отклонения UTS #46 и заглавная U+1E9E: отказ с просьбой о виде ACE.
DEVIATIONS: Final = frozenset("\u00df\u03c2\u200c\u200d\u1e9e")
#: Класс невидимых сверх B.1 и категорий: U+0085, U+180F, филлеры хангыля, U+17B4, U+17B5.
EXTRA: Final = frozenset("\u0085\u180f\u115f\u1160\u3164\uffa0\u17b4\u17b5")
CATEGORIES: Final = frozenset({"Cf", "Zl", "Zp", "Cn"})
#: Безопасные знаки процентной формы пути: RFC 3986 и сам `%` — готовые `%xx` не раскрываются.
SAFE: Final = "!$&'()*+,;=:@/?%[]"
PERCENT: Final = re.compile("%[0-9a-fA-F]{2}")
PAGE_LIMIT: Final = 2048
#: Начало сообщения `nameprep` → причина; иное сообщение — «не разобран».
NAMEPREP: Final = (("Invalid character", "FORBIDDEN"), ("Violation of BIDI requirement", "BIDI"))


class Reason(enum.Enum):
    """Причина отказа разбора и хоста — текст у вызывающего."""

    CONTROL = "control"
    SCHEME = "scheme"
    CREDENTIALS = "credentials"
    PORT = "port"
    UNPARSED = "unparsed"
    DEVIATION = "deviation"
    INVISIBLE = "invisible"
    EMPTY_LABEL = "empty_label"
    LONG_LABEL = "long_label"
    FORBIDDEN = "forbidden"
    BIDI = "bidi"


class PageRefusal(enum.Enum):
    """Причина отказа странице — член без текста: текст с номером позиции — у `check_params`."""

    FOREIGN = "foreign"
    UNPARSED = "unparsed"
    CREDENTIALS = "credentials"
    PORT = "port"
    SCHEME = "scheme"
    TOO_LONG = "too_long"
    CONTROL = "control"
    NOT_TEXT = "not_text"
    DEVIATION = "deviation"
    INVISIBLE = "invisible"


class RefusedError(Exception):
    """Отказ разбора или хоста внутри пакета: `args[0]` — `Reason`; наружу не выходит."""


def invisible(char: str) -> bool:
    """Знак класса невидимых: B.1 RFC 3454, категории `Cf`, `Zl`, `Zp`, `Cn`, U+0085, селекторы
    вида (U+180F, U+FE00–U+FE0F, U+E0100–U+E01EF), филлеры хангыля, U+17B4, U+17B5."""
    point = ord(char)
    return (
        stringprep.in_table_b1(char)
        or unicodedata.category(char) in CATEGORIES
        or char in EXTRA
        or 0xFE00 <= point <= 0xFE0F
        or 0xE0100 <= point <= 0xE01EF
    )


def parse(text: str, *, bare: bool) -> tuple[SplitResult, str, bool]:
    """Разбор обрезанного ввода: части, хост из `netloc` (регистр не тронут) и был ли порт.
    `bare` — ввод домена: без `://` он разбирается как `//ввод`, схемы может не быть."""
    source = "//" + text if bare and "://" not in text else text
    try:
        parts = urlsplit(source)
        port = parts.port
    except ValueError:
        raise RefusedError(Reason.UNPARSED) from None
    if parts.scheme not in (("", "http", "https") if bare else ("http", "https")):
        raise RefusedError(Reason.SCHEME)
    if parts.username is not None:
        raise RefusedError(Reason.CREDENTIALS)
    if port not in (None, 80, 443):
        raise RefusedError(Reason.PORT)
    host = parts.netloc.rpartition(":")[0] if port is not None else parts.netloc
    return parts, host, port is not None


def canon_labels(host: str) -> list[str]:
    """Метки канона хоста: отклонения и класс — до кодека, затем каждая метка своим счётом."""
    if any(char in DEVIATIONS for char in host):
        raise RefusedError(Reason.DEVIATION)
    if any(invisible(char) for char in host):
        raise RefusedError(Reason.INVISIBLE)
    return [canon_label(label) for label in DOTS.split(host)]


def canon_label(label: str) -> str:
    """Метка канона: пустая и длиннее 63 — отказ; ASCII — нижний регистр, `xn--` раскрывается и
    судится классом; не-ASCII — `nameprep` и punycode."""
    if not label:
        raise RefusedError(Reason.EMPTY_LABEL)
    ascii_label = label.lower() if label.isascii() else to_ascii(label)
    if len(ascii_label) > 63:
        raise RefusedError(Reason.LONG_LABEL)
    if ascii_label.startswith("xn--"):
        judge_ace(ascii_label)
    return ascii_label


def to_ascii(label: str) -> str:
    """ToASCII метки своими шагами: `nameprep` дал ASCII — он, иначе `xn--` и punycode."""
    try:
        prepared = idna.nameprep(label)
    except UnicodeError as error:
        name = next((n for prefix, n in NAMEPREP if str(error).startswith(prefix)), "UNPARSED")
        raise RefusedError(Reason[name]) from None
    if prepared.isascii():
        return prepared
    return "xn--" + prepared.encode("punycode").decode("ascii")


def unfold(label: str) -> str:
    """Раскрытая метка `xn--`; punycode не разбирается — «не разобран»."""
    try:
        return label[4:].encode("ascii").decode("punycode")
    except UnicodeError:
        raise RefusedError(Reason.UNPARSED) from None


def judge_ace(label: str) -> None:
    """Раскрытая метка — как Unicode-вид: отклонение первым — ACE принят, знак класса — отказ."""
    text = unfold(label)
    if not any(char in DEVIATIONS for char in text) and any(invisible(char) for char in text):
        raise RefusedError(Reason.INVISIBLE)


def label_view(label: str) -> str:
    """Вид метки канона: раскрытая `xn--`, если в ней нет отклонения и класса и `nameprep` с
    punycode дают тот же ACE; иначе — ACE."""
    if not label.startswith("xn--"):
        return label
    text = unfold(label)
    if any(char in DEVIATIONS or invisible(char) for char in text):
        return label
    try:
        same = to_ascii(text) == label
    except RefusedError:
        return label
    return text if same else label


def strip_dot(host: str) -> tuple[str, bool]:
    """Хост без точки кодека в конце и была ли она."""
    if host and DOTS.fullmatch(host[-1]):
        return host[:-1], True
    return host, False


def strip_www(labels: list[str]) -> tuple[list[str], bool]:
    """Ведущие `www` — снимаются, пока остаётся не меньше двух меток; снят ли хоть один."""
    stripped = labels
    while len(stripped) > 2 and stripped[0] == "www":
        stripped = stripped[1:]
    return stripped, stripped is not labels


def page_path(raw: object, canon: str) -> str | PageRefusal:
    """Путь с запросом страницы домена `canon` или причина отказа; хост — тем же нормализатором,
    что домен; процентная форма сведена; длина — на каноне."""
    if type(raw) is not str:
        return PageRefusal.NOT_TEXT
    if CONTROL.search(raw) or SURROGATE.search(raw):
        return PageRefusal.CONTROL
    try:
        parts, host, _port = parse(raw.strip(" \t"), bare=False)
        labels, _www = strip_www(canon_labels(strip_dot(host)[0]))
    except RefusedError as refused:
        return PageRefusal.__members__.get(refused.args[0].name, PageRefusal.UNPARSED)
    if ".".join(labels) != canon:
        return PageRefusal.FOREIGN
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    path = PERCENT.sub(lambda match: match.group(0).upper(), quote(path, safe=SAFE))
    return PageRefusal.TOO_LONG if len(path) > PAGE_LIMIT else path
