"""Транспорт и клиент исходящих запросов (Ч4.1а): каждый запрос, включая шаг перенаправления, —
проверка адреса в потоке, не в цикле событий; соединение отдаётся запросу, только если у открытого
сокета публичный адрес; проверка и ответ внутреннего транспорта — не дольше предела ответа.

Фабрика `guarded_client` — клиент с этим транспортом и пределами из настроек обхода; защиту не
снять аргументом: `transport`, `mounts` и `proxy` подменили бы транспорт защиты (проба 3а шага 0),
поэтому у фабрики белый список.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from typing import Final, override

import httpcore
import httpx

from ai_geo_audit import config
from ai_geo_audit.net import addresses

#: «Не открылась» для обхода: отказ защиты, сбой сети и срок — `httpx.HTTPError`; адрес, который
#: не разбирает сам httpx, падает до транспорта — `httpx.InvalidURL`.
NOT_OPENED: Final = (httpx.HTTPError, httpx.InvalidURL)
#: Аргументы фабрики, которые защиту не трогают.
ALLOWED: Final = "verify, headers, default_encoding, follow_redirects"


class ResponseDeadlineError(httpx.TimeoutException):
    """Ответ дольше предела целиком — оборван, соединение закрыто."""


class _PublicPeerOnly(httpcore.AnyIOBackend):
    """Соединение отдаётся запросу, только если у открытого сокета публичный адрес: подмена DNS
    между проверкой и соединением внутрь не уводит. Выбор адреса и запасной путь между IPv6 и IPv4
    — за библиотекой; проверяется то, с чем она соединилась."""

    @override
    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        stream = await super().connect_tcp(
            host, port, timeout=timeout, local_address=local_address, socket_options=socket_options
        )
        peer = stream.get_extra_info("server_addr")
        if not peer:
            await stream.aclose()
            raise addresses.UnsafeUrlError(f"соединение с {host} не назвало адреса")
        if addresses.is_inner(str(peer[0])):
            await stream.aclose()
            raise addresses.UnsafeUrlError(f"имя {host} привело соединение на адрес {peer[0]}")
        return stream


def _public_only_transport(verify: bool) -> httpx.AsyncBaseTransport:
    """Обычный транспорт httpx, но соединения открывает `_PublicPeerOnly`: своей настройки для этого
    у httpx нет, а пул пришлось бы собирать заново со всеми умолчаниями. Имена внутри библиотек
    сменятся — упадёт тест на настоящем сокете (A429). `trust_env` у транспорта свой: включённый,
    он берёт корни сертификатов из `SSL_CERT_FILE` и `SSL_CERT_DIR`, а не из certifi (проба 12)."""
    transport = httpx.AsyncHTTPTransport(verify=verify, trust_env=False)
    transport._pool._network_backend = _PublicPeerOnly()
    return transport


class GuardedTransport(httpx.AsyncBaseTransport):
    """Транспорт защиты: каждый запрос, включая шаг перенаправления, — проверка адреса в потоке
    (пока система ищет имя одного сайта, остальные запросы процесса не стоят); проверка и ответ
    внутреннего транспорта — не дольше `deadline` секунд."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport | None = None,
        *,
        verify: bool = True,
        deadline: float | None = None,
    ) -> None:
        self._inner = inner or _public_only_transport(verify)
        self.deadline = config.crawl.deadline_seconds if deadline is None else deadline

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            async with asyncio.timeout(self.deadline) as limit:
                await asyncio.to_thread(addresses.check_url, request.url)
                return await self._inner.handle_async_request(request)
        except TimeoutError:
            if not limit.expired():
                raise
            shown = f"{self.deadline:g}".replace(".", ",")
            raise ResponseDeadlineError(
                f"ответ дольше {shown} с — оборван", request=request
            ) from None

    @override
    async def aclose(self) -> None:
        await self._inner.aclose()


def guarded_client(
    *,
    verify: bool = True,
    headers: Mapping[str, str] | None = None,
    default_encoding: str | Callable[[bytes], str] = "utf-8",
    follow_redirects: bool = True,
    **foreign: object,
) -> httpx.AsyncClient:
    """Клиент для походов по чужим адресам: транспорт защиты, переходы по перенаправлениям с их
    пределом, пределы операций и ответа — из настроек обхода; окружение — ни прокси, ни корни
    сертификатов — не читают ни клиент, ни транспорт.
    `verify` идёт в транспорт: у клиента с готовым транспортом свой `verify` не действует (проба
    3б). Аргумент вне белого списка — `TypeError` словами до создания клиента, все имена разом."""
    if foreign:
        raise TypeError(
            f"guarded_client не берёт {', '.join(sorted(foreign))}: можно только {ALLOWED} — "
            "защиту исходящих аргументом не снять"
        )
    settings = config.crawl
    return httpx.AsyncClient(
        transport=GuardedTransport(verify=verify),
        headers=headers,
        default_encoding=default_encoding,
        follow_redirects=follow_redirects,
        max_redirects=settings.max_redirects,
        timeout=settings.timeout_seconds,
        trust_env=False,
    )
