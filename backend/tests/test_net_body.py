"""Тело ответа (A433, A434, A436): потолок по распакованным байтам и отметка `guard_truncated`,
бомба gzip — по куску на шаг и малым пиком памяти, gzip и deflate с обёрткой zlib и без — целиком
и мелкими кусками сети; непрошеное сжатие — отказ, `identity` и пустое — не сжатие,
`Accept-Encoding` — только из того, что распаковываем; charset, которым текст не читается, —
убран с параметрами, прочие заголовки — на месте. Сверх примеров спеки: обрезанный ответ
закрывает свой внутренний поток, имя сжатия — без регистра. Сайт — подмена внутреннего
транспорта; потолок — аргументом или из настроек."""

from __future__ import annotations

import asyncio
import gzip
import tracemalloc
import zlib
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from net_fakes import FakeDns, Site, install_dns

from ai_geo_audit.net.body import CappedStream, UnboundedEncodingError
from ai_geo_audit.net.transport import GuardedTransport

URL = "https://site.example/"
#: Обычная страница около 150 КБ.
PAGE = ("<p>страница</p>" * 6500).encode()


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    """Ложный DNS на время теста."""
    return install_dns(monkeypatch)


def site_with(body: bytes, **headers: str) -> Site:
    """Сайт: ответ на `/` с телом `body` и заголовками (`Content_Encoding` → `Content-Encoding`)."""
    site = Site({"site.example/": (200, {k.replace("_", "-"): v for k, v in headers.items()})})
    site.body = body
    return site


def over(site: Site, limit: int | None = None) -> httpx.AsyncClient:
    """Клиент над Сайтом с транспортом защиты; `limit` — потолок, иначе из настроек."""
    return httpx.AsyncClient(transport=GuardedTransport(site, max_response_bytes=limit))


async def streamed(client: httpx.AsyncClient) -> list[int]:
    """Длины кусков тела, как их отдаёт поток ответа."""
    async with client.stream("GET", URL) as response:
        return [len(chunk) async for chunk in response.aiter_raw()]


async def test_a433_body_is_cut_at_the_cap_and_marked(dns: FakeDns) -> None:
    """A433: 5000 байт при потолке 1000 — 1000 байт и отметка `guard_truncated` — 1000."""
    async with over(site_with(b"x" * 5000), 1000) as client:
        response = await client.get(URL)
    assert (len(response.content), response.extensions["guard_truncated"]) == (1000, 1000)


class ClosedFlag(httpx.AsyncByteStream):
    """Внутренний поток: 5000 байт одним куском; `closed` — позван ли его `aclose`. Свой `aclose`, а
    не соединение настоящей службы: поток httpcore закрывают и финализаторы асинхронных генераторов
    — без `aclose` обёртки служба видит закрытие на миллисекунду позже (проба 18)."""

    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"x" * 5000

    async def aclose(self) -> None:
        self.closed = True


async def test_cut_response_closes_the_inner_stream(dns: FakeDns) -> None:
    """5000 байт при потолке 1000 — 1000 байт, отметка, и закрытый ответ закрыл внутренний поток
    ещё при живом клиенте: иначе соединение обрезанного ответа отпускает сборщик, а не обёртка.
    Сверх примеров спеки."""
    inner_stream = ClosedFlag()
    inner = httpx.MockTransport(lambda sent: httpx.Response(200, stream=inner_stream, request=sent))
    async with httpx.AsyncClient(transport=GuardedTransport(inner, max_response_bytes=1000)) as c:
        response = await c.get(URL)
        closed_while_client_lives = inner_stream.closed
    assert (len(response.content), response.extensions["guard_truncated"]) == (1000, 1000)
    assert closed_while_client_lives


async def test_a433_gzip_bomb_is_cut_by_decompressed_bytes(dns: FakeDns) -> None:
    """A433: 30 МБ нулей в gzip — меньше 50 КБ по сети — при потолке 1 МБ: ровно 1 000 000 байт,
    отметка."""
    bomb = gzip.compress(bytes(30_000_000))
    assert len(bomb) < 50_000
    async with over(site_with(bomb, Content_Encoding="gzip"), 1_000_000) as client:
        response = await client.get(URL)
    assert (len(response.content), response.extensions["guard_truncated"]) == (1_000_000,) * 2


async def test_a433_bomb_streams_in_steps_at_the_default_cap(dns: FakeDns) -> None:
    """A433: та же бомба при умолчании, чтение потоком — куски не больше 65 536 байт, всего
    10 485 760, пик памяти (`tracemalloc`) меньше 5 МБ."""
    site = site_with(gzip.compress(bytes(30_000_000)), Content_Encoding="gzip")
    tracemalloc.start()
    try:
        async with over(site) as client:
            sizes = await streamed(client)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert (max(sizes), sum(sizes)) == (65_536, 10_485_760)
    assert peak < 5 * 1024 * 1024


async def test_a433_inflate_step_is_not_longer_than_the_cap(dns: FakeDns) -> None:
    """A433: 2 МБ нулей в gzip при потолке 1000 — куски не больше 1000, всего 1000."""
    async with over(site_with(gzip.compress(bytes(2_000_000)), Content_Encoding="gzip"), 1000) as c:
        sizes = await streamed(c)
    assert (max(sizes), sum(sizes)) == (1000, 1000)


async def test_a433_ordinary_gzip_page_arrives_whole(dns: FakeDns) -> None:
    """A433: обычная страница около 150 КБ в gzip — целиком, без `content-encoding` и
    `content-length`, `Content-Type` на месте; сайт получил `Accept-Encoding: gzip, deflate`."""
    site = site_with(gzip.compress(PAGE), Content_Encoding="gzip", Content_Type="text/html")
    async with over(site) as client:
        response = await client.get(URL)
    assert response.content == PAGE
    assert not {"content-encoding", "content-length"} & set(response.headers.keys())
    assert response.headers["Content-Type"] == "text/html"
    assert site.requests[0].headers["Accept-Encoding"] == "gzip, deflate"


PACKED: dict[str, tuple[str, Callable[[bytes], bytes]]] = {
    "gzip": ("gzip", gzip.compress),
    "deflate с обёрткой zlib": ("deflate", zlib.compress),
    "deflate без обёртки": ("deflate", lambda raw: zlib.compress(raw)[2:-4]),
}


@pytest.mark.parametrize("piece", [0, 1, 13], ids=["целиком", "по байту", "по 13 байт"])
@pytest.mark.parametrize(("coding", "pack"), list(PACKED.values()), ids=list(PACKED))
async def test_a433_compressed_body_whole_and_in_small_pieces(
    dns: FakeDns, coding: str, pack: Callable[[bytes], bytes], piece: int
) -> None:
    """A433: gzip, deflate с обёрткой zlib и без — тело целиком и кусками сети по байту и по 13
    байт: вид deflate решают первые два байта, а не первая попытка (проба 15)."""
    site = site_with(pack(PAGE), Content_Encoding=coding)
    site.piece = piece
    async with over(site) as client:
        assert (await client.get(URL)).content == PAGE


#: Блок deflate без сжатия на 23 байта: первые байты `01 17` кратны 31, а метод — не 8.
STORED = bytes.fromhex("01 17 00 e8 ff") + b"stored block of 23 byte"
RAW_HEADS = {
    "в два байта": (b"\x4a\x04", b"a"),
    "первые байты кратны 31": (STORED, b"stored block of 23 byte"),
}


@pytest.mark.parametrize(("sent", "page"), list(RAW_HEADS.values()), ids=list(RAW_HEADS))
async def test_a433_raw_deflate_is_told_by_both_header_rules(
    dns: FakeDns, sent: bytes, page: bytes
) -> None:
    """A433: deflate без обёртки — оборванный поток в два байта даёт свой знак, блок без сжатия с
    первыми байтами, кратными 31, но не методом 8 — тело: вид решают оба условия заголовка zlib и
    первые же два байта (проба 16)."""
    async with over(site_with(sent, Content_Encoding="deflate")) as client:
        assert (await client.get(URL)).content == page


async def test_a433_body_under_the_cap_has_no_mark(dns: FakeDns) -> None:
    """A433: ответ 500 байт при потолке 1000 — 500 байт без отметки, `Content-Length` на месте."""
    async with over(site_with(b"x" * 500), 1000) as client:
        response = await client.get(URL)
    assert (len(response.content), response.headers["Content-Length"]) == (500, "500")
    assert "guard_truncated" not in response.extensions


async def test_a433_stream_marks_its_own_dict_without_the_transport() -> None:
    """A433: поток с потолком без транспорта — 4 байта из 10 и отметка в своём `marks`."""
    deadline = (5.0, asyncio.get_running_loop().time() + 5)
    stream = CappedStream(
        httpx.ByteStream(b"x" * 10),
        limit=4,
        decoder=None,
        deadline=deadline,
        request=httpx.Request("GET", URL),
    )
    assert b"".join([chunk async for chunk in stream]) == b"xxxx"
    assert stream.marks == {"guard_truncated": 4}


@pytest.mark.parametrize("coding", ["br", "zstd", "gzip, gzip", "compress"])
async def test_a434_unasked_compression_with_a_body_is_refused(dns: FakeDns, coding: str) -> None:
    """A434: непустое тело с `Content-Encoding` — `br`, `zstd`, `gzip, gzip`, `compress` — отказ
    словами; это `httpx.DecodingError`."""
    async with over(site_with(b"packed", Content_Encoding=coding)) as client:
        with pytest.raises(UnboundedEncodingError) as caught:
            await client.get(URL)
    assert str(caught.value) == (
        f"сайт сжал ответ https://site.example/ в «{coding}»: такое сжатие не просили и "
        "распаковать с пределом не можем"
    )
    assert isinstance(caught.value, httpx.DecodingError)


@pytest.mark.parametrize("coding", ["GZIP", "Gzip"])
async def test_compression_name_is_case_insensitive(dns: FakeDns, coding: str) -> None:
    """Имя сжатия — без регистра (RFC 9110 §8.4.1): `Content-Encoding: GZIP` и `Gzip` — тело
    целиком, без `content-encoding`, а не отказ непрошеному сжатию. Сверх примеров спеки."""
    async with over(site_with(gzip.compress(PAGE), Content_Encoding=coding)) as client:
        response = await client.get(URL)
    assert response.content == PAGE
    assert "content-encoding" not in response.headers


async def test_a434_unasked_compression_with_an_empty_body_passes(dns: FakeDns) -> None:
    """A434: `br` с пустым телом — 200, тело пустое."""
    async with over(site_with(b"", Content_Encoding="br")) as client:
        response = await client.get(URL)
    assert (response.status_code, response.content) == (200, b"")


BROKEN = {
    "gzip": ("gzip", b"not gzip at all", "incorrect header check"),
    "deflate": ("deflate", b"not gzip at all", "invalid block type"),
    "метка gzip, данные zlib": ("gzip", zlib.compress(b"plain"), "incorrect header check"),
}


@pytest.mark.parametrize(("coding", "sent", "reason"), list(BROKEN.values()), ids=list(BROKEN))
async def test_a434_broken_compression_is_a_decoding_error(
    dns: FakeDns, coding: str, sent: bytes, reason: str
) -> None:
    """A434: битый gzip, битый deflate и данные zlib под меткой gzip — `httpx.DecodingError`
    «сжатый ответ (gzip) не распаковывается: …» с причиной zlib: метка gzip — только gzip, вид по
    заголовку не угадывается."""
    async with over(site_with(sent, Content_Encoding=coding)) as client:
        with pytest.raises(httpx.DecodingError) as caught:
            await client.get(URL)
    assert str(caught.value) == (
        f"сжатый ответ ({coding}) не распаковывается: Error -3 while decompressing data: {reason}"
    )


NOT_PACKED = {
    "identity": ("identity", b"plain"),
    "пустой": ("", b"plain"),
    "identity, gzip": ("identity, gzip", gzip.compress(b"plain")),
}


@pytest.mark.parametrize(("coding", "sent"), list(NOT_PACKED.values()), ids=list(NOT_PACKED))
async def test_a434_identity_and_empty_coding_are_not_compression(
    dns: FakeDns, coding: str, sent: bytes
) -> None:
    """A434: `Content-Encoding` — `identity`, пустой, `identity, gzip` — тело читается: `identity`
    и пустое значение сжатием не считаются, список — через запятую."""
    async with over(site_with(sent, Content_Encoding=coding)) as client:
        assert (await client.get(URL)).content == b"plain"


ASKED = {
    "gzip, deflate, br, zstd": "gzip, deflate",
    "br;q=1.0, gzip;q=0.5": "gzip;q=0.5",
    "identity": "identity",
    "br": "gzip, deflate",
}


@pytest.mark.parametrize(("asked", "sent"), list(ASKED.items()), ids=list(ASKED))
async def test_a434_site_gets_only_what_we_inflate(dns: FakeDns, asked: str, sent: str) -> None:
    """A434: вызывающий шлёт `Accept-Encoding` — сайт получает только то, что распаковываем с
    пределом; не осталось ничего — `gzip, deflate`."""
    site = site_with(b"ok")
    async with over(site) as client:
        await client.get(URL, headers={"Accept-Encoding": asked})
    assert site.requests[0].headers["Accept-Encoding"] == sent


@pytest.mark.parametrize("charset", ["zlib", "base64", "rot13", "undefined", "idna"])
async def test_a436_charset_that_reads_no_text_is_dropped(dns: FakeDns, charset: str) -> None:
    """A436: `charset` — `zlib`, `base64`, `rot13`, `undefined`, `idna` — `response.text` читается
    (utf-8) без ошибки, `Content-Type` — `text/html`."""
    site = site_with("привет".encode(), Content_Type=f"text/html; charset={charset}")
    async with over(site) as client:
        response = await client.get(URL)
    assert (response.text, response.headers["Content-Type"]) == ("привет", "text/html")


async def test_a436_all_parameters_go_with_the_unreadable_charset(dns: FakeDns) -> None:
    """A436: `text/html; q=1; charset=zlib` — `Content-Type` — `text/html`, без параметров."""
    site = site_with(b"ok", Content_Type="text/html; q=1; charset=zlib")
    async with over(site) as client:
        response = await client.get(URL)
    assert response.headers["Content-Type"] == "text/html"


@pytest.mark.parametrize("charset", ["windows-1251", "utf-16"])
async def test_a436_real_charset_stays(dns: FakeDns, charset: str) -> None:
    """A436: `charset=windows-1251` и `charset=utf-16` с телом в них — заголовок прежний, текст
    раскодирован: пробное чтение одного байта в utf-16 — не отказ кодека."""
    site = site_with("привет".encode(charset), Content_Type=f"text/html; charset={charset}")
    async with over(site) as client:
        response = await client.get(URL)
    assert response.headers["Content-Type"] == f"text/html; charset={charset}"
    assert response.text == "привет"
