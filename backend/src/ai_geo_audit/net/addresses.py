"""Проверка адреса исходящего запроса (Ч4.1а): только `http` и `https`; служебные имена и зоны —
до распознавания; внутренний адрес строкой; имя распознаётся, и каждый адрес ответа проверяется
тем же правилом; сбой распознавания — отказ, запрос не уходит.

Хост — из `httpx.URL` (`raw_host`): с ним соединяется httpcore, второго разбора строки нет (проба 2
шага 0). Ошибки отказа — наследники ошибок httpx: вызывающий, который ловит `httpx.HTTPError`, не
падает (урок соседа 2026-11-21–22). Распознавание держит поток — транспорт зовёт проверку в потоке.
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Final

import httpx

WEB_SCHEMES = frozenset({"http", "https"})
#: Отказ A423 строкой спеки: части адреса, которую назвать, нет — адрес целиком у вызывающего.
NO_HOST: Final = "в адресе нет хоста"
#: Служебные имена вне зон ниже; `localhost` и `metadata.google.internal` держат зоны.
SERVICE_NAMES = frozenset({"metadata", "metadata.goog"})
#: Служебные зоны: имя зоны и всё под ним.
SERVICE_ZONES = ("localhost", "internal", "local", "home.arpa")


class UnsafeUrlError(httpx.RequestError):
    """Адрес отказан защитой: чужая схема, нет хоста, служебное имя, внутренний адрес."""


class NameNotResolvedError(httpx.ConnectError):
    """Имя не распознано: запрос не уходит; для обхода это обычная «не открылась»."""


def is_inner(address: str) -> bool:
    """Внутренний адрес — признаки `ipaddress` вместе: `224.0.0.1` и `ff02::1` для `is_global`
    глобальные, `::127.0.0.1` и NAT64 — тоже, `100.64.0.1` ловит только «не глобальный»
    (проба 1)."""
    ip = ipaddress.ip_address(address)
    return any(
        (
            not ip.is_global,
            ip.is_private,
            ip.is_loopback,
            ip.is_link_local,
            ip.is_reserved,
            ip.is_multicast,
            ip.is_unspecified,
        )
    )


def lookup(host: str) -> list[str]:
    """Адреса имени распознавателем системы; сбой — пусто. Числовые формы (`2130706433`, `0x7f.1`)
    он раскрывает так же, как при соединении."""
    try:
        answer = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        return []
    return [str(info[4][0]) for info in answer]


def check_url(url: httpx.URL | str) -> None:
    """Годный адрес — без ответа; иначе отказ словами: `UnsafeUrlError` или
    `NameNotResolvedError`."""
    parsed = httpx.URL(url)
    if parsed.scheme not in WEB_SCHEMES:
        reason = f"схема {parsed.scheme} не годится" if parsed.scheme else "в адресе нет схемы"
        raise UnsafeUrlError(f"{reason} — только http и https")
    host = parsed.raw_host.decode().rstrip(".")
    if not host:
        raise UnsafeUrlError(NO_HOST)
    if _is_service(host):
        raise UnsafeUrlError(f"служебное имя {host} запрещено")
    if _is_address(host):
        if is_inner(host):
            raise UnsafeUrlError(f"внутренний адрес {host} запрещён")
        return
    _check_answer(host, lookup(host))


def _is_service(host: str) -> bool:
    """Служебное имя или имя под служебной зоной; регистр и точку в конце снял `check_url`."""
    zones = (host == zone or host.endswith(f".{zone}") for zone in SERVICE_ZONES)
    return host in SERVICE_NAMES or any(zones)


def _is_address(host: str) -> bool:
    """Адрес строкой — то, что `ipaddress` читает строго; числовые формы — имена."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _check_answer(host: str, addresses: list[str]) -> None:
    """Пустой ответ — `NameNotResolvedError`; хоть один внутренний адрес — отказ."""
    if not addresses:
        raise NameNotResolvedError(f"имя {host} не распознаётся — страница не открыта")
    for address in addresses:
        if is_inner(address):
            raise UnsafeUrlError(f"имя {host} ведёт на внутренний адрес {address}")
