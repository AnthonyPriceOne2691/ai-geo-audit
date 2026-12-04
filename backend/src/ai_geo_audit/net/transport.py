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
from typing import Final, cast, override

import httpcore
import httpx

from ai_geo_audit import config
from ai_geo_audit.net import addresses
from ai_geo_audit.net.body import (
    INFLATE_STEP,
    CappedStream,
    answer_headers,
    bounded_accept,
    deadline_error,
    decoder_for,
)

#: «Не открылась» для обхода: отказ защиты, сбой сети и срок — `httpx.HTTPError`; адрес, который
#: не разбирает сам httpx, падает до транспорта — `httpx.InvalidURL`.
NOT_OPENED: Final = (httpx.HTTPError, httpx.InvalidURL)
#: Аргументы фабрики, которые защиту не трогают.
ALLOWED: Final = "verify, headers, default_encoding, follow_redirects"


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
        return await _connect_public(self, host, port, timeout, local_address, socket_options)


async def _connect_public(
    backend: _PublicPeerOnly,
    host: str,
    port: int,
    seconds: float | None,
    local_address: str | None,
    socket_options: Iterable[httpcore.SOCKET_OPTION] | None,
) -> httpcore.AsyncNetworkStream:
    """Тело `_PublicPeerOnly.connect_tcp`: соединение библиотекой, затем адрес открытого сокета.
    Вне метода с `@override`: функцию с декоратором mutmut 3.8.1 не портит (проба 14). `seconds` —
    предел соединения httpcore (`timeout` метода)."""
    stream = await super(_PublicPeerOnly, backend).connect_tcp(
        host,
        port,
        timeout=seconds,
        local_address=local_address,
        socket_options=socket_options,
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
    (пока система ищет имя одного сайта, остальные запросы процесса не стоят); один срок по часам
    цикла — `deadline` секунд — на проверку, соединение, заголовки и каждый кусок тела; тело — под
    потолком `max_response_bytes` распакованных байт."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport | None = None,
        *,
        verify: bool = True,
        deadline: float | None = None,
        max_response_bytes: int | None = None,
    ) -> None:
        self._inner = inner or _public_only_transport(verify)
        settings = config.crawl
        self.deadline = settings.deadline_seconds if deadline is None else deadline
        self.max_response_bytes = (
            settings.max_response_bytes if max_response_bytes is None else max_response_bytes
        )

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._guarded(request)

    async def _guarded(self, request: httpx.Request) -> httpx.Response:
        """Тело `handle_async_request` — вне метода с `@override`: функцию с декоратором mutmut
        3.8.1 не портит (проба 14)."""
        deadline_at = asyncio.get_running_loop().time() + self.deadline
        request.headers["Accept-Encoding"] = bounded_accept(request.headers.get("Accept-Encoding"))
        try:
            async with asyncio.timeout_at(deadline_at) as limit:
                await asyncio.to_thread(addresses.check_url, request.url)
                response = await self._inner.handle_async_request(request)
        except TimeoutError:
            if not limit.expired():
                raise
            raise deadline_error(self.deadline, request) from None
        # Шаг не больше потолка и не ноль: для zlib `max_length=0` — «без предела».
        step = max(1, min(INFLATE_STEP, self.max_response_bytes))
        decoder = decoder_for(response, request.url, step)
        stream = CappedStream(
            cast(httpx.AsyncByteStream, response.stream),
            limit=self.max_response_bytes,
            decoder=decoder,
            deadline=(self.deadline, deadline_at),
            request=request,
        )
        answer = httpx.Response(
            status_code=response.status_code,
            headers=answer_headers(response, decoded=decoder is not None),
            stream=stream,
            extensions=response.extensions,
            request=request,
        )
        stream.marks = answer.extensions
        return answer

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
