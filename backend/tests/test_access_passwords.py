"""Пароли: хеш Argon2id и сверка (A130–A133, A135, A136, A140, A141).

Argon2 — с настоящими параметрами; хеш `H` считается один раз на модуль. Знаки, которых на глаз не
различить, — через `chr`: краткая, лигатура, суррогат, U+1F85 (L128); длины в знаках, точках и
байтах сверяет `test_samples`. Подменный хешер считает вызовы Argon2, одновременные вызовы и имена
потоков; задержка внутри него — подменой, а не гонкой.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
import unicodedata
from collections.abc import Awaitable, Callable

import pytest
from argon2 import PasswordHasher, Type
from argon2.low_level import hash_secret

from ai_geo_audit.access import passwords

LOGGER = "ai_geo_audit.access.passwords"
#: `P` — «сосна-река-гора-ветер», 21 знак.
P = "сосна-река-гора-ветер"
#: `B` — битый хеш своего вида.
B = "$argon2id$v=19$испорчен"
#: Хеш вида bcrypt (A132).
BCRYPT = "$2b$12$" + "a" * 53
BREVE = chr(0x306)
#: `Й15` с «й» одним знаком (U+0439) и с краткой — на одну кодовую точку больше (A133).
Y15 = "ж" + chr(0x439) + "влмнопрстуфхц"
Y15_BREVE = "жи" + BREVE + "влмнопрстуфхц"
#: «film-сосна-река-1» с лигатурой «fi» (U+FB01) и без неё (A133).
LIGATURE = chr(0xFB01) + "lm-сосна-река-1"
PLAIN = "film-сосна-река-1"
#: `К256` — 256 кириллических букв, 512 байт (A135).
K256 = ("щзхжлдорпавыфяц" * 18)[:256]
#: Знак U+1F85 в NFD — четыре точки: 256 знаков — 1024 точки (A135).
GREEK_NFD = unicodedata.normalize("NFD", chr(0x1F85)) * 256
#: «Тот же пароль» A136 — 20 знаков с одиноким суррогатом.
SURROGATE = "сосна-река-" + chr(0xD800) + "-гора-ве"
#: Пароль из 80 знаков: сверка целиком, а не первые 72 байта.
P80 = "сосна-река-гора-" * 5
FOREIGN = "Хеш пароля чужого вида, а не argon2id"
BROKEN = "Хеш пароля испорчен"


class CountingHasher:
    """Подменный хешер: вызовы, одновременные вызовы и имена потоков; задержка — внутри вызова."""

    result = "$argon2id$v=19$m=65536,t=3,p=4$подмена"
    #: Длины соли и хеша — как у хешера модуля: сверка формы читает их у хешера.
    salt_len = 16
    hash_len = 32

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.calls: list[str] = []
        self.names: list[str] = []
        self.active = 0
        self.peak = 0
        self._lock = threading.Lock()

    def _call(self, what: str) -> None:
        with self._lock:
            self.calls.append(what)
            self.names.append(threading.current_thread().name)
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(self.delay)
        with self._lock:
            self.active -= 1

    def hash(self, data: bytes) -> str:
        self._call("hash")
        return self.result

    def verify(self, h: str, data: bytes) -> bool:
        self._call("verify")
        return True

    def check_needs_rehash(self, h: str) -> bool:
        self._call("check_needs_rehash")
        return False


@pytest.fixture(scope="module")
def hashed() -> str:
    """`H` — `hash_password(P)`, один раз на модуль."""
    return passwords.hash_password(P)


@pytest.fixture(scope="module")
def argon2i() -> str:
    """Хеш от `P` вида `$argon2i$` с параметрами своего вида."""
    raw = hash_secret(
        P.encode(),
        b"0123456789abcdef",
        time_cost=3,
        memory_cost=65536,
        parallelism=4,
        hash_len=32,
        type=Type.I,
    )
    return raw.decode()


def shaped(
    *,
    time_cost: int = 3,
    memory_cost: int = 65536,
    parallelism: int = 4,
    hash_len: int = 32,
    salt_len: int = 16,
) -> str:
    """Хеш `P` от хешера с параметрами модуля, кроме названных: `t`, `m`, `p`, длины хеша и соли."""
    return PasswordHasher(
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
        hash_len=hash_len,
        salt_len=salt_len,
        type=Type.ID,
    ).hash(P)


#: Соседи битого `B` — из `H`: без пяти знаков; другой формы — хеш 28 байт и соль 8 байт; своей
#: формы с «!» и с «ж» последним знаком.
OTHER_FORMS = [
    pytest.param(lambda h: h[:-5], id="H-5"),
    pytest.param(lambda _: shaped(hash_len=28), id="H28"),
    pytest.param(lambda _: shaped(salt_len=8), id="S8"),
    pytest.param(lambda h: h[:-1] + "!", id="H-not-b64"),
    pytest.param(lambda h: h[:-1] + "ж", id="H-not-ascii"),
]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> CountingHasher:
    """Подменный хешер вместо Argon2 модуля."""
    counting = CountingHasher()
    monkeypatch.setattr(passwords, "HASHER", counting)
    return counting


def errors(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Записи ERROR журнала паролей."""
    return [r for r in caplog.records if r.name == LOGGER and r.levelno == logging.ERROR]


def carried(record: logging.LogRecord) -> str:
    """Всё, что запись способна вынести наружу: сообщение, аргументы, поля `extra`, исключение."""
    return repr(vars(record))


async def ticks_during[T](work: Awaitable[T]) -> tuple[T, int]:
    """Тики цикла раз в 1 мс, пока идёт `work`: занятый цикл тиков не даёт."""
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.001)
            ticks += 1

    task = asyncio.create_task(ticker())
    await asyncio.sleep(0)
    start = ticks
    try:
        result = await work
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    return result, ticks - start


def test_samples() -> None:
    """Обозначения спеки — длины в знаках, точках и байтах; образец «80 знаков» без последнего
    знака длиннее 72 байт: обрезку до 72 байт сверка его заметила бы."""
    assert len(P) == 21
    assert (len(Y15), len(Y15_BREVE)) == (15, 16)
    assert unicodedata.normalize("NFC", Y15_BREVE) == Y15
    assert Y15.encode() != Y15_BREVE.encode()
    assert unicodedata.normalize("NFC", LIGATURE) == LIGATURE
    assert unicodedata.normalize("NFKC", LIGATURE) == PLAIN
    assert (len(K256), len(K256.encode())) == (256, 512)
    assert (len(GREEK_NFD), len(unicodedata.normalize("NFC", GREEK_NFD))) == (1024, 256)
    assert len(SURROGATE) == 20
    assert len(P80) == 80
    assert len(P80[:-1].encode()) > 72


def test_hash_form(hashed: str) -> None:
    """A130: `hash_password(P)` — начало `$argon2id$v=19$m=65536,t=3,p=4$`, `P` в строке нет; хвост
    после параметров — соль 22 знака и хеш 43: 16 и 32 байта в base64."""
    head = "$argon2id$v=19$m=65536,t=3,p=4$"
    assert hashed.startswith(head)
    assert P not in hashed
    salt, digest = hashed.removeprefix(head).split("$")
    assert (len(salt), len(digest)) == (22, 43)


def test_hash_salted(hashed: str) -> None:
    """A130: `hash_password(P)` дважды — два разных хеша: соль своя у каждого."""
    again = passwords.hash_password(P)
    assert again != hashed
    assert again.split("$")[4] != hashed.split("$")[4]


def test_verify(hashed: str) -> None:
    """A130: `verify_password(P, H)` — `True`; `P` с другой последней буквой — `False`."""
    assert passwords.verify_password(P, hashed) is True
    assert passwords.verify_password(P[:-1] + "а", hashed) is False


def test_hash_empty(fake: CountingHasher) -> None:
    """A131: `hash_password("")` — `WeakPasswordError`, причина `empty`; хеша нет."""
    with pytest.raises(passwords.WeakPasswordError) as caught:
        passwords.hash_password("")
    assert caught.value.reason == "empty"
    assert str(caught.value) == "Пароль пуст"
    assert fake.calls == []


def test_verify_empty(hashed: str) -> None:
    """A131: `verify_password("", H)`, `(P, "")`, `(P, None)` — `False` во всех трёх."""
    assert passwords.verify_password("", hashed) is False
    assert passwords.verify_password(P, "") is False
    assert passwords.verify_password(P, None) is False


@pytest.mark.parametrize(
    ("password", "given"),
    [
        pytest.param(P, lambda h: h, id="match"),
        pytest.param(P[:-1] + "а", lambda h: h, id="mismatch"),
        pytest.param("", lambda h: h, id="empty-password"),
        pytest.param(P, lambda _: "", id="empty-hash"),
        pytest.param(P, lambda _: None, id="no-hash"),
        pytest.param(SURROGATE, lambda h: h, id="surrogate"),
    ],
)
def test_no_error_record(
    hashed: str,
    password: str,
    given: Callable[[str], str | None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Сверка без записи ERROR: пароль совпал и не совпал, пароль пуст, хеш пуст и хеша нет,
    пароль с одиноким суррогатом. Запись — только у хеша чужого вида и битого: несовпадение и
    негодный пароль — не сбой."""
    caplog.set_level(logging.ERROR, logger=LOGGER)
    passwords.verify_password(password, given(hashed))
    assert errors(caplog) == []


def test_verify_broken(caplog: pytest.LogCaptureFixture) -> None:
    """A132: `verify_password(P, B, user_id=7)` — `False`; одна ERROR с `user_id=7`, без `P` и
    `B`."""
    caplog.set_level(logging.ERROR, logger=LOGGER)
    assert passwords.verify_password(P, B, user_id=7) is False
    [record] = errors(caplog)
    assert record.__dict__["user_id"] == 7
    assert P not in carried(record)
    assert B not in carried(record)


@pytest.mark.parametrize("spoil", OTHER_FORMS)
def test_verify_other_forms(
    hashed: str, spoil: Callable[[str], str], caplog: pytest.LogCaptureFixture
) -> None:
    """Соседи битого `B` — тот же ответ: `False`, одна запись ERROR с `user_id=7`, без `P` и хеша.
    `H` без пяти последних знаков; хеши `P` другой формы, хеш 28 байт и соль 8 байт: Argon2 пустил
    бы их с верным паролем, держит сверка формы до Argon2; `H` с «!» и с «ж» последним знаком:
    форма своя, Argon2 бросает `VerificationError` и `UnicodeEncodeError` (проба T1, п. 2, и проба
    формы — decisions). Ни один случай не зависит от соли."""
    broken = spoil(hashed)
    caplog.set_level(logging.ERROR, logger=LOGGER)
    assert passwords.verify_password(P, broken, user_id=7) is False
    [record] = errors(caplog)
    assert record.__dict__["user_id"] == 7
    assert P not in carried(record)
    assert broken not in carried(record)


@pytest.mark.parametrize("spoil", [pytest.param(lambda _: B, id="B"), *OTHER_FORMS])
def test_broken_record(
    hashed: str, spoil: Callable[[str], str], caplog: pytest.LogCaptureFixture
) -> None:
    """Запись битого хеша — текст «Хеш пароля испорчен», без трассы исключения: трасса вынесла бы
    в журнал данные исключения Argon2."""
    caplog.set_level(logging.ERROR, logger=LOGGER)
    passwords.verify_password(P, spoil(hashed), user_id=7)
    [record] = errors(caplog)
    assert record.getMessage() == BROKEN
    assert record.exc_info is None


def test_form_before_argon2(
    hashed: str, fake: CountingHasher, caplog: pytest.LogCaptureFixture
) -> None:
    """Хеш другой формы — `B`, `H` без пяти знаков, хеш 28 байт, соль 8 байт — до Argon2 не
    доходит: подменный хешер не зван, ответ `False` и запись ERROR на каждый. Хеш своей формы
    доходит: подменный хешер отвечает «совпал», и сверка `H` — `True`."""
    caplog.set_level(logging.ERROR, logger=LOGGER)
    for broken in (B, hashed[:-5], shaped(hash_len=28), shaped(salt_len=8)):
        assert passwords.verify_password(P, broken, user_id=7) is False
    assert fake.calls == []
    assert [r.getMessage() for r in errors(caplog)] == [BROKEN] * 4
    assert passwords.verify_password(P, hashed) is True
    assert fake.calls == ["verify"]


@pytest.mark.parametrize(
    ("was", "now"),
    [
        pytest.param("m=65536,", "m=131072,", id="m=131072"),
        pytest.param("m=65536,", "m=65537,", id="m=65537"),
        pytest.param(",t=3,", ",t=4,", id="t=4"),
        pytest.param(",p=4$", ",p=8$", id="p=8"),
        pytest.param(",p=4$", ",p=5$", id="p=5"),
    ],
)
def test_params_above_ceiling(
    hashed: str, was: str, now: str, fake: CountingHasher, caplog: pytest.LogCaptureFixture
) -> None:
    """`H` с параметром выше потолка в строке — `m` выше 65536 КиБ, `t` выше 3, `p` выше 4 — битый:
    `False`, одна запись «Хеш пароля испорчен», подменный хешер не зван. Argon2 взял бы параметры
    из строки: память и поток пула — в разы больше, ответ — несовпадение без записи (проба второй
    проверяющей, decisions). Случаи на единицу выше потолка держат и сдвиг самого потолка."""
    caplog.set_level(logging.ERROR, logger=LOGGER)
    assert passwords.verify_password(P, hashed.replace(was, now), user_id=7) is False
    assert fake.calls == []
    assert [r.getMessage() for r in errors(caplog)] == [BROKEN]


@pytest.mark.parametrize(
    "weaker",
    [
        pytest.param({"time_cost": 2}, id="t=2"),
        pytest.param({"memory_cost": 32768}, id="m=32768"),
        pytest.param({"parallelism": 2}, id="p=2"),
    ],
)
def test_params_below_ceiling(weaker: dict[str, int], caplog: pytest.LogCaptureFixture) -> None:
    """Хеш верного пароля с параметром слабее — `t=2`, `m=32768`, `p=2` — сверяется: `True` без
    записи ERROR. Потолок — не равенство параметрам хешера: хеш слабее проходит сверку, и вход
    перехеширует его."""
    caplog.set_level(logging.ERROR, logger=LOGGER)
    assert passwords.verify_password(P, shaped(**weaker)) is True
    assert errors(caplog) == []


@pytest.mark.parametrize("kind", ["argon2i", "bcrypt"])
def test_verify_foreign(argon2i: str, kind: str, caplog: pytest.LogCaptureFixture) -> None:
    """A132: хеш от `P` вида `$argon2i$` и хеш вида bcrypt `$2b$12$…` — `False`; одна запись ERROR.
    `$argon2i$` верного пароля библиотека сама пускает (проба T1, п. 2): держит своя сверка вида."""
    foreign = argon2i if kind == "argon2i" else BCRYPT
    caplog.set_level(logging.ERROR, logger=LOGGER)
    assert passwords.verify_password(P, foreign) is False
    assert len(errors(caplog)) == 1


@pytest.mark.parametrize("kind", ["argon2i", "bcrypt"])
def test_foreign_record(argon2i: str, kind: str, caplog: pytest.LogCaptureFixture) -> None:
    """Запись хеша чужого вида — текст «Хеш пароля чужого вида, а не argon2id» и `user_id`
    вызывающего (не назван — `None`), без трассы исключения, без пароля и хеша."""
    foreign = argon2i if kind == "argon2i" else BCRYPT
    caplog.set_level(logging.ERROR, logger=LOGGER)
    passwords.verify_password(P, foreign)
    passwords.verify_password(P, foreign, user_id=7)
    assert [r.getMessage() for r in errors(caplog)] == [FOREIGN] * 2
    assert [r.__dict__["user_id"] for r in errors(caplog)] == [None, 7]
    for each in errors(caplog):
        assert each.exc_info is None
        assert P not in carried(each)
        assert foreign not in carried(each)


def test_nfc_breve() -> None:
    """A133: хеш `Й15` с «й» одним знаком, сверка `Й15` с краткой — `True`: тот же пароль; хеш от
    `Й15` с краткой, сверка `Й15` с «й» одним знаком — `True`."""
    assert passwords.verify_password(Y15_BREVE, passwords.hash_password(Y15)) is True
    assert passwords.verify_password(Y15, passwords.hash_password(Y15_BREVE)) is True


def test_nfc_ligature() -> None:
    """A133: хеш «film-сосна-река-1» с лигатурой «fi» (U+FB01), сверка `film-сосна-река-1` —
    `False`: лигатура цела, NFC, а не NFKC."""
    assert passwords.verify_password(PLAIN, passwords.hash_password(LIGATURE)) is False


def test_k256() -> None:
    """A135: хеш `К256`, сверка `К256` с этим хешем — `True`: 256 знаков проходят хеш и сверку."""
    assert passwords.verify_password(K256, passwords.hash_password(K256)) is True


def test_whole() -> None:
    """A135: хеш от 80 знаков, сверка пароля, отличного только 80-м знаком, — `False`: сверка
    целиком, а не первые 72 байта."""
    assert passwords.verify_password(P80[:-1] + "ы", passwords.hash_password(P80)) is False


def test_verify_257(hashed: str, fake: CountingHasher) -> None:
    """A135: `verify_password` с паролем из 257 знаков и `H` — `False`; Argon2 не вызван."""
    assert passwords.verify_password(K256 + "щ", hashed) is False
    assert fake.calls == []


def test_hash_257(fake: CountingHasher) -> None:
    """A135: `hash_password` с паролем из 257 знаков — `WeakPasswordError`, причина `long`; хеша
    нет."""
    with pytest.raises(passwords.WeakPasswordError) as caught:
        passwords.hash_password(K256 + "щ")
    assert caught.value.reason == "long"
    assert str(caught.value) == "Пароль длиннее 256 знаков"
    assert fake.calls == []


def test_points_1024() -> None:
    """A135: хеш и сверка 256 знаков U+1F85 в NFD, 1024 точки, — `True`: граница до NFC — по
    выходу, 256."""
    assert passwords.verify_password(GREEK_NFD, passwords.hash_password(GREEK_NFD)) is True


def test_points_1025(hashed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Сосед границы до NFC — 1025 точек: отказ `long` у хеша и `False` у сверки, NFC не вызван;
    1024 точки до NFC доходят."""
    seen: list[int] = []
    real = passwords.normalize

    def counted(p: str) -> str:
        seen.append(len(p))
        return real(p)

    monkeypatch.setattr(passwords, "normalize", counted)
    with pytest.raises(passwords.WeakPasswordError) as caught:
        passwords.hash_password(GREEK_NFD + "щ")
    assert caught.value.reason == "long"
    assert passwords.verify_password(GREEK_NFD + "щ", hashed) is False
    assert seen == []
    assert passwords.verify_password(GREEK_NFD, hashed) is False
    assert seen == [1024]


def test_hash_surrogate(fake: CountingHasher) -> None:
    """A136: `hash_password` с паролем из 20 знаков с одиноким суррогатом — `WeakPasswordError`,
    причина `encoding`; хеша нет."""
    with pytest.raises(passwords.WeakPasswordError) as caught:
        passwords.hash_password(SURROGATE)
    assert caught.value.reason == "encoding"
    assert str(caught.value) == "В пароле знак, который нельзя сохранить: наберите пароль заново"
    assert fake.calls == []


def test_surrogate_no_chain(fake: CountingHasher) -> None:
    """Отказ `encoding` — без исключения кодека в цепочке: оно несёт пароль целиком."""
    with pytest.raises(passwords.WeakPasswordError) as caught:
        passwords.hash_password(SURROGATE)
    assert (caught.value.__context__, caught.value.__cause__) == (None, None)


def test_verify_surrogate(hashed: str) -> None:
    """A136: `verify_password` с тем же паролем и `H` — `False` без исключения."""
    assert passwords.verify_password(SURROGATE, hashed) is False


async def test_hash_async_ticks() -> None:
    """A140: `hash_password_async(P)`, тикер цикла раз в 1 мс, — за хеш тиков больше 10."""
    _, ticks = await ticks_during(passwords.hash_password_async(P))
    assert ticks > 10


async def test_hash_inline_ticks() -> None:
    """A140: `hash_password(P)` прямо в цикле, тот же тикер, — 0 тиков: счёт тиков сам работает."""

    async def inline() -> str:
        return passwords.hash_password(P)

    _, ticks = await ticks_during(inline())
    assert ticks == 0


async def test_hash_answer_form() -> None:
    """Хеш из пула и хеш прямо в цикле — своего вида, с параметрами модуля: счёт тиков меряет
    настоящий хеш, а не пустой ответ."""
    head = "$argon2id$v=19$m=65536,t=3,p=4$"

    async def inline() -> str:
        return passwords.hash_password(P)

    assert (await passwords.hash_password_async(P)).startswith(head)
    assert (await inline()).startswith(head)


async def test_verify_async_ticks(hashed: str) -> None:
    """A140: `verify_password_async(P, H)` и тот же тикер — `True`; тиков больше 10."""
    result, ticks = await ticks_during(passwords.verify_password_async(P, hashed))
    assert result is True
    assert ticks > 10


async def test_async_user_id(caplog: pytest.LogCaptureFixture) -> None:
    """Битый хеш через пул — `False`, и `user_id` вызывающего доходит до записи ERROR."""
    caplog.set_level(logging.ERROR, logger=LOGGER)
    assert await passwords.verify_password_async(P, B, user_id=7) is False
    assert [r.__dict__["user_id"] for r in errors(caplog)] == [7]


async def test_five_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A140: пять `hash_password_async` разом — в Argon2 разом не больше двух, готовы все пять;
    имя потока внутри Argon2 — `argon2-…` у каждого: общий пул не занят."""
    slow = CountingHasher(delay=0.05)
    monkeypatch.setattr(passwords, "HASHER", slow)
    done = await asyncio.gather(*(passwords.hash_password_async(P) for _ in range(5)))
    assert done == [CountingHasher.result] * 5
    assert slow.peak <= 2
    assert len(slow.names) == 5
    assert all(name.startswith("argon2-") for name in slow.names)


async def test_five_verify_at_once(hashed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Пять `verify_password_async` разом — в Argon2 разом ровно два: пул из двух потоков; ответ
    `True` у всех пяти; имя потока внутри Argon2 — `argon2-…`: сверка идёт в своём пуле, общий пул
    не занят."""
    slow = CountingHasher(delay=0.05)
    monkeypatch.setattr(passwords, "HASHER", slow)
    done = await asyncio.gather(*(passwords.verify_password_async(P, hashed) for _ in range(5)))
    assert done == [True] * 5
    assert slow.calls == ["verify"] * 5
    assert slow.peak == 2
    assert all(name.startswith("argon2-") for name in slow.names)


async def test_pool_renewed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Пул у ребёнка `fork`: `_renew_pool` ставит новый пул с прежними свойствами — пять
    `hash_password_async` разом, в Argon2 разом ровно два, потоки `argon2-…`. Зовётся здесь прямо,
    а не только при импорте и у ребёнка: иначе mutmut не связал бы его ни с одним тестом. Прежний
    пул закрыт — потоков он не оставляет."""
    slow = CountingHasher(delay=0.05)
    monkeypatch.setattr(passwords, "HASHER", slow)
    old = passwords._POOL[0]
    passwords._renew_pool()
    old.shutdown(wait=True)
    assert passwords._POOL[0] is not old
    done = await asyncio.gather(*(passwords.hash_password_async(P) for _ in range(5)))
    assert done == [CountingHasher.result] * 5
    assert slow.peak == 2
    assert all(name.startswith("argon2-") for name in slow.names)


# Python 3.12 предупреждает в родителе: `fork` многопоточного процесса может запереть ребёнка на
# чужом замке. Ребёнок этого теста только хеширует в пуле подменным хешером и выходит через
# `os._exit`; фильтр — только на этот тест, а не в pyproject (decisions).
@pytest.mark.filterwarnings(
    "ignore:This process .* is multi-threaded, use of fork:DeprecationWarning"
)
def test_pool_after_fork(fake: CountingHasher) -> None:
    """Пул у ребёнка `fork`: родитель хеширует в пуле — поток `argon2-…` остаётся ждать, — затем
    `fork`; ребёнок хеширует в своём пуле за 5 с, поток `argon2-…`, а пул родителя прежний. Без
    нового пула у ребёнка работа не начинается: поток родителя в ребёнке мёртв, а семафор простоя
    пула его помнит (проба `repro_fork_pool.py`, decisions). Исход ребёнка — код выхода."""
    assert asyncio.run(passwords.hash_password_async(P)) == CountingHasher.result
    pool = passwords._POOL[0]
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            asyncio.run(asyncio.wait_for(passwords.hash_password_async(P), timeout=5))
            ok = fake.calls == ["hash", "hash"] and fake.names[-1].startswith("argon2-")
            code = 0 if ok else 2
        finally:
            os._exit(code)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    assert passwords._POOL[0] is pool


def test_needs_rehash(hashed: str, argon2i: str) -> None:
    """A141: `needs_rehash` у хеша с `t=2` — `True`; `needs_rehash(H)` — `False`; у хеша вида
    `$argon2i$` — `True`."""
    assert passwords.needs_rehash(shaped(time_cost=2)) is True
    assert passwords.needs_rehash(hashed) is False
    assert passwords.needs_rehash(argon2i) is True


def test_needs_rehash_bcrypt() -> None:
    """Хеш не Argon2, bcrypt, — перехеш нужен: `$argon2i$` библиотека узнаёт сама, а на bcrypt
    бросает `InvalidHashError` (проба T1, п. 3)."""
    assert passwords.needs_rehash(BCRYPT) is True
