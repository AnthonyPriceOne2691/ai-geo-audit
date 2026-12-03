"""Пароли: хеш Argon2id и сверка (A130–A133, A135, A136, A140, A141).

Параметры хеша — константами, а не настройкой: настройку ослабили бы без ревью; смена параметров —
перехеш после удачной сверки (`needs_rehash`, его зовёт вход Ч1.8). Пароль приводится к NFC до хеша
и до сверки (NIST SP 800-63B-4, п. 3.1.1.2) и сверяется целиком. Верх — 256 знаков после NFC; до NFC
длиннее 1024 точек — тот же ответ без NFC: NFC сводит в знак не больше четырёх точек, и по выходу
граница та же. Пароль, который не кодируется в UTF-8 (одинокий суррогат), — отказ `encoding` у хеша
и `False` у сверки, без исключения: исключение кодека несёт пароль целиком, поэтому в цепочку
отказа оно не попадает. Хеш чужого вида и битый хеш — `False` и запись ERROR в журнал процесса с
номером учётки `user_id`, без пароля и хеша. Сервис зовёт асинхронные обёртки: они идут в своём пуле
из двух потоков `argon2-…`, в Argon2 разом не больше двух вызовов по 64 МиБ, ждущие стоят в очереди
пула, а общий пул потоков им не занят. Правило нового пароля — Ч1.7б, список частых и утёкших —
Ч1.7а2.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import unicodedata
from concurrent.futures import ThreadPoolExecutor

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError, VerifyMismatchError

#: Хешер Argon2id с явными параметрами: `t=3`, `m=65536` КиБ, `p=4`, хеш 32 байта, соль 16 байт.
#: Умолчания `argon2-cffi` 25.1.0 те же, но новая версия библиотеки вправе их сменить (decisions).
HASHER = PasswordHasher(
    time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16, type=Type.ID
)
#: Начало хеша своего вида: чужой вид сверка не пускает, перехеш требует (A132, A141).
PREFIX = "$argon2id$"
#: Верх длины пароля — знаков после NFC (A135).
MAX_CHARS = 256
#: Верх до NFC — кодовых точек: NFC сводит в знак не больше четырёх (A135, «1024 точки»).
MAX_POINTS = 4 * MAX_CHARS
#: Фразы отказа по причинам (спека, «Обозначения»); `short`, `common` и `context` — правило, Ч1.7б.
PHRASES = {
    "empty": "Пароль пуст",
    "long": "Пароль длиннее 256 знаков",
    "encoding": "В пароле знак, который нельзя сохранить: наберите пароль заново",
}

_log = logging.getLogger(__name__)
#: Свой пул Argon2 (A140): потоки `argon2-_0` и `argon2-_1`, ждущие — в его очереди.
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="argon2-")


class WeakPasswordError(ValueError):
    """Пароль не годится: причина `reason` и фраза для человека; пароля в тексте нет."""

    def __init__(self, reason: str) -> None:
        super().__init__(PHRASES[reason])
        self.reason = reason


def normalize(p: str) -> str:
    """Пароль в NFC: «й» одним знаком и с краткой — один пароль, лигатура цела (A133)."""
    return unicodedata.normalize("NFC", p)


def _encoded(n: str) -> bytes | None:
    """Пароль в UTF-8; не кодируется — `None`: исключение кодека несёт пароль целиком (A136)."""
    try:
        return n.encode("utf-8")
    except UnicodeEncodeError:
        return None


def _prepared(p: str) -> bytes:
    """Пароль для Argon2 — NFC в UTF-8; негодный — `WeakPasswordError` с причиной."""
    if not p:
        raise WeakPasswordError(reason="empty")
    if len(p) > MAX_POINTS:
        raise WeakPasswordError(reason="long")
    n = normalize(p)
    if len(n) > MAX_CHARS:
        raise WeakPasswordError(reason="long")
    data = _encoded(n)
    if data is None:
        raise WeakPasswordError(reason="encoding")
    return data


def _verdict(h: str, data: bytes) -> bool | None:
    """Ответ Argon2: совпал ли пароль с хешем; хеш не разобран — `None`.

    Битый хеш библиотека отвергает тремя исключениями (проба T1, п. 2): `VerificationError`
    «Decoding failed», `UnicodeEncodeError` — хеш не в ASCII — и `InvalidHashError`; оба
    последних — `ValueError`. Несовпадение — `VerifyMismatchError`, подкласс `VerificationError`, —
    ловится раньше.
    """
    try:
        return HASHER.verify(h, data)
    except VerifyMismatchError:
        return False
    except (VerificationError, ValueError):
        return None


def hash_password(p: str) -> str:
    """Хеш Argon2id пароля в NFC (A130); пусто, длиннее 256 знаков, не кодируется — отказ."""
    return HASHER.hash(_prepared(p))


def verify_password(p: str, h: str | None, *, user_id: int | None = None) -> bool:
    """Сверка пароля в NFC с хешем — целиком (A130–A133, A135, A136).

    Пустой хеш и пароль, которого хеш бы не взял, — `False` без Argon2. Хеш чужого вида и битый
    хеш — `False` и запись ERROR с номером учётки `user_id`, без пароля и хеша (A132).
    """
    if not h:
        return False
    try:
        data = _prepared(p)
    except WeakPasswordError:
        return False
    if not h.startswith(PREFIX):
        _log.error("Хеш пароля чужого вида, а не argon2id", extra={"user_id": user_id})
        return False
    verdict = _verdict(h, data)
    if verdict is None:
        _log.error("Хеш пароля испорчен", extra={"user_id": user_id})
        return False
    return verdict


def needs_rehash(h: str) -> bool:
    """Нужен ли перехеш после удачной сверки (A141): чужой вид — да, свой — по параметрам.

    Библиотека сама отвечает «да» на `$argon2i$` тех же параметров, а на хеш не Argon2 бросает
    `InvalidHashError` (проба T1, п. 3): чужой вид узнаётся здесь по началу хеша.
    """
    return not h.startswith(PREFIX) or HASHER.check_needs_rehash(h)


async def hash_password_async(p: str) -> str:
    """`hash_password` в своём пуле `argon2-…`: цикл событий не стоит (A140)."""
    return await asyncio.get_running_loop().run_in_executor(_POOL, hash_password, p)


async def verify_password_async(p: str, h: str | None, *, user_id: int | None = None) -> bool:
    """`verify_password` в своём пуле `argon2-…`: цикл событий не стоит (A140)."""
    check = functools.partial(verify_password, p, h, user_id=user_id)
    return await asyncio.get_running_loop().run_in_executor(_POOL, check)
