# Active delivery status

- **slug:** ch1-07a1-passwords
- **stack:** delivery@2.30, cqg@3.30, okf@absent
- **stack-selftest:** external (тексты канона в корне рабочей копии, вне git; ревизия 212443d)
- **class:** L
  <!-- Класс по работе (§2.2, L35): новый модуль — ядро доступа `access`, первый его код, — и
       новый пакет `argon2-cffi` с нативной частью; подписываются спека и план. Чтение черновиков
       к показу — вторая проверяющая; приёмку назначает ведущая. -->
- **kind:** feature
- **repro_test:** n/a reason=не bugfix
- **diagnosis:** n/a reason=не bugfix
- **phase:** specify
  <!-- Ч1.7а разрезана до кода на две поставки (решение ведущей 2026-12-02): эта — первой, Ч1.7а2
       «Пароли: список частых и утёкших» — веткой от main после её слияния, со своим окном. Спека и
       план — побайтно версия к показу: спека `8a1e03a0af4f`, план `11467a74ddad`. Подпись
       владельца 2026-12-03 — под Ч1.7а1, Ч1.7а2 и Ч1.7б; подпись и окно необратимого вносит
       ведущая своим коммитом, код — после него. Ветка — от main `ee88fd6` (№60: пустой пакет
       `access`, шаг 0). `docs/TZ.md` в день открытия не менялся с 2026-11-18. -->
- **builder:** agent:front-session
- **verifier:** agent:reviewer2-session
- **human_ok_spec:** deferred (reason=подпись владельца 2026-12-03 под спекой `8a1e03a0af4f`; вносит ведущая)
- **human_ok_plan:** deferred (reason=подпись владельца 2026-12-03 под планом `11467a74ddad`; вносит ведущая)
- **new_dependency:** argon2-cffi==25.1.0 (+argon2-cffi-bindings 26.1.0; cffi 2.1.1 и pycparser 3.12 — уже в замке) reason=хеш пароля Argon2id (Б3) by=human:owner at=2026-11-19T10:40Z
  <!-- Строка — побайтно из плана («Stack / boundaries»); с первого коммита документов (L93, L190):
       без `by=human:` тест A104 красит полный набор. Слово на `argon2-cffi` покрывает его
       зависимости — слово владельца 2026-11-19T10:40Z. -->
- **shape-oracles:** cqg-deployed
- **behavior-oracles:** tests-present — pytest без базы: хеш Argon2id и сверка, NFC перед хешем, отказ `long` выше 256 знаков, асинхронные обёртки на пуле потоков `argon2-` (A130–A133, A135, A136, A140, A141); сканер A23 по файлам
- **artifact_oracle:** `scripts/stack_oracle.py` — стек поднимается с `argon2-cffi` в образе, api healthy; путей исполнения у поставки нет: функции `access/passwords.py` зовут тесты, потом пропуск Ч1.7б и учётки Ч1.8
- **ci-oracles:** deployed
- **worktree:** .claude/worktrees/smoke-run
  <!-- Копия полосы фронта (`smoke-run`); ветка `ch1-07a1-passwords` — от main `ee88fd6`. Тестовая
       база копии — по хешу пути копии на 5462: тестам поставки база не нужна, весь набор её
       берёт. -->
- **parallel_sessions:** manual-deploy
- **hooks:** not-deployed
- **blockers:** none
- **waivers:** none
- **runtime_paths:** none reason=функции без входа: хеш и сверку зовут тесты, потом пропуск Ч1.7б и учётки Ч1.8
- **irreversible_surfaces:** публикация репозитория (публичный GitHub — создание и push), выкат на общий сервер, любая трата на платных сервисах, выпуск отчёта клиенту
  <!-- Строка — как в `delivery/CONSTITUTION.md`. Подпись объявления — окном
       `scripts/sign_irreversible.sh` по поставке: запускает ведущая, касается владелец.
       Необратимого в поставке нет: ревизии и данных нет. -->
- **model_surface:** n/a reason=модель продукт не вызывает; поверхность объявляется с первым вызовом модели — волна В3 (§14)
- **rule_enforcers:** n/a reason=model_surface не объявлена
- **canon_drift_waiver:** no
- **baseline_growth_waiver:** no
- **observability:** 1
- **observe_signal:** первый прогон CI на main после слияния Ч1.7а1 (`quality`): `tests` — набор не меньше числа на вершине сдачи, A130–A133, A135, A136, A140, A141 зелёные; доля порч `access/passwords.py` — по журналу CI, не выше 1000 с; `stack` — образ с `argon2-cffi` собирается
- **observe_until:** неделя прогонов CI на main после Ч1.7а1 — дата при сдаче
- **circuit_breakers:** max_loc_diff=2500 max_files_touched=50
  <!-- Предел 2500 строк вместе с тестами и 50 файлов, порог предупреждения до сдачи 2300 — слово
       владельца 2026-11-19T14:26Z и 14:36Z. Точка одна — сдача, 2300: срез один (решение ведущей
       2026-12-02); прогноз ≈ 1050 с поправками, с фактором 1,32 — ≈ 1270. -->
