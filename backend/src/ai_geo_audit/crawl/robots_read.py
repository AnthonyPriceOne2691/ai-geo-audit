"""Чтение robots.txt (Ч4.2): клиентом защиты Ч4.1а под открытым именем, по адресу `/robots.txt`
начала аудита, без перебора схем (по вопросу 5); запись чтения — значение, хранит её обход (по
вопросу 6). Здесь же предел адреса целиком с перенаправлениями — им читают и страницы (Ч4.4).

Исходы по RFC 9309 (§2.3.1): 2xx — «прочитан»; 4xx, кроме 429, и перенаправлений больше предела —
«недоступен», ограничений нет; 429, 5xx, сбой сети и срок — «не прочитан» после повторов (429 как
5xx — сверх буквы RFC, по вопросу 3). Без повтора «не прочитан»: отказ защиты, негодный `Location`,
конечный 3xx, коды вне 2xx–5xx, плохой сертификат, нераспакованное тело, негодный адрес — на каждой
попытке ответ был бы тот же. «Не прочитан» обход не начинает: правила неизвестны — значит «нельзя»
(§2.3.1.4); при «без robots.txt» не держит — запретов нет, пауза режима ([П]1).
"""

from __future__ import annotations

import asyncio
import ssl
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final

import httpx

from ai_geo_audit import config
from ai_geo_audit.crawl import robots
from ai_geo_audit.crawl.robots import ROBOTS_PATH, Answer, Robots
from ai_geo_audit.net.transport import guarded_client

#: Перенаправлений, которые чтение robots.txt обязано пройти (RFC 9309, §2.3.1.2).
MIN_REDIRECTS: Final = 5
#: Потолок ответа — не меньше предела разбора (RFC 9309, §2.5).
MIN_RESPONSE_BYTES: Final = robots.LIMIT
#: Причина в записи у плохого сертификата: находку по ней делает Ч4.4 или Ч4.5 (v3 [М]8).
CERTIFICATE: Final = "сертификат"
#: Версия робота в `User-Agent`.
_VERSION: Final = "1.0"
#: Коды, по которым httpx идёт при `Location`: такой код последним ответом — значит, без `Location`.
_FOLLOWED: Final = frozenset({301, 302, 303, 307, 308})
#: Начало текста httpx 0.28.1 у негодного `Location` (проба 8 шага 0).
_BAD_LOCATION: Final = "Invalid URL in location header"


class Outcome(StrEnum):
    """Исход чтения robots.txt (RFC 9309, §2.3.1)."""

    READ = "прочитан"
    UNAVAILABLE = "недоступен"
    NOT_READ = "не прочитан"


class ChainDeadlineError(httpx.TimeoutException):
    """Адрес со всеми перенаправлениями дольше предела — оборван."""


@dataclass(frozen=True, slots=True)
class RobotsRecord:
    """Запись чтения: исход и причина словами, отметка «без robots.txt», код ответа, конечный
    адрес, разобранный файл (текст до 512 КиБ, sitemap, отметка «обрезан»), ответ для своего имени
    (`Crawl-delay` с пометкой «больше потолка»), причина «сертификат»."""

    outcome: Outcome
    reason: str
    ignore_robots: bool = False
    status: int | None = None
    final_url: str | None = None
    robots: Robots | None = None
    answer: Answer | None = None
    cause: str | None = None

    def starts_crawl(self) -> bool:
        """Начинается ли обход: «не прочитан» держит его, кроме «без robots.txt» ([П]1)."""
        return self.ignore_robots or self.outcome is not Outcome.NOT_READ

    def allows(self, url: str) -> bool:
        """Можно ли адрес: «без robots.txt» — всё; правил нет — по исходу: «недоступен» —
        ограничений нет, «не прочитан» — нельзя (RFC 9309, §2.3.1.4)."""
        if self.ignore_robots:
            return True
        if self.answer is None:
            return self.outcome is Outcome.UNAVAILABLE
        return self.answer.allows(url)

    def crawl_delay(self) -> float | None:
        """`Crawl-delay` своей группы не выше потолка; «без robots.txt» его не снимает (по вопросу
        2); файла нет — нет и его: пауза режима."""
        return None if self.answer is None else self.answer.crawl_delay


def bot_headers() -> dict[str, str]:
    """`User-Agent` открытого имени (ТЗ:101): им читаются robots.txt здесь, sitemap (Ч4.3) и
    страницы (Ч4.4) ([М]11)."""
    settings = config.crawl
    page = f"; +{settings.bot_info_url}" if settings.bot_info_url else ""
    return {"User-Agent": f"Mozilla/5.0 (compatible; {settings.bot_name}/{_VERSION}{page})"}


def check_robots_settings() -> list[str]:
    """Настройки Ч4.1а, с которыми правила RFC 9309 не выполнить, — тексты «имя — причина»; пусто
    — годно. Это ошибка настроек, а не сайта: чтение зовёт проверку до первого запроса, на старте
    воркера — Ч4.5 (v3 [П]1, v4 [М]2)."""
    settings = config.crawl
    problems = []
    if settings.max_redirects < MIN_REDIRECTS:
        problems.append(
            f"CRAWL_MAX_REDIRECTS — не меньше {MIN_REDIRECTS} для robots.txt (RFC 9309, §2.3.1.2), "
            f"а не {settings.max_redirects}"
        )
    if settings.max_response_bytes < MIN_RESPONSE_BYTES:
        problems.append(
            f"CRAWL_MAX_RESPONSE_BYTES — не меньше {MIN_RESPONSE_BYTES} для robots.txt "
            f"(RFC 9309, §2.5), а не {settings.max_response_bytes}"
        )
    return problems


async def fetch_within(
    client: httpx.AsyncClient, url: httpx.URL | str, *, seconds: float | None = None
) -> httpx.Response:
    """GET адреса со всеми перенаправлениями и телом не дольше `CRAWL_PAGE_SECONDS` или `seconds`
    ([П]3): предел ответа Ч4.1а — на шаг, цепочка без своего предела шла бы до 21 шага по 600 с
    ([М]17). Дольше — `ChainDeadlineError`, запрос отменён."""
    limit = config.crawl.page_seconds if seconds is None else seconds
    try:
        async with asyncio.timeout(limit):
            return await client.get(url)
    except TimeoutError:
        shown = f"{limit:g}".replace(".", ",")
        raise ChainDeadlineError(f"адрес дольше {shown} с с перенаправлениями — оборван") from None


async def read_robots(
    start: str, *, ignore_robots: bool = False, seconds: float | None = None
) -> RobotsRecord:
    """robots.txt начала аудита — запись, без исключения: при настройках, с которыми правила RFC
    не выполнить, — «не прочитан» до первого запроса ([П]2, v3 [П]1, v4 [М]2). `seconds` — предел
    адреса целиком мимо настроек ([П]3); `ignore_robots` — «без robots.txt»: файл читается как
    обычно, запреты сняты (по вопросу 2)."""
    problems = check_robots_settings()
    if problems:
        record = _not_read("; ".join(problems))
    else:
        record = await _with_retries(start, seconds)
    return replace(record, ignore_robots=ignore_robots)


async def _with_retries(start: str, seconds: float | None) -> RobotsRecord:
    """Попытки одним клиентом: следующая — после паузы «шаг × номер попытки», пока попытка просит
    повтора и попыток не больше `CRAWL_ROBOTS_ATTEMPTS`."""
    settings = config.crawl
    async with guarded_client(headers=bot_headers()) as client:
        record, again = await _attempt(client, start, seconds)
        for attempt in range(1, settings.robots_attempts):
            if not again:
                break
            await asyncio.sleep(settings.robots_retry_seconds * attempt)
            record, again = await _attempt(client, start, seconds)
    return record


async def _attempt(
    client: httpx.AsyncClient, start: str, seconds: float | None
) -> tuple[RobotsRecord, bool]:
    """Одна попытка: запись и «повторить ли». Классы ошибок httpx — по пробе 8 шага 0:
    `TooManyRedirects` и `DecodingError` — не `TransportError`, `InvalidURL` — не `HTTPError`."""
    try:
        response = await fetch_within(client, httpx.URL(start).join(ROBOTS_PATH), seconds=seconds)
    except httpx.TooManyRedirects:
        reason = f"недоступен: перенаправлений больше {client.max_redirects} — ограничений нет"
        return RobotsRecord(Outcome.UNAVAILABLE, reason), False
    except httpx.TransportError as error:
        return _transport_failed(error)
    except httpx.RequestError as error:
        return _not_read(str(error)), False
    except httpx.InvalidURL:
        return _not_read("негодный адрес robots.txt"), False
    return _answered(response)


def _transport_failed(error: httpx.TransportError) -> tuple[RobotsRecord, bool]:
    """Сбой сети и срок — с повтором; негодный `Location` и плохой сертификат — без: на каждой
    попытке тот же. Ошибка без текста — именем класса."""
    if str(error).startswith(_BAD_LOCATION):
        return _not_read("негодный адрес перенаправления"), False
    if _bad_certificate(error):
        record = _not_read("сертификат robots.txt не прошёл проверку")
        return replace(record, cause=CERTIFICATE), False
    return _not_read(str(error) or type(error).__name__), True


def _bad_certificate(error: BaseException) -> bool:
    """`ssl.SSLCertVerificationError` в цепочке причин: у httpx 0.28.1 он в `__context__` у
    `httpcore.ConnectError`, а тот — в `__cause__` у `httpx.ConnectError` (проба 9 шага 0)."""
    link: BaseException | None = error
    while link is not None:
        if isinstance(link, ssl.SSLCertVerificationError):
            return True
        link = link.__cause__ or link.__context__
    return False


def _answered(response: httpx.Response) -> tuple[RobotsRecord, bool]:
    """Исход по коду: 2xx — разбор; 4xx, кроме 429, — «недоступен»; 429 и 5xx — «не прочитан» с
    повтором; иное — без повтора: 3xx здесь последний ответ, по нему httpx не пошёл."""
    code, url = response.status_code, str(response.url)
    if 200 <= code < 300:
        return _read(response), False
    if 400 <= code < 500 and code != 429:
        reason = f"недоступен (4xx): robots.txt ответил {code} — ограничений нет"
        return RobotsRecord(Outcome.UNAVAILABLE, reason, status=code, final_url=url), False
    told = f"robots.txt ответил {code}"
    if code in _FOLLOWED:
        told += " без Location"
    return _not_read(told, code, url), code == 429 or 500 <= code < 600


def _read(response: httpx.Response) -> RobotsRecord:
    """«Прочитан»: разбор тела под своим именем и потолком `Crawl-delay`; обрезку потолком ответа
    (`guard_truncated`) разбор тоже считает «обрезан» ([П]2); ответ для своего имени — раз на
    аудит."""
    settings = config.crawl
    parsed = robots.parse(
        response.content,
        crawler=settings.bot_name,
        ceiling=settings.max_delay_seconds,
        cut="guard_truncated" in response.extensions,
    )
    return RobotsRecord(
        Outcome.READ,
        "",
        status=response.status_code,
        final_url=str(response.url),
        robots=parsed,
        answer=parsed.for_crawler(),
    )


def _not_read(cause: str, status: int | None = None, final_url: str | None = None) -> RobotsRecord:
    """«Не прочитан» с причиной словами: обход не начат."""
    reason = f"не прочитан: {cause} — обход не начат"
    return RobotsRecord(Outcome.NOT_READ, reason, status=status, final_url=final_url)
