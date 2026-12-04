"""Список частых и утёкших паролей пакета (A143, A144): `load()` — один вызов, кэш на процесс.

Файл — `access/data/common-passwords.txt.gz`: gzip, строки UTF-8 через `\\n`, шапка — строки с
`#`. Путь — через `importlib.resources` от этого модуля: так файл находится в колесе, в образе и в
раскладке `mutants/`. Кэш — переменной модуля по пути, а не `functools.cache`: тело функции под
декоратором mutmut 3.8.1 не портит. Не загрузился — громкий отказ `PasswordListError` с путём и
причиной, а не «годен любой»; строк списка в тексте отказа нет. Модуль под `python -m` не
запускается: сборка списка — `password_list_build`, и класс отказа живёт здесь, а не в модуле входа.
"""

from __future__ import annotations

from pathlib import Path

#: Файл списка — от каталога этого модуля.
FILE = "data/common-passwords.txt.gz"
#: Загруженные списки по пути файла — на процесс; тесты сбрасывают его фикстурой.
_CACHE: dict[str, frozenset[str]] = {}


class PasswordListError(RuntimeError):
    """Заготовка красного коммита: фразы причин — в зелёном."""

    def __init__(self, reason: str, **values: object) -> None:
        super().__init__(reason, values)
        self.reason = reason


def load(path: Path | None = None) -> frozenset[str]:
    """Заготовка красного коммита: тело — в зелёном."""
    return _CACHE.get(str(path or FILE), frozenset())
