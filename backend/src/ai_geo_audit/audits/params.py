"""Параметры аудита (Ч3.1а): одна проверка ввода на все пути создания и пара страны и языка.

`check_params(raw)` — всё, кроме пары; `check_locale(params, locales)` — пара против списка пар,
который передаёт вызывающий, тем видом, что отдаёт `current`: `[страна, язык]` списками. Отказ —
одна причина, первая по порядку полей, с номером позиции во вводе, до свёртки повторов.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Final, NamedTuple

from ai_geo_audit.audits.address import PageRefusal, page_path
from ai_geo_audit.audits.domain import AuditRefusedError, normalize_domain

KEYS: Final = (
    "domain",
    "priority_pages",
    "queries",
    "competitors",
    "language",
    "country",
    "mode",
    "page_limit",
)
MODES: Final = ("urgent", "economy")
LIMITS: Final = (500, 2000, 10000)
DEFAULT_LIMIT: Final = 2000
PAGES_LIMIT: Final = 10
#: Управляющие знаки списков: C0, C1, DEL, U+2028, U+2029 и суррогаты — выгрузка XLS и PDF.
LIST_CONTROL: Final = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")
LETTERS: Final = re.compile("[A-Za-z]{2}")
NO_FIELD: Final = "такого поля нет — уберите его"
NO_PAGES: Final = "укажите хотя бы одну приоритетную страницу"
PAGES_NOT_LIST: Final = "страницы — списком строк: введите каждую страницу отдельно"
TOO_MANY_PAGES: Final = "приоритетных страниц — не больше 10 — оставьте десять"
LANGUAGE: Final = "язык — две латинские буквы ISO 639-1 — выберите язык из списка"
COUNTRY: Final = "страна — две латинские буквы ISO 3166-1 — выберите страну из списка"
MODE: Final = "режим — срочный или экономный — выберите режим"
LIMIT: Final = "лимит страниц — 500, 2000 или 10 000 — выберите один из трёх"
NO_LOCALES: Final = "список стран и языков пуст — его задаёт Админ в настройках"
NO_COUNTRY: Final = "страна не из списка настроек — выберите страну из списка"
NO_LANGUAGE: Final = "язык не из списка для этой страны — выберите язык из списка"
STRANGE: Final = "страница {}: знак, который стандарты читают по-разному — "
PAGE_TEXTS: Final = {
    PageRefusal.FOREIGN: "страница {} не на домене аудита — укажите страницу этого сайта",
    PageRefusal.UNPARSED: "страница {} не разобрана — проверьте адрес",
    PageRefusal.CREDENTIALS: "страница {}: адрес с именем и паролем не принимается — уберите их",
    PageRefusal.PORT: "страница {}: порт — только 80 или 443 — уберите порт",
    PageRefusal.SCHEME: "страница {}: только http или https — укажите полный адрес страницы",
    PageRefusal.TOO_LONG: "страница {} длиннее 2048 знаков — сократите адрес",
    PageRefusal.CONTROL: "страница {}: управляющий знак — введите адрес одной строкой",
    PageRefusal.NOT_TEXT: "страница {} — не адрес: введите адрес строкой",
    PageRefusal.DEVIATION: STRANGE + "введите адрес в виде xn--… (punycode)",
    PageRefusal.INVISIBLE: STRANGE + "наберите адрес без него",
}


class Words(NamedTuple):
    """Тексты и пределы одного списка — запросов или конкурентов."""

    not_list: str
    not_text: str
    control: str
    empty: str
    too_long: str
    too_many: str
    longest: int
    most: int


QUERIES: Final = Words(
    "запросы — списком строк: введите каждый запрос отдельно",
    "запрос {} — не текст: введите запрос строкой",
    "запрос {}: управляющий знак — введите запрос одной строкой",
    "запрос {} пустой — уберите его или впишите текст",
    "запрос {} длиннее 500 знаков — сократите запрос",
    "запросов — не больше 100 — уберите лишние",
    500,
    100,
)
COMPETITORS: Final = Words(
    "конкуренты — списком строк: введите каждого конкурента отдельно",
    "конкурент {} — не текст: введите название строкой",
    "конкурент {}: управляющий знак — введите название одной строкой",
    "конкурент {} пустой — уберите его или впишите название",
    "конкурент {} длиннее 200 знаков — сократите название",
    "конкурентов — не больше 5 — уберите лишних",
    200,
    5,
)


class Params(NamedTuple):
    """Проверенные параметры: имена — как ключи ввода и колонки аудита; `notes` — пометки домена."""

    domain: str
    priority_pages: list[str]
    queries: list[str]
    competitors: list[str]
    language: str
    country: str
    mode: str
    page_limit: int
    notes: tuple[str, ...]


def check_params(raw: Mapping[str, object]) -> Params:
    """Все параметры, кроме пары страны и языка: поле вне списка, затем поля по порядку."""
    if any(key not in KEYS for key in raw):
        raise AuditRefusedError(NO_FIELD)
    domain = normalize_domain(raw.get("domain"))
    return Params(
        domain=domain.canon,
        priority_pages=pages(raw.get("priority_pages", []), domain.canon),
        queries=texts(raw.get("queries", []), QUERIES, str),
        competitors=texts(raw.get("competitors", []), COMPETITORS, str.casefold),
        language=code(raw.get("language"), LANGUAGE).lower(),
        country=code(raw.get("country"), COUNTRY).upper(),
        mode=mode(raw.get("mode")),
        page_limit=limit(raw.get("page_limit", DEFAULT_LIMIT)),
        notes=domain.notes,
    )


def check_locale(params: Params, locales: list[list[str]]) -> Params:
    """Пара страны и языка против списка пар вызывающего; пустой список — отказ."""
    if not locales:
        raise AuditRefusedError(NO_LOCALES)
    if [params.country, params.language] in locales:
        return params
    if all(pair[0] != params.country for pair in locales):
        raise AuditRefusedError(NO_COUNTRY)
    raise AuditRefusedError(NO_LANGUAGE)


def pages(value: object, canon: str) -> list[str]:
    """Страницы — путь с запросом по канону домена, повторы свёрнуты по порядку, от 1 до 10."""
    if type(value) is not list:
        raise AuditRefusedError(PAGES_NOT_LIST)
    if not value:
        raise AuditRefusedError(NO_PAGES)
    paths = []
    for number, item in enumerate(value, 1):
        path = page_path(item, canon)
        if isinstance(path, PageRefusal):
            raise AuditRefusedError(PAGE_TEXTS[path].format(number))
        paths.append(path)
    unique = list(dict.fromkeys(paths))
    if len(unique) > PAGES_LIMIT:
        raise AuditRefusedError(TOO_MANY_PAGES)
    return unique


def texts(value: object, words: Words, fold: Callable[[str], str]) -> list[str]:
    """Запросы или конкуренты: управляющие знаки — по элементу как дан, длина — после обрезки и до
    свёртки, повторы — по `fold` после обрезки, остаётся первое написание."""
    if type(value) is not list:
        raise AuditRefusedError(words.not_list)
    kept: dict[str, str] = {}
    for number, item in enumerate(value, 1):
        if type(item) is not str:
            raise AuditRefusedError(words.not_text.format(number))
        if LIST_CONTROL.search(item):
            raise AuditRefusedError(words.control.format(number))
        text = item.strip(" \t")
        if not text:
            raise AuditRefusedError(words.empty.format(number))
        if len(text) > words.longest:
            raise AuditRefusedError(words.too_long.format(number))
        kept.setdefault(fold(text), text)
    if len(kept) > words.most:
        raise AuditRefusedError(words.too_many)
    return list(kept.values())


def code(value: object, refusal: str) -> str:
    """Две латинские буквы ASCII — до смены регистра: `str.upper` и `str.lower` делают латиницу из
    `ß`, `ı` и знака кельвина."""
    if type(value) is not str or not LETTERS.fullmatch(value):
        raise AuditRefusedError(refusal)
    return value


def mode(value: object) -> str:
    if type(value) is not str or value not in MODES:
        raise AuditRefusedError(MODE)
    return value


def limit(value: object) -> int:
    if type(value) is not int or value not in LIMITS:
        raise AuditRefusedError(LIMIT)
    return value
