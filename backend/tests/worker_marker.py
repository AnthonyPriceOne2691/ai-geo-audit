"""Модуль-метка A507: и импорт, и вызов оставляют файл-метку — так видно, импортировал ли воркер
функцию или колбэк вне списка. Папка меток — переменная `AGA_TEST_MARKS` процесса воркера; в
процессе тестов её нет, и модуль там меток не оставляет.
"""

from __future__ import annotations

import os
from pathlib import Path

MARKS = "AGA_TEST_MARKS"


def _mark(kind: str) -> None:
    if folder := os.environ.get(MARKS):
        (Path(folder) / f"{kind}-{os.getpid()}").write_text(kind, encoding="utf-8")


_mark("import")


def touch(*args: object, **kwargs: object) -> None:
    """Вызов — метка `call`; годится и задачей, и колбэком rq любой подписи."""
    _mark("call")
