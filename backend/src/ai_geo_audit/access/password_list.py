"""Список частых и утёкших паролей пакета (A143, A144): `load()` — один вызов, кэш на процесс.

Файл — `access/data/common-passwords.txt.gz`: gzip, строки UTF-8 через `\\n`, шапка — строки с
`#`. Путь — через `importlib.resources` от этого модуля: так файл находится в колесе, в образе и в
раскладке `mutants/`. Кэш — переменной модуля по пути, а не `functools.cache`: тело функции под
декоратором mutmut 3.8.1 не портит. Не загрузился — громкий отказ `PasswordListError` с путём и
причиной, а не «годен любой»; строк списка в тексте отказа нет. Модуль под `python -m` не
запускается: сборка списка — `password_list_build`, и класс отказа живёт здесь, а не в модуле входа.
"""

from __future__ import annotations

import gzip
import zlib
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from ai_geo_audit.access.password_list_rules import HEADER

#: Файл списка — от каталога этого модуля.
FILE = "data/common-passwords.txt.gz"
#: Меньше строк данных — отказ (A144).
MIN_LINES = 3000
#: Фразы отказа по причинам, целиком (спека, «Обозначения»).
PHRASES = {
    "missing": "Файла списка паролей нет: {path}",
    "unpack": "Файл списка паролей не распаковывается: {path}",
    "short": "В списке паролей {count} строк, нужно не меньше 3000: {path}",
}

#: Загруженные списки по пути файла — на процесс; тесты сбрасывают его фикстурой.
_CACHE: dict[str, frozenset[str]] = {}


class PasswordListError(RuntimeError):
    """Список паролей не загрузился: причина `reason`, фраза с путём; строк списка в тексте нет."""

    def __init__(self, reason: str, **values: object) -> None:
        super().__init__(PHRASES[reason].format(**values))
        self.reason = reason


def load(path: Path | None = None) -> frozenset[str]:
    """Строки данных списка: файл пакета или `path`; второй вызов с тем же путём файл не читает.

    Нет файла, не распаковывается, меньше 3000 строк данных — `PasswordListError` (A144).
    """
    source: Path | Traversable = path if path is not None else resources.files() / FILE
    key = str(source)
    if key not in _CACHE:
        _CACHE[key] = _read(source)
    return _CACHE[key]


def _read(source: Path | Traversable) -> frozenset[str]:
    """Строки данных файла списка — без строк шапки; отказ — с путём и причиной."""
    try:
        packed = source.read_bytes()
    except FileNotFoundError:
        raise PasswordListError("missing", path=source) from None
    try:
        text = gzip.decompress(packed).decode()
    except (OSError, EOFError, zlib.error, UnicodeDecodeError):
        raise PasswordListError("unpack", path=source) from None
    lines = frozenset(line for line in text.split("\n") if line and not line.startswith(HEADER))
    if len(lines) < MIN_LINES:
        raise PasswordListError("short", path=source, count=len(lines))
    return lines
