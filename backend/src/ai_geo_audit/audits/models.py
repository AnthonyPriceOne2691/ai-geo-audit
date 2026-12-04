"""Таблица аудитов (Ч3.1): параметры аудита, его редакция справочника и версия набора, статус.

Аудит рождается «в очереди»; смена статуса — Ч3.1б. «Такой же» держат незаконченные статусы
`ACTIVE` — кортеж (L251): частичный уникальный индекс `uq_audits_active_target` по домену, языку
и стране строится из него, и его текст не зависит от `PYTHONHASHSEED`. Все колонки NOT NULL: CHECK
с NULL проходит, а индекс NULL не сравнивает. Выражения проверок записаны так, как их печатает
Postgres (A236).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Final

from sqlalchemy import CheckConstraint, ForeignKey, Identity, Index, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from ai_geo_audit.reference.models import ReferenceRevision
from ai_geo_audit.sets.models import CheckSetVersion
from ai_geo_audit.storage.models import Base, enum_column


class AuditStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    REVIEW = "review"
    DONE = "done"
    CANCELLED = "cancelled"
    FAILED = "failed"


class AuditMode(StrEnum):
    URGENT = "urgent"
    ECONOMY = "economy"


#: Статусы, что держат «такой же»: незаконченные и обходящие сайт; `review` сайт не обходит.
ACTIVE: Final = (AuditStatus.QUEUED, AuditStatus.RUNNING, AuditStatus.PAUSED)
#: Статусы словами — одно место для исходов, экрана и отчёта.
WORDS: Final = {
    AuditStatus.QUEUED: "в очереди",
    AuditStatus.RUNNING: "в работе",
    AuditStatus.PAUSED: "на паузе",
    AuditStatus.REVIEW: "ждёт подтверждения",
    AuditStatus.DONE: "готов",
    AuditStatus.CANCELLED: "отменён",
    AuditStatus.FAILED: "остановлен сбоем",
}
#: Условие индекса «такого же» — из `ACTIVE`, по его порядку.
ACTIVE_WHERE: Final = "status IN ({})".format(", ".join(f"'{status}'" for status in ACTIVE))


class Audit(Base):
    """Аудит: номер — `id`; канон домена и путь страниц — выход Ч3.1а."""

    __tablename__ = "audits"
    __table_args__ = (
        CheckConstraint("domain ~ '^[a-z0-9.-]{3,253}$'", name="domain"),
        CheckConstraint("language ~ '^[a-z]{2}$'", name="language"),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country"),
        CheckConstraint("page_limit = ANY (ARRAY[500, 2000, 10000])", name="page_limit"),
        CheckConstraint(
            "cardinality(priority_pages) >= 1 AND cardinality(priority_pages) <= 10",
            name="priority_pages",
        ),
        CheckConstraint("cardinality(queries) <= 100", name="queries"),
        CheckConstraint("cardinality(competitors) <= 5", name="competitors"),
        Index(
            "uq_audits_active_target",
            "domain",
            "language",
            "country",
            unique=True,
            postgresql_where=text(ACTIVE_WHERE),
        ),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    domain: Mapped[str]
    language: Mapped[str]
    country: Mapped[str]
    mode: Mapped[AuditMode] = mapped_column(enum_column(AuditMode, name="mode"))
    page_limit: Mapped[int] = mapped_column(server_default=text("2000"))
    priority_pages: Mapped[list[str]] = mapped_column(ARRAY(Text))
    queries: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    competitors: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    check_set_version_id: Mapped[int] = mapped_column(
        ForeignKey(CheckSetVersion.id, ondelete="RESTRICT")
    )
    reference_revision_id: Mapped[int] = mapped_column(
        ForeignKey(ReferenceRevision.id, ondelete="RESTRICT")
    )
    status: Mapped[AuditStatus] = mapped_column(
        enum_column(AuditStatus, name="status"), server_default=AuditStatus.QUEUED
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
