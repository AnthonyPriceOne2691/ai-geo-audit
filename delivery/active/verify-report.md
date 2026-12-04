# Verify report — Ч3.2а «Воркер: процесс, остановка, здоровье»

**Date:** 2026-12-04
**Verifier:** agent:reviewer3-session
**asserts_reviewed_by:** deferred (reason=20 непривязанных утверждений дайджеста ниже — подпись владельца через список ведущей, L259)
**CI run:** ветка `ch3-02a-worker`.
- Точка 1 — `08de2c6`: слияние main `e1e5d19` поверх среза 1 `9991017`, выложен ведущей
  2026-12-04T10:37:33Z. Прогон 47317693137: 11 из 11, tests — 508 с, stack — 308 с. Шаги долей
  порч — 389, 327, 436 и 357 с.
- Точка 2 — `42f3f8f`. Прогон 47327038974: 11 из 11, tests — 703 с, stack — 347 с, gates — 80 с.
  Доли порч:
  - 1/4 (`startup_checks`, `service`) — 337 порч, убито 331, живы 6, 401 с;
  - 2/4 (`contract`, `stop`) — 14 из 14, 396 с;
  - 3/4 (`__main__`) — 10 из 10, 381 с;
  - 4/4 (`jobs`) — 19 из 19, 337 с.
- Точка 3 — `91aff18`, выложен 12:43:34Z. Прогон 47336918143: 11 из 11, tests — 534 с. Доли порч:
  - 1/4 (`startup_checks`, `jobs`) — 287 из 289, 406 с;
  - 2/4 (`contract`, `service`) — 71 из 73, 446 с;
  - 3/4 (`__main__`, `stop`) — 18 из 18, 377 с;
  - 4/4 (`health`) — 60 из 63, 416 с.

  Итого 436 из 443, живы 7.
- `79fdaf7` — только документы, выложен 12:56:13Z. Прогон 47338901419: 11 из 11, джоба tests —
  589 с, джобы долей — 458, 564, 541 и 491 с. Числа CI здесь — от ведущей.
- `e4df9ef` — тесты по чтению третьей, выложен 13:22:00Z. Прогон 47343055867: 11 из 11. Доли
  порч — 287 из 289 (419 с), 71 из 73 (537 с), 18 из 18 (375 с), 60 из 63 (412 с): счёт тот же,
  что на `91aff18`, — новые тесты стерегут то, чего операторы mutmut не трогают.
- `d7152d8` — тест гонки A502; выкладывается вместе с вершиной verify, прогон — один на ней.
- Вершина verify — после выкладки.

**Commit:**
- Вершина verify — этот отчёт поверх `d7152d8` (тест гонки A502), он — поверх `e4df9ef` (тесты
  по чтению третьей), тот — поверх `79fdaf7` (записи decisions о выживших порчах
  `startup_checks`).
- Код — `9991017` (срез 1), `42f3f8f` (срез 2) и `91aff18` (срез 3); после них — только тесты и
  документы.
- База диффа — merge-base `e1e5d19`.

Ч3.2а — первая из двух поставок Ч3.2 (разрез В1). Состав:
- договор очереди `queue/contract.py`;
- процесс `python -m ai_geo_audit.worker` — подкласс `rq.Worker` в `worker/service.py`;
- мягкая остановка — `worker/stop.py` и обработчики сигналов подкласса;
- список задач и колбэков — `worker/jobs.py`;
- срок задачи из договора;
- команда здоровья `python -m ai_geo_audit.worker.health`;
- правка подписанной A175 по слову владельца 2026-11-25T12:39:26Z;
- примеры A500–A508 и A23.

Подпись — слово владельца 2026-12-03T14:56:56Z: спека `4445918f1ca7`, план `b0dccde77e8d`.
Окно подписи необратимого — 2026-12-04T08:37:23Z, коммит `71b6564`.

Мера: точка 1 — 742 при пороге 870, точка 2 — 1667 при пороге 1988, точка 3 — 2091, тесты T4 —
2120. Порог сдачи — 2300, предел — 2500.

## Срезы и коммиты

Мера — `net_loc` гейта после коммита против merge-base, пути — как у гейта (без `delivery/` и
`scripts/lint/`). Время коммитов — UTC, 2026-12-04, если не сказано иначе.

| Срез | Что | Коммиты | Мера после |
|---|---|---|---|
| 0 | открытие: спека, план, decisions, STATUS (specify) | `7b8be1a` (2026-12-03T15:03:12Z) | 0 |
| 0 | подпись необратимого (окно ведущей, касание владельца) | `71b6564` (08:38:05Z) | 0 |
| 0 | фаза implement, tasks | `4c656b6` (08:44:25Z) | 0 |
| 0 | A122: строка `"{…}"` в списке исключений теста паролей в адресах | `d30a74a` (08:44:33Z) | 1 |
| 0 | слияние main `8e31009` (№65) | `9ae1ac8` (09:16:29Z) | 1 |
| 0 | итоги проб шага 0, опись путей текста (L57), A175 «было → станет» | `53f0800` (09:37:29Z) | 1 |
| 0 | правка подписанной A175 (ведущая), «Учётки-2» | `b567723`, `cea9bb2` (09:43:39Z, 09:45:05Z) | 1 |
| 0 | слияние main `b811be4` (№56, №70, №69 — шаг 0: пустые `worker/`, `queue/`, слои) | `1c9308e` (09:45:18Z) | 1 |
| 1 | A500, A501: договор, вход, сервис без остановки, A175 в `_address()` | `9991017` (10:18:13Z) | 742 |
| 1 | слияние main `e1e5d19` (№63, Ч3.1) — точка 1 | `08de2c6` (10:31:16Z) | 742 |
| 2 | A502–A505, A507, A508: остановка, список задач, срок | `42f3f8f` (11:21:16Z) | 1667 |
| 3 | A506: здоровье; выжившие порчи точки 2 в `service.py`; README | `91aff18` (12:41:26Z) | 2091 |
| 3 | выжившие порчи `startup_checks` доли 1/4 точки 2 — decisions | `79fdaf7` (12:54:19Z) | 2091 |
| T4 | дыры по чтению третьей и своя: крючки входа, каждый колбэк, 8 ч и 5 с числом — тесты | `e4df9ef` (13:19:02Z) | 2120 |
| T4 | гонка A502: SIGTERM, когда воркер ждёт задачу (`state=idle`) — тест | `d7152d8` (14:48:11Z) | 2136 |
| T4 | отчёт verify, eval-smoke, фаза verify, decisions | этот коммит | 2136 |

Файлов — 19 при пределе 50 (гейт: без `delivery/`, `scripts/lint/` и замков):
- код — 7: `queue/contract.py`, пять файлов `worker/` и `config/startup_checks.py`;
- `README.md`, `backend/pyproject.toml`;
- тесты — 10: пять новых файлов тестов поставки и оснастка `workertools.py`, `worker_jobs.py`,
  `worker_marker.py`; соседние `test_startup_checks.py` (A175) и `test_url_passwords.py` (A122).

`backend/uv.lock` и `scripts/lint/dead-code-allowed.json` (предел шага, члены договора) — вне
счёта гейта.

Красное до кода (L199): тесты каждого среза сначала зелёные на черновике кода, затем код убран.
Сценарии красного — `.drafts-3-2/red/red_slice{1,2,3}.py` (вне git):
- срез 1 — порчи 1–5 и сверх плана;
- срез 2 — порчи 6–16 и 23–25, сверх списка — 12б и 23б, порча помощника уборки;
- срез 3 — порчи 17–22, сверх списка — 19б и 19в, порча помощника для (6).

Все ожидаемые красные. Находка среза 3: порча 19 (снят общий срок) на молчащем «Redis» зелёная.
Причина — предел сокета redis-py 8.1, 5 с по умолчанию, обрывает и без общего срока. Срок от
вызова судит только «капля»: ответ каждой команде через 3 с (decisions, L83).

## Ревью рисковых мест

Приёмка — третья проверяющая. Ниже разбор исполнителя: по местам диффа — что может сломаться.

- **Безопасность — исполнение кода через очередь.** rq по умолчанию распаковывает pickle и
  импортирует функцию и колбэки задачи по именам из Redis. Защита:
  - сериализатор договора `SERIALIZER` (JSON) — и у очереди (`AuditQueue`), и у воркера
    (`serializer=SERIALIZER` в `build`);
  - класс задачи `AuditJob`: функция — только из `JOB_NAMES`, отказ `JobRefusedError` до импорта;
  - свойства `success_callback`, `failure_callback`, `stopped_callback` вне списка дают `None` и
    строку журнала и не бросают (т2[П]2);
  - очереди воркера создаются по имени с `queue_class=AuditQueue` и `job_class=AuditJob`.

  Поэтому и обслуживание rq в главном процессе (брошенная задача из `rq:wip:audits`) не
  импортирует колбэк из Redis — A507 (5). Порчи 12, 12б, 13, 14, 24 и 25 — красные (срез 2).
  Сейчас `JOB_NAMES` пуст: задач аудита ещё нет, список пополнит Ч3.3. Задачи тестов — в обвязке
  `worker_jobs.py`.
- **Безопасность — секрет в выводе.** Отказы и строки — без адреса и пароля:
  - отказ входа — «воркер: очередь не ответила — {problem}», где `problem` — только имя класса
    исключения из `check_queue` (порча 3 — красное);
  - `health.main` выходит одной из констант `NOT_REGISTERED`, `STALE`, `NO_QUEUE` (порча 22 —
    красное);
  - журнал — нашим форматом до `work()` (`setup_logging()`, порча 4 — A500);
  - импорт конфига — под `try` с `invalid_settings("worker", invalid)`: без `Traceback` и значений
    (порча 1 — A501 (1)).

  Правка A175: `_address()` в `config/startup_checks.py` отказывает паролю стенда разработки
  (`_read_by_both(dev.get_secret_value())`) в боевом режиме у worker и api. Тест —
  `test_a175_stand_queue_password_is_refused_in_prod`, порча x1 — сверх плана. Открытое — в
  «Известных пределах»: команды rq через pubsub, текст исключения в `exc_info` Redis.
- **Безопасность — сигналы.** `handle_warm_shutdown_request` передаёт SIGTERM процессу задачи
  (`os.kill(self.horse_pid, signal.SIGTERM)`, порча 6 — A503). Второй SIGTERM — только строка
  «воркер: остановка уже идёт» в `request_force_stop`: rq дал бы холодную остановку с убийством
  процесса задачи (порча 10 — A505 (1)). Второй SIGINT идёт к rq — холодная остановка, как у rq
  (порча 11 — A505 (2)). В процессе задачи `arm()` чистит флаг `_requested`: флаг рождается чистым
  в каждом форке (порча 8 — A504 (1)). SIGTERM там — флаг, SIGINT не действует (порчи 7 и 9).
- **Производительность — сроки и пределы.**
  - `RQ_SOCKET_TIMEOUT_SECONDS = WORKER_TTL_SECONDS` (60 с) — не меньше блокирующего ожидания
    задачи (45 с), иначе ожидание рвётся ошибкой сокета (порча 5 — A500).
  - `QUEUE_CHECK_SECONDS` — 5 с у `check_queue`, иначе вход ждёт срок сокета rq 55 с (порча 2 —
    A501 (4)). Повтор по таймауту (`retry_on_timeout`, порча x3) удвоил бы ожидание — красные
    тесты «одной попыткой, не позже 7 с». Без `socket_timeout=` (порча x5) предел — умолчание
    redis-py, тоже 5 с: её держит тест с подставленной константой 1 с. Сам предел 5 с — числом
    (`e4df9ef`, x11).
  - Общий срок команды здоровья держит поток-демон `probe.join(HEALTH_SECONDS)`, а не предел
    сокета. Порчи 19, 19б и 19в — красные «каплей».
  - Признак жизни не реже 60 с: `WORKER_TTL_SECONDS = 60` в простое и
    `JOB_MONITORING_INTERVAL_SECONDS = 30` под задачей. Это половина `FRESHNESS_SECONDS = 120` —
    страж A506 (7), порчи 17 и 18.
  - Нагрузка команды здоровья на Redis — `SMEMBERS` и `HGETALL` на регистрацию одной очереди (до
    трёх копий, Ч3.2б); риска нет.
  - `execute_job` ставит `job.timeout` в памяти до форка: лишних запросов к Redis нет.
  - Доли порч CI — шаги 377–446 с на точке 3 и 375–537 с на `e4df9ef` при стопе 1000.
- **Новый модуль.** `contract`, `service`, `stop`, `jobs`, `health`, `__main__` — новые пакеты
  `worker/` и `queue/`. Слои `api | worker` над `queue` в `backend/.importlinter` введены шагом 0
  (№69).
  - Состояние модуля одно: флаг `_requested` в `stop.py` (`threading.Event`), свой у каждого
    процесса задачи.
  - `procline` без действия: `setproctitle` на macOS роняет или вешает процесс задачи после форка
    (пробы 3б, 3в — decisions). В образе пакета нет.
  - `JOB_NAMES` и `LONGEST_STEP_SECONDS` — договор для Ч3.3 и шагов (В4). Предел шага — в
    `dead-code-allowed.json`.

## Исполнение рисковых путей

`runtime_paths` в STATUS — `backend/src/ai_geo_audit/worker/`. Сервиса воркера в стеке нет до
Ч3.2б: путь исполняют подпроцессы тестов на своём Redis и живой шаг ниже.

- `backend/src/ai_geo_audit/worker/` — прогнала `python -m ai_geo_audit.worker` живым шагом на
  копии вершины `e4df9ef` (`.drafts-3-2/gap/live_worker_step.py` вне git, свой Redis
  `127.0.0.1:6493`, нагрузка 4,6). Увидела:
  - команда здоровья до воркера — код 1, «воркер не зарегистрирован в очереди audits»;
  - регистрация — за 0,2 с, hostname этого хоста, очередь `audits`; здоровье при живом воркере —
    код 0, вывода нет;
  - задача не из списка через `audit_queue()` — `failed`, последняя строка `exc_info` —
    `JobRefusedError: задача не из списка: ai_geo_audit.worker.no_such_job`; воркер жив;
  - SIGTERM без задачи — код 0 за 0,1 с; после выхода регистраций 0, здоровье — код 1;
  - вывод воркера — 10 строк, все JSON, `ts` на `+0000`; пароля и адреса Redis нет. `Traceback`
    один — в сообщении записи `rq.worker` о сбое задачи: путь трассировки из decisions (проба 9).

  at=2026-12-04T14:18:33Z.
- Тесты подпроцессом — вход, остановки, срок задачи, брошенная задача и команда здоровья — в
  двойном прогоне на вершине (Behavior oracles).

## Shape oracles

На вершине verify — после коммита отчёта: гейт с `--require-ci`, обе стадии хуков, доктор, скан
A23. Перед передачей ведущей:
- На `91aff18` и `79fdaf7`: гейт — 0 ошибок, 0 предупреждений, мера 2091; хуки обеих стадий — код
  0; доктор — DEAD 0; скан — только строки автора коммитов (42 — число ведущей при выкладке
  `79fdaf7`).
- На `e4df9ef`, дерево вершины: документы verify отложены в сторону, STATUS — из коммита,
  2026-12-04T13:19:32Z–13:20:46Z, нагрузка до старта 7,80:
  - хуки коммита (`pre-commit run --all-files`) — 31 Passed, 1 Skipped (тексты контура: файлов
    нет); `--hook-stage pre-push` — 5 Passed;
  - гейт `--require-ci --diff-base main` — 0 ошибок, 0 предупреждений,
    `files=19 net_loc=2120 (+2126/-6)`;
  - доктор окружением джобы `gates` — AUTO 44 · WEAK 9 · ABSENT 0 · TOOL 3 · SKIP 14 · DEAD 0;
  - скан A23 (`scan_diff.py main`) — 45 совпадений, все — строки автора 15 коммитов (15 × 3); в
    3506 добавленных строках — 0.
- На `d7152d8` (тест гонки A502), дерево вершины так же, 2026-12-04T14:50:03Z–14:50:29Z, нагрузка
  7,6–8,4 (окно соседей):
  - хуки коммита — 31 Passed, 1 Skipped, код 0; `--hook-stage pre-push` — 5 Passed, код 0;
  - гейт `--require-ci --diff-base main` — 0 ошибок, 0 предупреждений,
    `files=19 net_loc=2136 (+2142/-6)`;
  - доктор окружением джобы `gates` — AUTO 44 · WEAK 9 · ABSENT 0 · TOOL 3 · SKIP 14 · DEAD 0;
  - скан A23 — 48 совпадений, все — строки автора 16 коммитов (16 × 3); в 3522 добавленных строках
    — 0. До коммита — тем же списком шаблонов по рабочему дереву и документам verify вне git — 0.

Числа вершины verify — своим прогоном после её коммита, в сообщении ведущей с её хешем: отчёт
не несёт чисел коммита, в котором лежит.

## Behavior oracles

- **Весь набор:** на черновике среза 3, том же коде, что `91aff18`, — 3670 из 3670, код 0
  (до 2026-12-04T12:39:11Z). Слияние `08de2c6` — 3637 из 3637. На `e4df9ef` весь набор локально
  не гоняла: машина занята очередью соседей; прогнаны 6 новых и правленых тестов — 6 из 6
  (13:16:14Z). Затем в окне — на дереве `e4df9ef` (документы verify отложены, в дереве только
  `.drafts-3-2/`) 3674 из 3674, код 0 (2026-12-04T14:39:59Z–14:44:37Z, нагрузка 3,2–3,3). Правка
  гонки A502 — только тест: на её вершине весь набор — джоба tests CI, сам тест — пробой ниже.
- **Дыры по чтению третьей** на `79fdaf7` и своя четвёртая — закрыты тестами `e4df9ef`
  (decisions):
  - снятие `guard_process()` из `main()` входа — `test_a500_entry_sets_logs_and_hooks_before_the_checks`;
  - сверка в `perform` у каждого колбэка —
    `test_a507_any_one_callback_outside_the_list_refuses_before_the_function[success|failure|stopped]`;
  - срок договора 8 ч числом — A508 (2);
  - предел проверки очереди 5 с числом — A501 (4).

  Красное — порчи x6–x11: только узлы ожидаемых тестов (`red_all.py --expected`, копия
  `e4df9ef`, 13:48:28Z–13:48:35Z) — 6 из 6 красные своей причиной:
  - x6 — в порядке входа нет «крючки» (`At index 1 diff: 'старт worker' != 'крючки'`);
  - x7–x9 — `DID NOT RAISE JobRefusedError`;
  - x10 — `assert 480 == (8 * 3600)`;
  - x11 — `assert 1 == 5`.
- **Тесты поставки дважды в одном процессе** (L187: так гоняет mutmut). Семь файлов с
  `--keep-duplicates`: `test_worker_entry.py`, `test_workertools.py`, `test_worker_stop.py`,
  `test_worker_jobs.py`, `test_worker_health.py`, `test_startup_checks.py`,
  `test_url_passwords.py`. На `e4df9ef` — 390 из 390 (195 × 2), код 0
  (2026-12-04T13:38:07Z–13:41:13Z, нагрузка 3,2–3,7). Длительности (`--durations=0`) за проход:
  `test_worker_jobs.py` — 30,2 с, `test_worker_health.py` — 25,4, `test_worker_stop.py` — 18,5,
  `test_worker_entry.py` — 17,0, прочие три — по 0,3–0,4 с. По ним откалиброван сценарий ручных
  порч.
- **Выжившие порчи CI:**
  - Точка 2, 6 порч — все названы и судимы (decisions, точка 2):
    - равнозначные — `request_force_stop__mutmut_5` и `__mutmut_6` (`signum`, `frame` → `None`:
      rq их не читает, `rq/worker/base.py:536–561`), `x__explicit__mutmut_16` и
      `x__address__mutmut_12` (`startup_checks.py` — код Ч1.3 и Ч1.2в);
    - закрыты тестами в процессе — `build__mutmut_14` (A500, подставленные числа сервиса) и
      `check_queue__mutmut_5` (A501, подставленная константа предела).

    Точка 3 сходится: живы 7 — 2 в доле 1/4 (`startup_checks`, записи `79fdaf7`), 2 в доле 2/4
    (`request_force_stop`, `service.py` не менялся) и 3 в `health.py`.
  - Три живых `health.py` — равнозначные (decisions): `x_registrations__mutmut_4`, `_8` и `_9`,
    первый аргумент `cast` в `registrations` (`typing.cast` его в работе не читает).
    - Имена — точечным прогоном `mutmut_named.py` на копии `e4df9ef`. Тесты — те, что зовут
      модуль в процессе, как CI (L175): 9 тестов в процессе и тест (6). 63 порчи, убито 60,
      живы 3 — счёт CI (2026-12-04T13:41:26Z–13:45:59Z, нагрузка до 6,5).
    - Широкий суд — весь `test_worker_health.py` без `-x`, подпроцессы на порче. Контроль — 12 из
      12; у каждой из трёх — 12 из 12, сверх контроля 0 (13:46:31Z–13:48:18Z).

    Все 7 живых CI точки 3 и `e4df9ef` названы и судимы: 4 — точка 2, записи `79fdaf7` и
    decisions; 3 — `health.py`.
- **Ручные порчи плана 1–25 и сверх** одним сценарием с номерами (L242) —
  `.drafts-3-2/red/red_all.py`: 40 порч кода (план 1–25, 12б, 19б, 19в, 23б; сверх — x1–x11) и 3
  порчи помощников тестов. Каждая — на свежей копии `src` вершины с `PYTHONPATH`, без байткода, суд
  без `-x`.
  - Файлы прогона порчи — файлы её ожидаемых тестов (решение ведущей 2026-12-04). Не упал
    ожидаемый — повтор широким набором: все файлы, что импортируют порченый модуль, без `-x`.
    Лишний красный — тест вне ожидаемых — разбирается по журналу порчи: ниже каждый поимённо.
  - Оценка по длительностям двойного прогона — около 23 мин одним окном (`--all`, страж 29 мин);
    файлы по импорту (`RED_BY_IMPORTS=1`) — около 50 мин.

  Итог на копии `e4df9ef` (2026-12-04T14:18:50Z–14:39:28Z, 1238 с, нагрузка до 7,9): прогнано 43
  из 43, контроль — 192 из 192 (6 файлов). Ожидаемые тесты красные своей причиной у всех 43. У 9 —
  лишние красные, каждый разобран по журналу порчи:
  - 02, 04 — тест порядка входа `e4df9ef`: нет «очередь» / «журналы»;
  - 06, 07 — A505 подпроцессом: без передачи SIGTERM задаче шаги `[1, 1, 1]` вместо `[1, 0, 0]`;
    с SIGTERM по умолчанию в процессе задачи нет «остановка уже идёт»;
  - 13, 23b — A507 и A508 подпроцессом: задача `failed` (pickle; исполнение без очереди);
  - x3 — тест предела-константы: 2,006 с > 2 при повторе;
  - x1 — артефакт сверки, не находка: ожидаемый A175 красный во всех четырёх вариантах
    параметров, а судья сценария сверяет имя без `[…]`;
  - 10 — лишний красный `test_a502_idle_worker_leaves_on_sigterm`, код -15. Порча тут ни при
    чём: гонка теста, закрыта в `d7152d8` (decisions). Порча 10 заново — на свежей копии
    `d7152d8` (14:52:18Z–14:52:37Z, 19 с): «КРАСНОЕ ВЕРНО», красные только два её теста A505 (1),
    лишних нет.
- **Гонка A502** (decisions) — проба на копии `d7152d8`, опрос регистрации раз в 1 мс, по 10
  запусков (2026-12-04T14:52:06Z–14:52:13Z, нагрузка 6,3–8,4):
  - SIGTERM сразу после регистрации — условие прежнего `ready()`: 10 из 10 дали -15, поля
    `state` в миг сигнала ещё нет;
  - SIGTERM после `state=idle` — условие `listening`: 0 из 10, все с кодом 0.

  `test_worker_stop.py` дважды в одном процессе на `d7152d8` — 22 из 22, код 0
  (14:52:41Z–14:53:20Z). Проба — `.drafts-3-2/gap/race_probe.py` вне git.
- **Доли порч по журналу CI** (шаг долей, tasks): точка 1 — 389/327/436/357 с, точка 2 —
  401/396/381/337 с, точка 3 — 406/446/377/416 с. Все ниже 1000 с: стопа не было. Формула плана
  для доли 1/4 на точке 1 (около 1014 с) завышала в 2,6 раза (decisions).

## Product oracles

`eval-smoke.md` — чем держится каждый пример A500–A508 и A23. Живой шаг — «Исполнение рисковых
путей».

## Spec coverage gaps

- A500–A508 — каждый пример держат тесты в процессе и подпроцессом (Сверка тестов с планом).
- A506 (5) «Redis молчит после соединения» — тест на молчащем сервере зелёный и без общего срока:
  обрывает предел сокета redis-py 5 с. Срок от вызова держит тест «капли» сверх строки примера
  (decisions).
- A509–A514 (воркер в стеке, сеть, копии) — Ч3.2б, вне поставки.

## Известные пределы

По спеке, «Чего защита не ловит»:
- шаг дольше срока остановки сервиса и шаг без `stop_requested()` на границе;
- SIGKILL, OOM, падение машины;
- задача, зависшая ниже своего срока;
- команды rq через pubsub (`shutdown`, `kill-horse`, `stop-job`) — держит их только пароль Redis;
- повторная постановка готовой задачи обслуживанием rq;
- SIGTERM в первые миллисекунды старта — после регистрации в `bootstrap()` rq
  (`rq/worker/base.py:958`), до его обработчиков сигналов (`:613`): действие по умолчанию, код -15
  в тестах; как это выглядит в стеке, зависит от его PID 1 — Ч3.2б. Задачи в этом окне ещё нет, а
  команда здоровья уже отвечает «ок»: регистрация с признаком жизни есть, обработчиков нет. Тест
  A502 ждёт `state=idle` (decisions).

Текст исключения задачи `exc_info` лежит в Redis — «Безопасность», п. 5 спеки; решение — в Ч3.3.
Переменная форк-безопасности macOS (Р53) — только разработка. Тесты, чувствительные ко времени
(A503, A505, A506 (6), A508 (3)), засчитываются при нагрузке ≤ 10.

## Дайджест утверждений

Дайджест — `scripts/lint/assert_digest.sh`, `BASE=e1e5d19` (merge-base), на `e4df9ef` и
`d7152d8` — числа и список те же: помощник гонки A502 утверждений не добавил:
- новых и изменённых утверждений — 159 (на `79fdaf7` — 156);
- с меткой примера спеки — 139, привязаны A500–A508;
- без ссылки на пример — 20, тот же список, что на `79fdaf7`.

Все 20 непривязанных — тесты сверх строк примеров:

```
-	assert len(redistools.PASSWORD) >= sc.MIN_DB_PASSWORD
-	assert found == [QUEUE_STAND]
-	assert str(refusal.value).splitlines()[1:] == [f"  REDIS_URL — {QUEUE_STAND.why}"]
-	assert piece not in str(refusal.value)
-	assert found, f"вызов не кончился за {limit} с"
-	assert called == []
-	assert found, f"вызов не кончился за {limit} с"
-	assert workertools.wait_registered(client, process, 10), workertools.output(logs)[-1500:]
-	assert workertools.wait_registered(client, process, 10), workertools.output(logs)[-1500:]
-	assert os.getpgid(child) == child != os.getpgid(worker.pid)
-	assert worker.returncode == -signal.SIGKILL
-	assert gone(child)
-	assert mine.wait(timeout=5) == harness.wait(timeout=5) == -signal.SIGKILL
-	assert foreign.poll() is None
-	assert sorted(taken) == sorted([mine.pid, harness.pid])
-	assert "DB_ECHO_SQL" not in env
-	assert (env["REDIS_URL"], env["KEYS_MASTER_KEY_FILE"]) == (QUEUE_URL, "/нет/ключа")
-	assert (env["APP_ENV"], env["LOG_FORMAT"], env["ENV_FILE"]) == ("dev", "json", os.devnull)
-	assert env[workertools.OWNER] == workertools.label()
-	assert fork_safety == ("YES" if sys.platform == "darwin" else None)
```

Откуда ожидания:
- **Первые четыре** — `test_a175_stand_queue_password_is_refused_in_prod`
  (`test_startup_checks.py`). A175 — пример «Учёток», не этой спеки; правка — по слову владельца
  2026-11-25T12:39:26Z, текст «было → станет» сверен сборкой ведущей (STATUS).
- **Пятое и седьмое** — рамка вызова в потоке `in_thread` (`test_worker_entry.py:70`,
  `test_worker_health.py:76`): вызов кончился за свой предел.
- **Шестое** — `test_worker_does_not_rename_its_process`: `procline` без действия, пробы 3б и 3в
  (decisions).
- **Восьмое и девятое** — `ready()` в `test_worker_stop.py` и `test_worker_jobs.py`: регистрация не
  позже 10 с, как в A500.
- **Последние одиннадцать** — тесты оснастки `test_workertools.py`: свой сеанс и снятие группы
  (L85), процессы задачи по номеру `pgrep -P`, снятие только своих по метке владельца, окружение
  воркера целиком — план T1 и decisions.

Подпись — владельцу через список ведущей (`deferred`, L259).

asserts_without_example: 20

## Сверка с ТЗ (п. 12)

`docs/TZ.md` не менялся с 2026-11-18 (изменён 2026-11-18T14:22:23Z, sha256 `1ed57b602b7f`;
сверено 2026-12-04). Строки ТЗ спеки («Сверка с ТЗ»):

| ТЗ | Требование | Сделано здесь | Дальше |
|---|---|---|---|
| ТЗ:66 | одновременно до трёх аудитов | в процессе задачи одна задача (rq) | копии — Ч3.2б; слоты и срочный первым — Ч3.3 |
| ТЗ:80, ТЗ:99 | аудит до 6 часов | срок задачи договора 8 ч (`JOB_TIMEOUT_SECONDS`), воркер снимает задачу только по её сроку (A508) | срок по объёму — Ч3.3 |
| ТЗ:212 | сбой посреди аудита — продолжение с места | остановка на границе шага, продолжение со следующего, каждый шаг ровно раз (A503) | продолжение по базе — Ч3.3; SIGKILL — Ч3.4 |
| ТЗ:352 | веха 1.1: очередь | исполнитель очереди, договор, остановка | Ч3.2б, Ч3.3 |
| ТЗ:492 | мониторинг ошибок | команда здоровья для сторожа (A506) | в стеке — Ч3.2б, тревоги — Ч3.4 |
| ТЗ:44 | LOGIC-10: стоп-лист | новые тексты — без стран и городов стоп-листа (скан A23); пакеты `rq`, `croniter`, `python-dateutil`, `tzdata` сверены на шаге 0 | — |

Меньше ТЗ не сделано. Сверх ТЗ — по подписи владельца 2026-12-03:
- мягкая остановка;
- здоровье по регистрации;
- договор очереди, сериализатор JSON и список задач с колбэками;
- второй SIGTERM;
- `worker_ttl` 60 с.

Сверх плана — по decisions:
- `procline` без действия;
- капля для общего срока;
- закрытие выживших порч тестами A500 и A501.

## Сверка тестов с планом (L197)

План, «Test / eval strategy», против файлов тестов на `e4df9ef`.

| Обещано планом | Тесты |
|---|---|
| в процессе: подкласс rq с подставными `os.kill` и `horse_pid` | `test_worker_stop.py`: `test_a503_warm_stop_passes_sigterm_to_the_task_process`, `test_a502_warm_stop_without_a_task_process_only_says_so`, `test_a505_second_sigterm_only_says_the_stop_is_under_way`, `test_a505_second_sigint_in_process_is_the_cold_stop_of_rq` |
| в процессе: флаг | `test_a504_task_process_sigterm_is_a_flag_and_sigint_does_nothing`, `test_a504_task_process_signals_are_the_stop_flag` |
| в процессе: список задач и колбэков (свойство вне списка — `None` и строка журнала) | `test_worker_jobs.py`: `test_a507_task_outside_the_list_is_refused_before_import`, `test_a507_callbacks_outside_the_list_are_none_and_a_log_line`, `test_a507_listed_task_and_callback_run_as_in_rq` |
| в процессе: договор очереди | `test_a500_worker_takes_the_contract_queue_in_json`, `test_a508_job_through_the_contract_carries_the_contract_term` (`test_worker_entry.py`), `test_a508_task_without_a_term_gets_the_contract_term_before_the_fork` (`test_worker_jobs.py`) |
| в процессе: разбор регистрации с подставленными часами | `test_worker_health.py`: `test_a506_fresh_worker_of_this_host_is_healthy`, `test_a506_no_worker_of_this_host_is_not_registered`, `test_a506_heartbeat_older_than_the_threshold_is_stale` |
| в процессе: страж боевых чисел | `test_a506_live_numbers_keep_the_heartbeat_within_half_the_threshold` |
| подпроцессом: вход | `test_a500_worker_registers_writes_json_and_lives`, `test_a501_bad_setting_refuses_in_words`, `test_a501_prod_without_queue_address_refuses_by_the_startup_check`, `test_a501_closed_queue_port_is_one_line`, `test_a501_silent_queue_is_cut_by_the_check_limit` |
| подпроцессом: остановки | `test_a502_idle_worker_leaves_on_sigterm`, `test_a503_a504_task_stops_at_a_step_boundary_and_continues_once`, `test_a504_signals_to_the_task_process_itself`, `test_a505_second_sigterm_is_not_a_cold_stop`, `test_a505_second_sigint_is_the_cold_stop_of_rq` |
| подпроцессом: срок задачи | `test_a508_long_task_runs_to_its_end_and_waiting_ones_are_untouched`, `test_a508_contract_term_holds_with_a_short_rq_default` |
| подпроцессом: брошенная задача на обслуживании | `test_a507_abandoned_job_callbacks_are_not_imported_on_maintenance`; A507 (1)–(4) — `test_a507_list_refuses_foreign_functions_data_and_callbacks` |
| подпроцессом: команда здоровья | `test_a506_command_answers_by_the_registration_of_this_host`, `test_a506_command_on_a_closed_port_and_a_silent_queue`, `test_a506_heartbeat_stays_fresh_under_a_long_task` |
| оснастка T1: свой сеанс, ожидание регистрации, снятие с меткой владельца, процессы задачи по номеру | `test_workertools.py`: `test_stop_takes_the_worker_and_its_task_process_in_its_own_group`, `test_sweep_takes_only_the_workers_of_this_owner`, `test_worker_env_is_whole_and_marked` |
| опись путей текста воркера (L57) — до кода, проба с секретом на каждый | пробы шага 0 — decisions (`53f0800`) |
| ручные порчи 1–25 | `red_all.py`: каждой порче — ожидаемые тесты по имени; прогон — Behavior oracles |

Сверх плана, в процессе:
- функции входа — `test_a500_run_listens_without_scheduler_and_says_so`,
  `test_a500_entry_runs_the_worker_on_the_config_queue`,
  `test_a500_entry_sets_logs_and_hooks_before_the_checks` (`e4df9ef`, дыра по чтению третьей),
  `test_a501_entry_in_prod_without_queue_address_names_it`,
  `test_a501_entry_refuses_when_the_queue_does_not_answer`;
- проверка очереди — `test_a501_queue_check_passes_a_live_queue`, `…_names_the_refused_connection`,
  `…_cuts_a_silent_queue_by_its_limit`, `…_limit_is_the_code_constant`;
- клиент rq — `test_a500_rq_client_socket_outlasts_the_blocking_wait`;
- числа сервиса — `test_a500_worker_numbers_come_from_the_service_at_build`;
- `procline` — `test_worker_does_not_rename_its_process`;
- каждый колбэк в `perform` — `test_a507_any_one_callback_outside_the_list_refuses_before_the_function`
  (`e4df9ef`, дыра по чтению третьей);
- проверка здоровья своим клиентом — `test_a506_check_reads_the_registry_of_the_contract_queue`,
  `…_says_the_queue_did_not_answer`, `…_cuts_a_silent_queue_by_the_total_term`,
  `…_cuts_a_dripping_queue_by_the_total_term`, `test_a506_command_checks_the_config_queue_for_this_host`.

Пропусков против плана нет.

## Пробы третьей проверяющей

<третья>

## Verdict

<третья>
