"""Переходы версий наборов в базе (Ч2.2б): версия идёт только вперёд — черновик → активна → архив.

Ревизия 0005, после 0004. Написана руками 2026-11-30: alembic тело функции не видит и не сравнивает,
её держат тесты A402. Меняется только функция `check_set_frozen()` — события триггеров те же,
таблицы не трогаются. Вставку версии функция не судит: подписанный A321 Ч2.2 вставляет версии сразу
`active` и `archived` (проба шага 0 2026-11-30T12:34Z, decisions); функции наборов заводят только
черновики. Откат возвращает функцию `0004` дословно.

Соглашение: колонка, добавленная задним числом, получает NULL — «неизвестно», а не умолчание,
которое читается как измеренное значение. Номер — следующий по порядку; кто сливает вторым,
перенумеровывает свою ревизию.
"""

from __future__ import annotations

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None

#: Версия: черновик правится и удаляется, уходит только в активные; активная — только в архив, и
#: меняются при этом лишь статус и `archived_at`; архивная — конечная. Активная встроенного набора
#: в архив не уходит — свой отказ; прочие правки встроенного судят прежние правила Ч2.2. Набор и
#: строки состава — как в `0004`.
STEPS = """
CREATE OR REPLACE FUNCTION check_set_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'check_sets' THEN
        IF NEW.kind = OLD.kind AND NEW.name = OLD.name THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'вид и имя набора не меняются — нужное имя — копией'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
    ELSIF TG_TABLE_NAME = 'check_set_versions' THEN
        IF OLD.status = 'draft' THEN
            IF TG_OP = 'DELETE' OR NEW.status IN ('draft', 'active') THEN
                RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
            END IF;
            RAISE EXCEPTION USING MESSAGE = 'версия набора идёт только вперёд: '
                || 'черновик → активна → в архиве — правка идёт новым черновиком',
                ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
        END IF;
        IF TG_OP = 'UPDATE' AND (to_jsonb(NEW) - 'status' - 'archived_at')
                = (to_jsonb(OLD) - 'status' - 'archived_at') THEN
            IF NOT (OLD.status = 'active' AND NEW.status = 'archived') THEN
                RAISE EXCEPTION USING MESSAGE = 'версия набора идёт только вперёд: '
                    || 'черновик → активна → в архиве — правка идёт новым черновиком',
                    ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
            END IF;
            IF (SELECT kind FROM check_sets WHERE id = OLD.set_id) = 'all_checks' THEN
                RAISE EXCEPTION USING MESSAGE = 'встроенный набор не правится '
                    || 'и не уходит в архив — сделайте копию',
                    ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
            END IF;
            RETURN NEW;
        END IF;
    ELSE
        IF TG_OP <> 'INSERT' AND (SELECT status FROM check_set_versions WHERE id = OLD.version_id
                FOR SHARE) <> 'draft' THEN
            RAISE EXCEPTION 'опубликованная версия набора не меняется — правка идёт черновиком'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
        END IF;
        IF TG_OP <> 'DELETE' AND (SELECT status FROM check_set_versions WHERE id = NEW.version_id
                FOR SHARE) <> 'draft' THEN
            RAISE EXCEPTION 'опубликованная версия набора не меняется — правка идёт черновиком'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
        END IF;
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    RAISE EXCEPTION 'опубликованная версия набора не меняется — правка идёт черновиком'
        USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
END
$$
"""
#: Функция `0004` дословно — откат.
FROZEN_0004 = """
CREATE OR REPLACE FUNCTION check_set_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'check_sets' THEN
        IF NEW.kind = OLD.kind AND NEW.name = OLD.name THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'вид и имя набора не меняются — нужное имя — копией'
            USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
    ELSIF TG_TABLE_NAME = 'check_set_versions' THEN
        IF OLD.status = 'draft' THEN
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END IF;
        IF TG_OP = 'UPDATE' AND (to_jsonb(NEW) - 'status' - 'archived_at')
                = (to_jsonb(OLD) - 'status' - 'archived_at') THEN
            RETURN NEW;
        END IF;
    ELSE
        IF TG_OP <> 'INSERT' AND (SELECT status FROM check_set_versions WHERE id = OLD.version_id
                FOR SHARE) <> 'draft' THEN
            RAISE EXCEPTION 'опубликованная версия набора не меняется — правка идёт черновиком'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
        END IF;
        IF TG_OP <> 'DELETE' AND (SELECT status FROM check_set_versions WHERE id = NEW.version_id
                FOR SHARE) <> 'draft' THEN
            RAISE EXCEPTION 'опубликованная версия набора не меняется — правка идёт черновиком'
                USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
        END IF;
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    RAISE EXCEPTION 'опубликованная версия набора не меняется — правка идёт черновиком'
        USING ERRCODE = 'restrict_violation', CONSTRAINT = 'check_set_frozen';
END
$$
"""


def upgrade() -> None:
    """Функция переходов вместо функции `0004`; триггеры те же."""
    op.execute(STEPS)


def downgrade() -> None:
    """Функция `0004` дословно."""
    op.execute(FROZEN_0004)
