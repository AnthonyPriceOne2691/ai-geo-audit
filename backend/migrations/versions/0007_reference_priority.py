"""Область «приоритетные страницы» в проверке `ck_reference_checks_scope` (Ч2.1в).

Ревизия 0007, после 0006. Создана 2026-12-04 руками: alembic проверки CHECK не сравнивает, и
`--autogenerate` её не видит — расхождение ловит сверка перечислений (A16). Проверка области —
четыре значения в порядке перечня `reference.models.Scope`. Строки не трогаются: `ALTER TABLE` —
не `UPDATE`, триггер неизменности `0003` не срабатывает. Откат — снова три значения: есть строка
`priority` — отказ базы на проверке, прогон — одна транзакция, строки целы (A409).

Номер — следующий по порядку; кто сливает вторым, перенумеровывает свою ревизию.
"""

from __future__ import annotations

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None

#: Области — `reference.models.Scope` на день ревизии: ревизия код сервиса не импортирует.
BEFORE = ("site", "pages", "sample")
AFTER = (*BEFORE, "priority")


def _scope(values: tuple[str, ...]) -> None:
    """Проверка области — заново одним `ALTER TABLE`: снять и поставить с теми же именем и видом,
    что даёт `enum_column`."""
    allowed = ", ".join(f"'{value}'" for value in values)
    op.execute(
        "ALTER TABLE reference_checks DROP CONSTRAINT ck_reference_checks_scope,"
        f" ADD CONSTRAINT ck_reference_checks_scope CHECK (scope IN ({allowed}))"
    )


def upgrade() -> None:
    """Четыре значения области."""
    _scope(AFTER)


def downgrade() -> None:
    """Три значения области; строка `priority` в базе — отказ проверки, откат не идёт."""
    _scope(BEFORE)
