"""Класс задачи воркера: функция и колбэки — только из списка (A507; т[П]2, т2[П]2).

rq по умолчанию импортирует функцию и колбэки задачи по именам из Redis (`rq/job.py:515–567`): кто
пишет в Redis, исполняет код в воркере. Свойства колбэков зовут и пути главного процесса —
обслуживание реестров и колбэк остановки, а исключение там не ловится (выход воркера): колбэк вне
списка — «колбэка нет» и строка журнала. Отказ задаче — в процессе задачи до функции, и колбэки
сверяются раньше функции (A507 (4)).
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from rq.job import Job

from ai_geo_audit.queue.contract import JOB_NAMES

log = logging.getLogger("ai_geo_audit.worker")


class JobRefusedError(Exception):
    """Отказ задаче до функции: текст — причина сбоя задачи в rq."""


class AuditJob(Job):
    """Задача воркера: имена функции и колбэков — только из `allowed`; импорт — только их."""

    allowed: ClassVar[frozenset[str]] = JOB_NAMES

    def _unlisted(self, name: str | None) -> bool:
        """Имя задано и его нет в списке."""
        return bool(name) and name not in self.allowed

    def _callback(self, name: str | None, attr: str) -> Any:
        """Колбэк по имени — только из списка; вне списка — «колбэка нет» и строка журнала. Логика —
        здесь, а не в свойствах: декорированное mutmut не портит."""
        if self._unlisted(name):
            log.warning("колбэк не из списка: %s", name)
            return None
        return getattr(super(), attr)

    @property
    def success_callback(self) -> Any:
        return self._callback(self._success_callback_name, "success_callback")

    @property
    def failure_callback(self) -> Any:
        return self._callback(self._failure_callback_name, "failure_callback")

    @property
    def stopped_callback(self) -> Any:
        return self._callback(self._stopped_callback_name, "stopped_callback")

    def perform(self) -> Any:
        """В процессе задачи до функции: колбэки, затем функция — только из списка."""
        callbacks = (
            self._success_callback_name,
            self._failure_callback_name,
            self._stopped_callback_name,
        )
        for name in callbacks:
            if self._unlisted(name):
                raise JobRefusedError(f"колбэк не из списка: {name}")
        if self.func_name not in self.allowed:
            raise JobRefusedError(f"задача не из списка: {self.func_name}")
        return super().perform()
