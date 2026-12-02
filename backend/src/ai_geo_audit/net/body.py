"""Тело ответа исходящего запроса (Ч4.1а): потолок по распакованным байтам — лишнее не читается и не
распаковывается, обрезанный ответ отмечен; gzip и deflate распаковывает транспорт шагами не длиннее
64 КБ и потолка; непрошеное сжатие с непустым телом — отказ; `Accept-Encoding` — только из того, что
распаковываем с пределом; charset, которым текст не читается, из `Content-Type` убран.

Бомба gzip у соседа 2026-11-20: 29 КБ на входе — 30 МБ на выходе, а распаковку httpx делает выше
транспорта, и потолок её не видел. Поэтому распаковка — здесь, и httpx получает ответ без
`Content-Encoding`. Срок ответа держит и каждый кусок тела: капля по байту укладывается в предел
каждой операции httpx, но не в один срок по часам цикла (L83).
"""

from __future__ import annotations

import asyncio
import codecs
import zlib
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import aclosing
from typing import Final, override

import httpx

#: Больше этого распаковка за шаг не выдаёт (и не больше потолка): 64 КБ deflate разворачиваются
#: до ~64 МБ за один вызов, если вызов не ограничен.
INFLATE_STEP: Final = 64 * 1024
#: Сжатия, которые распаковываем сами с пределом на шаг.
_CODINGS: Final = frozenset({"gzip", "x-gzip", "deflate"})
#: Что просим у сайта, если вызывающий не оставил своего из того, что распаковываем.
ACCEPT_ENCODING: Final = "gzip, deflate"


class UnboundedEncodingError(httpx.DecodingError):
    """Сайт сжал ответ тем, что распаковать с пределом нечем."""


class ResponseDeadlineError(httpx.TimeoutException):
    """Ответ дольше предела целиком — оборван, соединение закрыто."""


def deadline_error(seconds: float, request: httpx.Request) -> ResponseDeadlineError:
    """Отказ по сроку ответа; дробь — с запятой, как в тексте спеки (A435)."""
    shown = f"{seconds:g}".replace(".", ",")
    return ResponseDeadlineError(f"ответ дольше {shown} с — оборван", request=request)


def _zlib_wrapped(head: bytes) -> bool:
    """Первые два байта deflate — заголовок zlib (RFC 1950): метод 8 и проверка по модулю 31.
    Иначе — deflate без обёртки: так шлют многие серверы."""
    return head[0] & 0x0F == 8 and (head[0] * 256 + head[1]) % 31 == 0


class _Inflater:
    """Распаковка gzip и deflate выдачами не длиннее шага: бомба не разворачивается за один вызов;
    перестали просить выдачи (потолок) — остаток не распаковывается вовсе. Вид deflate — по
    заголовку zlib первых двух байт, а не попыткой с откатом, как у httpx: первый кусок сети в байт
    попытка не отвергает, и откат опаздывает (проба 15)."""

    def __init__(self, coding: str, step: int) -> None:
        self._coding = coding
        self._step = step
        self._head = b""
        self._zlib = None if coding == "deflate" else zlib.decompressobj(zlib.MAX_WBITS | 16)

    def feed(self, data: bytes) -> Iterator[bytes]:
        """Кусок тела с сети → распакованные выдачи по одной за шаг, пока выдача непуста: пустая —
        вход исчерпан и в распаковщике ничего не осталось (проба 15)."""
        if self._zlib is None:
            self._head += data
            if len(self._head) < 2:
                return
            data = self._head
            wbits = zlib.MAX_WBITS if _zlib_wrapped(data) else -zlib.MAX_WBITS
            self._zlib = zlib.decompressobj(wbits)
        piece = self._inflate(data)
        while piece:
            yield piece
            piece = self._inflate(self._zlib.unconsumed_tail)

    def _inflate(self, data: bytes) -> bytes:
        assert self._zlib is not None
        try:
            return self._zlib.decompress(data, self._step)
        except zlib.error as exc:
            raise httpx.DecodingError(
                f"сжатый ответ ({self._coding}) не распаковывается: {exc}"
            ) from exc


class _Refused:
    """Сжатие, которое не распаковать с пределом: пустое тело (перенаправление, HEAD) пропускаем,
    непустое — отказ словами."""

    def __init__(self, message: str) -> None:
        self._message = message

    def feed(self, data: bytes) -> Iterator[bytes]:
        if data:
            raise UnboundedEncodingError(self._message)
        return iter(())


def decoder_for(response: httpx.Response, url: httpx.URL, step: int) -> _Inflater | _Refused | None:
    """Чем распаковывать тело: `None` — тело не сжато."""
    codings = [
        coding.strip().lower()
        for coding in response.headers.get_list("content-encoding", split_commas=True)
    ]
    codings = [coding for coding in codings if coding not in ("", "identity")]
    if len(codings) == 1 and codings[0] in _CODINGS:
        return _Inflater(codings[0], step)
    if not codings:
        return None
    return _Refused(
        f"сайт сжал ответ {url} в «{', '.join(codings)}»: такое сжатие не просили и распаковать "
        "с пределом не можем"
    )


def bounded_accept(asked: str | None) -> str:
    """`Accept-Encoding` для сайта: из списка вызывающего — только то, что распаковываем с пределом;
    не осталось ничего — `ACCEPT_ENCODING`."""
    kept = [
        part.strip()
        for part in (asked or "").split(",")
        if part.split(";")[0].strip().lower() in {*_CODINGS, "identity"}
    ]
    return ", ".join(kept) or ACCEPT_ENCODING


def text_codec(name: str) -> str | None:
    """Имя кодека, которым читается текст, или `None`: `codecs.lookup` знает и нетекстовые кодеки
    (`base64`, `zlib`, `rot13`), на них `response.text` падает, — поэтому пробное чтение."""
    try:
        codec = codecs.lookup(name).name
        b"<".decode(codec, "replace")
    except (LookupError, ValueError):  # ValueError — у `undefined` и `idna`
        return None
    return codec


def answer_headers(response: httpx.Response, *, decoded: bool) -> httpx.Headers:
    """Заголовки ответа для httpx: распакованный — без сжатия и длины сжатого тела, иначе httpx
    распакует второй раз; charset, которым текст не читается, — `Content-Type` без параметров, и
    кодировку решает `default_encoding` клиента."""
    headers = httpx.Headers(
        [
            (name, value)
            for name, value in response.headers.raw
            if not decoded or name.lower() not in (b"content-encoding", b"content-length")
        ]
    )
    charset = response.charset_encoding
    if charset is not None and text_codec(charset) is None:
        headers["Content-Type"] = response.headers["Content-Type"].partition(";")[0].strip()
    return headers


class CappedStream(httpx.AsyncByteStream):
    """Поток тела: потолок по распакованным байтам, распаковка шагами, срок ответа на каждом куске;
    обрезанный — отметка `guard_truncated` в `marks`: сколько байт отдано. `marks` — `extensions`
    готового ответа: httpx копирует словарь при создании ответа, поэтому его отдают потоку после."""

    def __init__(
        self,
        stream: httpx.AsyncByteStream,
        *,
        limit: int,
        decoder: _Inflater | _Refused | None,
        deadline: tuple[float, float],
        request: httpx.Request,
    ) -> None:
        self._stream = stream
        self._limit = limit
        self._decoder = decoder
        self._seconds, self._deadline_at = deadline
        self._request = request
        self.marks: dict[str, object] = {}

    @override
    def __aiter__(self) -> AsyncIterator[bytes]:
        return self._capped()

    async def _capped(self) -> AsyncGenerator[bytes]:
        """Тело под потолком — вне метода с `@override`: функцию с декоратором mutmut 3.8.1 не
        портит (проба 14)."""
        read = 0
        async with aclosing(self._pieces()) as pieces:
            async for piece in pieces:
                read += len(piece)
                if read > self._limit:
                    self.marks["guard_truncated"] = self._limit
                    yield piece[: self._limit - read]
                    return
                yield piece

    async def _pieces(self) -> AsyncGenerator[bytes]:
        """Тело кусками — распакованными, если ответ сжат. Хвоста после последнего куска нет:
        выжимка `feed` оставляет распаковщик пустым (проба 15)."""
        async with aclosing(self._chunks()) as chunks:
            async for chunk in chunks:
                if self._decoder is None:
                    yield chunk
                    continue
                for piece in self._decoder.feed(chunk):
                    yield piece

    async def _chunks(self) -> AsyncGenerator[bytes]:
        """Куски с сети, каждый — под сроком ответа."""
        source = aiter(self._stream)
        while True:
            try:
                async with asyncio.timeout_at(self._deadline_at) as limit:
                    chunk = await anext(source)
            except StopAsyncIteration:
                return
            except TimeoutError:
                if not limit.expired():
                    raise
                raise deadline_error(self._seconds, self._request) from None
            yield chunk

    @override
    async def aclose(self) -> None:
        await self._stream.aclose()
