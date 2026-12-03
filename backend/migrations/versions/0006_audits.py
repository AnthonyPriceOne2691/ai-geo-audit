"""Таблица аудитов и частичный уникальный индекс «такого же» (Ч3.1).

Ревизия 0006, после 0005. Создана 2026-12-03 11:34:28.979930+00:00 командой
`alembic revision --autogenerate`; руками — только форма: помощник перечисления, как у `0004`, и
условие индекса одной строкой. Данные не трогаются. Откат снимает таблицу, с ней — её ограничения
и индекс: после первых аудитов на бою откат их теряет.

Соглашение: колонка, добавленная задним числом, получает NULL — «неизвестно», а не умолчание,
которое читается как измеренное значение. Номер — следующий по порядку; кто сливает вторым,
перенумеровывает свою ревизию.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None

#: Статусы «такого же» — `audits.models.ACTIVE` на день ревизии: ревизия код сервиса не импортирует.
ACTIVE_WHERE = "status IN ('queued', 'running', 'paused')"
STATUSES = ("queued", "running", "paused", "review", "done", "cancelled", "failed")


def _enum(*values: str, name: str) -> sa.Enum:
    """Перечисление, как его даёт `storage.models.enum_column`: строка 32 с проверкой."""
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def upgrade() -> None:
    """Таблица `audits` с ограничениями и индекс `uq_audits_active_target`."""
    op.create_table(
        "audits",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("domain", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
        sa.Column("mode", _enum("urgent", "economy", name="mode"), nullable=False),
        sa.Column("page_limit", sa.BigInteger(), server_default=sa.text("2000"), nullable=False),
        sa.Column("priority_pages", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column(
            "queries", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column(
            "competitors",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("check_set_version_id", sa.BigInteger(), nullable=False),
        sa.Column("reference_revision_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "status", _enum(*STATUSES, name="status"), server_default="queued", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("country ~ '^[A-Z]{2}$'", name=op.f("ck_audits_country")),
        sa.CheckConstraint("domain ~ '^[a-z0-9.-]{3,253}$'", name=op.f("ck_audits_domain")),
        sa.CheckConstraint("language ~ '^[a-z]{2}$'", name=op.f("ck_audits_language")),
        sa.CheckConstraint("cardinality(competitors) <= 5", name=op.f("ck_audits_competitors")),
        sa.CheckConstraint(
            "cardinality(priority_pages) >= 1 AND cardinality(priority_pages) <= 10",
            name=op.f("ck_audits_priority_pages"),
        ),
        sa.CheckConstraint("cardinality(queries) <= 100", name=op.f("ck_audits_queries")),
        sa.CheckConstraint(
            "page_limit = ANY (ARRAY[500, 2000, 10000])", name=op.f("ck_audits_page_limit")
        ),
        sa.ForeignKeyConstraint(
            ["check_set_version_id"],
            ["check_set_versions.id"],
            name=op.f("fk_audits_check_set_version_id_check_set_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reference_revision_id"],
            ["reference_revisions.id"],
            name=op.f("fk_audits_reference_revision_id_reference_revisions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audits")),
    )
    op.create_index(
        "uq_audits_active_target",
        "audits",
        ["domain", "language", "country"],
        unique=True,
        postgresql_where=sa.text(ACTIVE_WHERE),
    )


def downgrade() -> None:
    """Таблица уходит, с ней — её ограничения и индекс."""
    op.drop_table("audits")
