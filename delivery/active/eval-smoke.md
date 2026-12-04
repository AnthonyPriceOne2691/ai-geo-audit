# Eval smoke — Ч2.1в «Справочник v2: область „приоритетные страницы“ и формат 2»

Derived from spec acceptance. Run during verify. Числа прогонов — `verify-report.md`; здесь — чем
держится каждый пример. Тесты — настоящий Postgres 16 тестовой базы копии; в CI — джоба `tests`.

- [ ] A404 — `check` Ф2 с его манифестом, редакций нет: код 0, база не тронута
      (`test_reference_check.py`)
- [ ] A405 — «было — станет» против редакции из Ф2: смена области словами «выборка → приоритетные
      страницы» у каждой из двух строк (`test_reference_check.py`)
- [ ] A406 — отказы формата и области своими словами, по одной порче, без значений файла
      (`test_reference_file.py`)
- [ ] A407 — `upgrade head` с пустой схемы, сверка моделей с базой, откат на `0006` и снова
      `upgrade head`; четыре значения области в `pg_get_constraintdef` (тесты ревизий)
- [ ] A408 — сырые вставки: `priority` с долей принята, `everywhere` — `ck_reference_checks_scope`,
      `priority` без доли — `ck_reference_checks_share_scope` (`test_reference_models.py`)
- [ ] A409 — откат на `0006` при строке `priority` — отказ базы, голова `0007`, строки целы (тесты
      ревизий)
- [ ] A411 — `load Ф2` и `status` — редакция 1, строки `priority` с долей 30
      (`test_reference_load.py`)
- [ ] A412 — пул в одно соединение: после `load` тот же процесс и прежний предел ожидания
      (`test_reference_load.py`)
- [ ] A413 — условие индекса `uq_reference_revisions_active` у модели и в базе
      (`test_reference_models.py`)
- [ ] A303 после «было → станет» — манифест из пакета: формат 2, строк 58, две ветки хеша и даты
      (`test_reference_file.py`)
- [ ] A305 после «было → станет» — `format` 1 и доля у сайта — новыми словами
      (`test_reference_file.py`)
- [ ] A23 — скан по новым и изменённым файлам

Живой шаг — по образцу Ч2.1б: стенд compose, migrate `0007` под ролью миграций — `alembic current
= heads ['0007']`; в образе api в бою `load` — отказ «манифест не заполнен» до базы; сверх —
`APP_ENV=dev`, файл формата 2 с манифестом томом только для чтения и `--manifest`: `check`, `load
-` под ролью сервиса, `status`; вердикт — по stdout целиком, без `Traceback`.
