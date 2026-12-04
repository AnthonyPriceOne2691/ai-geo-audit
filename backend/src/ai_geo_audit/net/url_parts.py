"""Разбор адреса без исключений (Ч4.2, по коду соседа): `split_url` и `join_url` — битый адрес
`None`, а не `ValueError`; `clean_url` — адрес так, как его прочтёт браузер (WHATWG URL), или
`None`; `request_path` — путь с запросом в том виде, в каком его шлёт httpx: по нему судит
robots.txt.

`urlsplit` и `urljoin` бросают `ValueError` на адресах из живого HTML и перенаправлений: «[» или
«]» без пары в имени хоста — «Invalid IPv6 URL», полноширинная косая черта в имени после NFKC
меняет хост (L32, L208, L209). Битый адрес — мусор на входе, а не поломка: вызывающий пропускает
его, как ссылку на чужой сайт.
"""

from __future__ import annotations

import re
from typing import Final
from urllib.parse import SplitResult, urljoin, urlsplit

import httpx

#: Управляющие знаки ASCII: адрес хоть с одним из них httpx не открывает.
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")
#: Табуляция и переводы строки: WHATWG выбрасывает их отовсюду (L232).
_TAB_OR_NEWLINE: Final = re.compile(r"[\t\n\r]")
#: С краёв WHATWG срезает управляющие знаки C0 и пробел.
_EDGES: Final = "".join(map(chr, range(0x21)))


def split_url(url: str) -> SplitResult | None:
    """`urlsplit`, но битый адрес — `None`, а не исключение."""
    try:
        return urlsplit(url)
    except ValueError:
        return None


def join_url(base: str, href: str) -> str | None:
    """`urljoin`, но битая ссылка или основа — `None`, а не исключение."""
    try:
        return urljoin(base, href)
    except ValueError:
        return None


def clean_url(url: str) -> str | None:
    """Адрес так, как его прочтёт браузер (WHATWG URL), — или `None`: не открыть и так.

    С краёв срезаются управляющие знаки и пробел, табуляция и переводы строки выбрасываются
    отовсюду, прочие управляющие знаки в пути, запросе и якоре — процентом (`\\x02` — `%02`).
    Пробел внутри остаётся: процентом его кодирует httpx при запросе (проба 2026-12-02: `/a b`
    уходит как `/a%20b`). Управляющий знак в имени хоста и всё, что не разбирает httpx (порт не
    числом, невидимый знак в имени), — `None`.
    """
    cleaned = _TAB_OR_NEWLINE.sub("", url.strip(_EDGES))
    parts = split_url(cleaned)
    if parts is None or _CONTROL.search(parts.netloc):
        return None
    cleaned = _CONTROL.sub(lambda found: f"%{ord(found.group()):02X}", cleaned)
    try:
        httpx.URL(cleaned)
    except httpx.InvalidURL:
        return None
    return cleaned


def request_path(url: str) -> str | None:
    """Путь с запросом, как его шлёт httpx (`raw_path`), — для robots.txt; адрес или путь, который
    httpx не разбирает, — `None`."""
    try:
        return httpx.URL(url).raw_path.decode()
    except httpx.InvalidURL:
        return None
