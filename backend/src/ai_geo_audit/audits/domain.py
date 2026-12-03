"""Домен аудита (Ч3.1а): канон для машины, вид для человека, пометки и отказ словами.

Разбор и хост — через `address.py`; здесь — проверки канона по порядку A342 (адрес IP, внутреннее
имя, одна метка, метка, длина, зона-число), снятие `www.` на каноне и тексты отказов. Введённое
значение в отказ не идёт, тексты `ValueError` и `UnicodeError` — тоже (L57).
"""

from __future__ import annotations

import ipaddress
import re
from typing import Final, NamedTuple

from ai_geo_audit.audits import address
from ai_geo_audit.audits.address import Reason, RefusedError

INPUT_LIMIT: Final = 2048
ASK: Final = "укажите домен"
INPUT_TOO_LONG: Final = "адрес длиннее 2048 знаков — укажите домен"
IP: Final = "аудит — по домену, а не по адресу IP — укажите домен"
INTERNAL: Final = "внутреннее имя не годится для аудита — укажите домен сайта в интернете"
ONE_LABEL: Final = "в домене одна метка — укажите домен с зоной"
BAD_LABEL: Final = "метка домена — латиница, цифры и дефис не по краям — поправьте домен"
TOO_LONG: Final = "домен длиннее 253 байт — поправьте домен"
NUMBER_ZONE: Final = "зона домена — не из одних цифр — укажите домен"
STRANGE: Final = "в домене знак, который стандарты читают по-разному — "
REASONS: Final = {
    Reason.CONTROL: "в адресе управляющий знак — введите адрес одной строкой",
    Reason.SCHEME: "только адрес сайта: http или https — укажите домен",
    Reason.CREDENTIALS: "адрес с именем и паролем не принимается — укажите домен без них",
    Reason.PORT: "порт сайта — только 80 или 443 — укажите домен без порта",
    Reason.UNPARSED: "домен не разобран — проверьте адрес",
    Reason.DEVIATION: STRANGE + "введите домен в виде xn--… (punycode)",
    Reason.INVISIBLE: STRANGE + "наберите домен без него",
    Reason.EMPTY_LABEL: "домен не разобран: пустая метка — проверьте адрес",
    Reason.LONG_LABEL: "метка длиннее 63 знаков — поправьте домен",
    Reason.FORBIDDEN: (
        "домен не разобран: знак, который имена доменов не допускают — наберите домен без него"
    ),
    Reason.BIDI: (
        "домен не разобран: в метке письмо справа налево смешано с другим — проверьте адрес"
    ),
}
#: Пометки о снятом — в этом порядке, каждая один раз.
NOTES: Final = (
    "схема отброшена",
    "порт отброшен",
    "путь, запрос и фрагмент отброшены",
    "www отброшен",
    "точка в конце отброшена",
)
INTERNAL_ZONES: Final = (".localhost", ".local", ".internal", ".arpa")
LABEL: Final = re.compile("[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")
#: Зона-число по WHATWG: `127.1` и `127.0.0.0x1` браузер читает адресом IPv4.
ZONE_NUMBER: Final = re.compile("0x[0-9a-f]*|[0-9]+")


class AuditRefusedError(ValueError):
    """Отказ ввода аудита словами: что не так и что делать."""


class Domain(NamedTuple):
    """Канон для машины, вид для человека и пометки о снятом."""

    canon: str
    view: str
    notes: tuple[str, ...]


def normalize_domain(raw: object) -> Domain:
    """Домен аудита из ввода человека — правила спеки по порядку; отказ — `AuditRefusedError`."""
    if type(raw) is not str:
        raise AuditRefusedError(ASK)
    if len(raw) > INPUT_LIMIT:
        raise AuditRefusedError(INPUT_TOO_LONG)
    try:
        return _normalize(raw)
    except RefusedError as refused:
        raise AuditRefusedError(REASONS[refused.args[0]]) from None


def display(canon: str) -> str:
    """Вид домена для человека: метки `xn--` — раскрытые, где обратный ход сходится."""
    return ".".join(address.label_view(label) for label in canon.split("."))


def _normalize(raw: str) -> Domain:
    if address.CONTROL.search(raw):
        raise RefusedError(Reason.CONTROL)
    text = raw.strip(" \t")
    if not text:
        raise AuditRefusedError(ASK)
    parts, host, port = address.parse(text, bare=True)
    if host.startswith("["):
        raise AuditRefusedError(IP)
    host, dot = address.strip_dot(host)
    labels, www = address.strip_www(address.canon_labels(host))
    canon = ".".join(labels)
    _check_canon(canon, labels)
    rest = parts.path not in ("", "/") or bool(parts.query) or bool(parts.fragment)
    given = ("://" in text, port, rest, www, dot)
    return Domain(canon, display(canon), tuple(n for n, g in zip(NOTES, given, strict=True) if g))


def _check_canon(canon: str, labels: list[str]) -> None:
    """Проверки канона по порядку A342: адрес IP, внутреннее имя, одна метка, метка, длина, зона."""
    try:
        ipaddress.ip_address(canon)
    except ValueError:
        pass
    else:
        raise AuditRefusedError(IP)
    if canon == "localhost" or canon.endswith(INTERNAL_ZONES):
        raise AuditRefusedError(INTERNAL)
    if len(labels) == 1:
        raise AuditRefusedError(ONE_LABEL)
    if not all(LABEL.fullmatch(label) for label in labels):
        raise AuditRefusedError(BAD_LABEL)
    if len(canon) > 253:
        raise AuditRefusedError(TOO_LONG)
    if ZONE_NUMBER.fullmatch(labels[-1]):
        raise AuditRefusedError(NUMBER_ZONE)
