# Verify report — Ч1.7а1 «Пароли: хеш и сверка»

**Date:** 2026-12-03
**Verifier:** agent:reviewer2-session — приёмка на этой вершине; вердикт на `82e0748` (11:56:25Z) — не
READY: [П1] потолок параметров хеша, [М1] строка у хешера; обе правки — `3b415bb`
**asserts_reviewed_by:** deferred (reason=подпись владельца под 61 утверждением без примера — на публикации, через ведущую)
<!-- Дайджест против `ee88fd6`: 106 новых и изменённых утверждений, без примера спеки — 61; список
     «файл:строка — что утверждает» — в разделе «Дайджест утверждений». Поле — одной строкой:
     гейт поставки берёт значение до конца строки. -->
**CI run:** ветка `ch1-07a1-passwords` — 47084806283 на `7f6f9a8`: доля порч 1/4 красная, гейт не
просудил ничего (`NoFreeDatabaseError`; причина — зависание пула после `fork`, decisions), шаг
тестов 611 с, 2998 тестов; 47097433042 на `82e0748` (выложен ведущей 2026-12-03T11:35:37Z) — 11
из 11, доля порч 1/4 — 302 с: пул после `fork` держит; вершина verify — номер и итог прогона — от
ведущей после выкладки
**Commit:** код и тесты — `3b415bb` (поверх `82e0748`); отчёт, фаза verify и задачи — коммитом после
него, только документы; база диффа — main `ee88fd6`

Состав Ч1.7а1 — первая часть разреза Ч1.7а (решение ведущей 2026-12-02): хеш Argon2id с явными
параметрами, NFC, верх длины 256 знаков, сверка целиком, отказ `WeakPasswordError` с причиной,
журнал ERROR у хеша чужого вида и битого, асинхронные обёртки в своём пуле `argon2-…`, перехеш
`needs_rehash`; примеры A130–A133, A135, A136, A140, A141 и A23. Подпись владельца
2026-12-03 ≈09:24Z: спека `8a1e03a0af4f`, план `11467a74ddad`; коммит подписи и окно необратимого —
ведущей, `8a65a0c`. Мера: точка одна — сдача, 2300; предел — 2500.

## Срезы и коммиты

Мера — `net_loc` гейта (breakers `delivery_check`) после коммита против main `ee88fd6`; пути — как у
гейта, без `delivery/` и `uv.lock`. Время коммитов — UTC.

| Срез | Что | Коммиты | Мера после |
|---|---|---|---|
| 0 | открытие: спека, план, decisions, STATUS (specify) | `99e3dce` (09:37:31Z) | 0 |
| 0 | подпись владельца и окно необратимого (ведущая) | `8a65a0c` (09:45:37Z) | 0 |
| 1 | A130–A133, A135, A136, A140, A141: тесты (красный) → код | `aaba9bb` → `5bab112` | 449 → 538 |
| 1 | строка `new_dependency` в STATUS — имя пакета первым словом (pre-push на `5bab112` красный) | `7f6f9a8` | 538 |
| 1 (T2a) | после CI 47084806283 и находок второй: форма хеша до Argon2, тесты второй, пул после `fork`, снятие меток мёртвых сессий Redis (решение ведущей 2026-12-03) | `82e0748` (11:30:00Z) | 782 |
| 1 (T2b) | после вердикта второй на `82e0748`: потолок параметров хеша [П1], строка у хешера [М1], номера примеров только по строкам спеки (решения ведущей 2026-12-03) | `3b415bb` (12:25:47Z) | 923 |
| verify (T3) | отчёт, фаза verify, задачи — только документы | этот коммит | 923 |

Файлов — 7 при пределе 50 (без `delivery/`): `access/passwords.py`, `test_access_passwords.py`,
`redistools.py`, `test_redistools.py`, README, `backend/.importlinter`, `backend/pyproject.toml`.
Мера 923 (код 192, тесты 705, README и конфиги 26) — ниже 1000, о которых ведущая просила сказать до
коммита, и ниже точки сдачи 2300.

## Shape oracles

На `3b415bb`, своими прогонами:
- хуки, обе стадии, `--all-files`: pre-commit — Passed 31, Skipped 1, Failed 0; pre-push — Passed 5,
  Failed 0; `ruff` и `mypy` по изменённым файлам — чисто;
- доктор контура окружением джобы `gates` — AUTO 44 · WEAK 9 · ABSENT 0 · TOOL 3 · SKIP 14 · DEAD 0
  (как на `82e0748`);
- `delivery_check.py --require-spec` и `--require-ci`, база `ee88fd6` — в фазе implement 0 ошибок,
  0 предупреждений; в фазе verify с этим отчётом в дереве — 0 ошибок, 1 предупреждение:
  `asserts_reviewed_by` deferred, долг до сдачи; breakers — файлов 7, `net_loc` 923 (+931/−8);
- скан слов и поясов правила LOGIC-10 по ветке (`scan_diff.py`, A23) — совпадений 21: 7 коммитов ×
  3 строки адреса автора, известные ложные; в файлах и сообщениях — 0. На коммите отчёта — гейт
  поставки и скан заново, числа — ведущей.

## Behavior oracles

**[П1] — потолок параметров хеша из строки.** `_well_formed` пускает в Argon2 хеш своей формы, только
если `m` не выше 65536 КиБ, `t` — 3, `p` — 4 (постоянные `MAX_MEMORY_COST`, `MAX_TIME_COST`,
`MAX_PARALLELISM`); выше — битый: `False` и запись ERROR до Argon2. Проба второй на `82e0748` и
причина — decisions. Тесты без номера на оба края: выше потолка — `m=131072`, `t=4`, `p=8` (проба
второй) и на единицу выше, `m=65537`, `p=5`; слабее — `t=2`, `m=32768`, `p=2`, настоящим Argon2.
Красный: тесты потолка на коде `82e0748` (`src` из `git archive`, `PYTHONPATH`) — выше потолка 5 из
5 красные; слабее — 3 из 3 зелёные: они держат порчу `<=` → `==` (M39–M41), а не дыру. [М1] —
строка у `HASHER`: длину соли и хеша — только с миграцией, параметры вверх — только вместе с
потолком.

**Гейт порч, локально** (доля 1/4 — в ней `passwords.py`, 2 потока, `BUDGET_SEC=1800`; свои
Postgres и Redis на 127.0.0.1):

| Прогон | Порч | Итог гейта | Сроков | Без сноса копии |
|---|---|---|---|---|
| до правки пула, `7f6f9a8` | 94 | «убито 74 из 75 (98%)» | 19 — вне счёта | 19 |
| после правки пула, `82e0748` | 113 | «убито 112 из 113 (99%)» | 0 | 0 |
| вершина verify, `3b415bb` | 119 | «убито 118 из 119 (99%)» | 0 | 0 |

19 сроков на `7f6f9a8`: `verify_password_async` 8, `hash_password_async` 4, `_prepared` 4,
`_encoded` 1, `_verdict` 1, `verify_password` 1 — дети mutmut висели на пуле, оставленном
статистикой (проба `repro_fork_pool.py`; decisions). На `3b415bb` порч на 6 больше, чем на
`82e0748`: из функций модуля менялась только `_well_formed` — у неё 12 порч, все убиты; у
`WeakPasswordError.__init__` — 2, обе убиты (L129). Выжила одна — `x__encoded__mutmut_3`,
равнозначная (ниже). Самопроверка гейта — 10 убитых перепрогнаны последовательно, живых нет. Гейт —
12:31:10Z–12:34:21Z, порча — не дольше 1,9 с. Постоянные потолка — уровня модуля, mutmut их не
портит: сдвиг потолка держат ручные порчи M42–M44.

**Равнозначные — заново на `3b415bb`** (L77, L155; `probe_equiv.py`, код вершины):
- `x__encoded__mutmut_3` (`n.encode("utf-8")` → `n.encode("UTF-8")`, ручная ME1): кодек один
  (`codecs.lookup`); образцов 131 082 — образцы теста и все кодовые точки плоскостей 0–1, с
  исключением 2051 (суррогаты), — расхождений в байтах и исключениях 0;
- M23 «явные параметры убраны»: `PasswordHasher()` `argon2-cffi` 25.1.0 — те же шесть параметров,
  что у `HASHER` (`t=3`, `m=65536`, `p=4`, хеш 32, соль 16, `argon2id`), расхождений 0; хеш каждого
  сверяется другим, головы хешей равны.

**Ручные порчи** (сценарии `manual_mutants_all.py` и `manual_mutants_ab.py` в scratchpad копии; копия
`src` под `PYTHONPATH`, без байткода, путь модуля печатается до прогона; `redistools.py` — правка на
месте с возвратом и сверкой суммы; все красные тесты каждой порчи, без `-x`): порч 60 — убиты 58,
живы 2: M23 и ME1, обе равнозначны пробой выше. Сценарий M — 12:36:55Z–12:39:49Z; фрагменты «было»
у M30 и M31 писались под однострочный `return` до потолка, и сценарий отказал на M30 («фрагмент
встречается 0 раз»), не пропустив её; фрагменты поправлены под вершину, сухая сверка — 44 порчи из
44 встречаются ровно раз и компилируются, M30–M44 — заново, 12:41:13Z–12:41:54Z. Сценарий А и Б —
убиты 15 из 16, жива ME1; сумма `redistools.py` после прогона равна вершине. Порча «пул из одного
потока» (MA8) краснеет на тесте без номера с `== 2`.

**Тесты и порчи против плана** (L197, L242): у каждого пункта «Test / eval strategy» плана есть
порча. У пункта плана краснеет тест под номером, который назвал план, — у всех, кроме двух
(decisions):
- M4 «битый хеш бросает исключение — A132»: краснеют соседи строки A132 без номера — `H` с «!» и с
  «ж» последним знаком (`test_verify_other_forms`, `test_broken_record`). `B` после сверки формы до
  Argon2 не доходит, и тест A132 эту ветвь не исполняет; соседи — без номера по правилу меток.
- M8 «чужой вид у `needs_rehash` не узнаётся — A141, `$argon2i$`»: краснеет сосед A141 bcrypt без
  номера — `$argon2i$` библиотека узнаёт сама (проба T1 п. 3).

Номер теста в таблице — первый номер примера в его докстринге, как метит дайджест.

| Порча | Что испорчено | Пункт плана | Краснеет — под номером | Краснеет — без номера |
|---|---|---|---|---|
| M1 | t=2 | `t=2` или соль 8 байт — A130, начало и хвост хеша; A141 | `test_hash_form` (A130), `test_needs_rehash` (A141) | `test_hash_answer_form`, `test_params_above_ceiling[t=4]` |
| M2 | соль 8 байт | `t=2` или соль 8 байт — A130, начало и хвост хеша; A141 | `test_hash_form` (A130) | `test_broken_record[S8]`, `test_five_verify_at_once`, `test_form_before_argon2`, `test_params_below_ceiling[m=32768]`, `test_params_below_ceiling[p=2]`, `test_params_below_ceiling[t=2]`, `test_verify_other_forms[S8]` |
| M3 | сверка вида `$argon2id$` убрана | сверка вида `$argon2id$` убрана — A132, строка `$argon2i$` | `test_verify_foreign[argon2i]` (A132) | `test_foreign_record[argon2i]`, `test_foreign_record[bcrypt]` |
| M4 | битый хеш бросает исключение | битый хеш бросает исключение — A132 | — | `test_broken_record[H-not-ascii]`, `test_broken_record[H-not-b64]`, `test_verify_other_forms[H-not-ascii]`, `test_verify_other_forms[H-not-b64]` |
| M5 | ERROR без `user_id` | ERROR без `user_id` — A132 | `test_verify_broken` (A132) | `test_async_user_id`, `test_verify_other_forms[H-5]`, `test_verify_other_forms[H-not-ascii]`, `test_verify_other_forms[H-not-b64]`, `test_verify_other_forms[H28]`, `test_verify_other_forms[S8]` |
| M6 | пустое у хеша пропускается | пустое у хеша и сверки пропускается — A131 | `test_hash_empty` (A131) | — |
| M7 | нет хеша у сверки не отсекается | пустое у хеша и сверки пропускается — A131 | `test_verify_empty` (A131) | `test_no_error_record[empty-hash]`, `test_no_error_record[no-hash]` |
| M8 | чужой вид у `needs_rehash` не узнаётся | чужой вид у `needs_rehash` не узнаётся — A141, `$argon2i$` | — | `test_needs_rehash_bcrypt` |
| M9 | NFC убран | NFC убран из сверки — A133, «й» с краткой | `test_nfc_breve` (A133), `test_points_1024` (A135) | — |
| M10 | NFC заменён на NFKC | NFC заменён на NFKC — A133, лигатура | `test_nfc_ligature` (A133) | — |
| M11 | пароль обрезан до 72 байт | пароль обрезан до 72 байт — A135 | `test_whole` (A135) | — |
| M12 | верх длины после NFC не сверяется | верх длины не сверяется — A135, «Argon2 не вызван»; `long` у хеша убран — A135 | `test_hash_257` (A135), `test_verify_257` (A135) | — |
| M13 | граница 256 сдвинута: `>` на `>=` | граница 256 сдвинута — A135, `К256` | `test_k256` (A135), `test_points_1024` (A135) | — |
| M14 | граница до NFC сдвинута: `>` на `>=` | граница до NFC сдвинута на единицу — A135, «1024 точки» | `test_points_1024` (A135) | `test_points_1025` |
| M15 | граница до NFC — 1025 | сверх плана — та же граница в другую сторону, 1025 точек | — | `test_points_1025` |
| M16 | кодирование без перехвата | кодирование без перехвата — A136, хеш и сверка | `test_hash_surrogate` (A136), `test_verify_surrogate` (A136) | `test_no_error_record[surrogate]`, `test_surrogate_no_chain` |
| M17 | отказ `encoding` из блока `except` — кодек в цепочке | сверх плана — отказ без исключения кодека в цепочке | — | `test_surrogate_no_chain` |
| M18 | хеш без пула | хеш без пула — A140, тики | `test_five_at_once` (A140), `test_hash_async_ticks` (A140) | `test_pool_after_fork`, `test_pool_renewed` |
| M19 | сверка без пула | сверка без пула — A140, `verify_password_async` | `test_verify_async_ticks` (A140) | `test_five_verify_at_once` |
| M20 | семафор в `to_thread` вместо пула | семафор в `to_thread` вместо пула — A140, имя потока | `test_five_at_once` (A140) | `test_pool_after_fork`, `test_pool_renewed` |
| M21 | приставка без дефиса | приставка без дефиса — A140, имя потока | `test_five_at_once` (A140) | `test_five_verify_at_once`, `test_pool_after_fork`, `test_pool_renewed` |
| M22 | пул больше двух потоков | пул больше двух потоков — A140, пять разом | `test_five_at_once` (A140) | `test_five_verify_at_once`, `test_pool_renewed` |
| M23 | явные параметры убраны — по пробе равнозначна | явные параметры убраны — равнозначна, проба `PasswordHasher()` на вершине | жива — равнозначна | — |
| M24 | битый хеш — только `VerificationError` | сверх плана — ветвь перехвата `_verdict` (decisions) | — | `test_broken_record[H-not-ascii]`, `test_verify_other_forms[H-not-ascii]` |
| M25 | битый хеш — только `ValueError` | сверх плана — ветвь перехвата `_verdict` (decisions) | — | `test_broken_record[H-not-b64]`, `test_verify_other_forms[H-not-b64]` |
| M26 | запись ERROR с `exc_info` | сверх плана — запись без трассы | — | `test_broken_record[B]`, `test_broken_record[H-5]`, `test_broken_record[H-not-ascii]`, `test_broken_record[H-not-b64]`, `test_broken_record[H28]`, `test_broken_record[S8]` |
| M27 | фраза отказа — код причины | сверх плана — фразы отказа A131, A135, A136 | `test_hash_257` (A135), `test_hash_empty` (A131), `test_hash_surrogate` (A136) | — |
| M28 | `user_id` не доходит через пул | сверх плана — `user_id` через пул | — | `test_async_user_id` |
| M29 | сверка формы убрана | сверх плана — сверка формы до Argon2 | — | `test_broken_record[H28]`, `test_broken_record[S8]`, `test_form_before_argon2`, `test_params_above_ceiling[m=131072]`, `test_params_above_ceiling[m=65537]`, `test_params_above_ceiling[p=5]`, `test_params_above_ceiling[p=8]`, `test_params_above_ceiling[t=4]`, `test_verify_other_forms[H28]`, `test_verify_other_forms[S8]` |
| M30 | сверка формы — только длина хеша | сверх плана — сверка формы до Argon2 | — | `test_broken_record[S8]`, `test_form_before_argon2`, `test_verify_other_forms[S8]` |
| M31 | сверка формы — только длина соли | сверх плана — сверка формы до Argon2 | — | `test_broken_record[H-5]`, `test_broken_record[H28]`, `test_form_before_argon2`, `test_verify_other_forms[H-5]`, `test_verify_other_forms[H28]` |
| M32 | неразобранный хеш — своей формы | сверх плана — сверка формы до Argon2 | — | `test_form_before_argon2` |
| M33 | сверка в общем пуле | сверх плана — сверка в своём пуле | — | `test_five_verify_at_once` |
| M34 | несовпадение — запись «испорчен» (`return None`) | сверх плана — несовпадение без ERROR | — | `test_no_error_record[mismatch]` |
| M35 | несовпадение — запись «испорчен» (`if not verdict`) | сверх плана — несовпадение без ERROR | — | `test_no_error_record[mismatch]` |
| M36 | потолок `m` убран | сверх плана — потолок параметров хеша из строки | — | `test_params_above_ceiling[m=131072]`, `test_params_above_ceiling[m=65537]` |
| M37 | потолок `t` убран | сверх плана — потолок параметров хеша из строки | — | `test_params_above_ceiling[t=4]` |
| M38 | потолок `p` убран | сверх плана — потолок параметров хеша из строки | — | `test_params_above_ceiling[p=5]`, `test_params_above_ceiling[p=8]` |
| M39 | потолок `m`: `<=` → `==` | сверх плана — потолок параметров хеша из строки | — | `test_params_below_ceiling[m=32768]` |
| M40 | потолок `t`: `<=` → `==` | сверх плана — потолок параметров хеша из строки | — | `test_params_below_ceiling[t=2]` |
| M41 | потолок `p`: `<=` → `==` | сверх плана — потолок параметров хеша из строки | — | `test_params_below_ceiling[p=2]` |
| M42 | потолок `m` на единицу выше | сверх плана — потолок параметров хеша из строки | — | `test_params_above_ceiling[m=65537]` |
| M43 | потолок `t` на единицу выше | сверх плана — потолок параметров хеша из строки | — | `test_params_above_ceiling[t=4]` |
| M44 | потолок `p` на единицу выше | сверх плана — потолок параметров хеша из строки | — | `test_params_above_ceiling[p=5]` |
| MA1 | нет хука fork | сверх плана — пул после `fork` | — | `test_pool_after_fork` |
| MA2 | хук до fork (before) | сверх плана — пул после `fork` | — | `test_pool_after_fork` |
| MA3 | хук у родителя (after_in_parent) | сверх плана — пул после `fork` | — | `test_pool_after_fork` |
| MA4 | пул не обновляется, если есть | сверх плана — пул после `fork` | — | `test_pool_renewed`, `test_pool_after_fork` |
| MA5 | три потока у нового пула | сверх плана — пул после `fork` | `test_five_at_once` (A140) | `test_five_verify_at_once`, `test_pool_renewed` |
| MA6 | имя потока нового пула | сверх плана — пул после `fork` | `test_five_at_once` (A140) | `test_five_verify_at_once`, `test_pool_renewed`, `test_pool_after_fork` |
| MA7 | хеш — в общем пуле | сверх плана — пул после `fork` | `test_five_at_once` (A140) | `test_pool_renewed`, `test_pool_after_fork` |
| MA8 | пул из одного потока (2 → 1) | «Скоуп» спеки — пул из двух потоков; «ровно два» — тест без номера | — | `test_five_verify_at_once`, `test_pool_renewed` |
| ME1 | равнозначная mutmut x__encoded__mutmut_3: кодек «UTF-8» | гейт порч — выжившая mutmut `x__encoded__mutmut_3` | жива — равнозначна | — |
| MB1 | корень не сверяется | сверх плана — оснастка Redis | — | `test_a_label_of_another_copy_or_a_live_process_stays[other-copy-dead-pid]` |
| MB2 | корень — по началу | сверх плана — оснастка Redis | — | `test_a_label_of_another_copy_or_a_live_process_stays[other-copy-dead-pid]` |
| MB3 | pid чужого пользователя — мёртв | сверх плана — оснастка Redis | — | `test_a_label_of_another_copy_or_a_live_process_stays[this-copy-pid-1]` |
| MB4 | живой pid — мёртв | сверх плана — оснастка Redis | — | `test_no_free_database_is_one_reason_with_the_holders`, `test_a_label_of_another_copy_or_a_live_process_stays[this-copy-live-pid]` |
| MB5 | нет второго прохода после снятия | сверх плана — оснастка Redis | — | `test_a_dead_session_of_this_copy_is_reclaimed_when_no_database_is_free` |
| MB6 | снятие без сверки значения | сверх плана — оснастка Redis | — | `test_a_label_taken_again_meanwhile_is_not_reclaimed` |
| MB7 | снятия нет | сверх плана — оснастка Redis | — | `test_a_dead_session_of_this_copy_is_reclaimed_when_no_database_is_free`, `test_a_label_taken_again_meanwhile_is_not_reclaimed` |

Порч 60: убиты 58, живы 2 (M23, ME1).
Пункт плана без красного теста под названным номером: M4, M8.

**Наборы** (свои Postgres 127.0.0.1:5497 и Redis 127.0.0.1:6497 — `TEST_DATABASE_URL`,
`TEST_REDIS_URL`): полный — 3036 из 3036 (12:27:19Z–12:30:02Z); тесты поставки дважды в одном
процессе (`--keep-duplicates`, L187) — 148 из 148.

## Ревью рисковых мест

Дифф задел безопасность — пароли: `hash_password`, `verify_password`, `needs_rehash` — и новый
модуль `passwords.py` с тестами; `redistools.py` — оснастка тестов. Что может сломаться и что держит:
- **Безопасность — параметры из строки хеша.** Argon2 берёт `m`, `t`, `p` из строки: хеш с высокими
  параметрами из базы занял бы память и поток пула `argon2-` в разы больше (проба второй — decisions).
  Держит `_well_formed`: выше `MAX_MEMORY_COST`, `MAX_TIME_COST`, `MAX_PARALLELISM` — битый до
  Argon2 ([П1]; порчи M36–M44). Остаток — через асинхронные обёртки не больше двух хешей разом
  (пул из двух потоков), по 64 МиБ.
- **Безопасность — параметры хешера вверх без потолка** сделали бы битым каждый новый хеш, и вход
  встал бы. Держат строка у `HASHER` ([М1]) и набор: проба `probe_raise.py` на копии `src` —
  `t=4` или `m=131072` у хешера при прежнем потолке — красные 11 из 59 тестов
  `test_access_passwords.py`, в их числе `test_verify` и `test_hash_form`.
- **Безопасность — утечка в журнал.** Записи ERROR у `verify_password` несут только `user_id` — без
  пароля, хеша и трассы исключения (`test_broken_record`; порча M26 с `exc_info` краснеет).
  `WeakPasswordError` несёт код причины `reason=`, не пароль.
- **Безопасность — длина до Argon2.** `_prepared` отказывает выше 1024 точек до NFC и выше 256
  знаков после: NFC и Argon2 длинного входа не получают (A135; порчи M12–M15).
- **Безопасность — время ответа.** `verify_password` без хеша, на хеше чужого вида и на битом
  отвечает без Argon2 — быстрее, чем на несовпадении. Строка хеша — данные сервера, не ввод
  человека: время раскрывает только состояние записи. Но вход, который для неизвестной учётки
  зовёт `verify_password(p, None)`, выдаст её временем — ровнять время должен вход; входа в
  поставке нет.
- **`needs_rehash`** — только после удачной сверки (докстринг): на битом хеше своего вида
  `check_needs_rehash` бросает `InvalidHashError` (проба T1, п. 3). Битый хеш до неё не доходит:
  `verify_password` отвечает `False`.
- **Новый модуль — состояние уровня модуля.** `_POOL` — пул из двух потоков;
  `os.register_at_fork(after_in_child=_renew_pool)` даёт ребёнку `fork` свой пул: без хука
  асинхронные обёртки в ребёнке висли бы (проба `repro_fork_pool.py`; порчи MA1–MA4). Старый пул
  в ребёнке брошен без `shutdown` — его потоков в ребёнке нет.
- **Оснастка `redistools.py`.** Снятие чужой живой метки дало бы двум сессиям одну тестовую базу.
  `claim()` снимает только метку своего корня (MB1, MB2) с мёртвым pid — pid чужого пользователя
  считается живым (MB3, MB4) — и сверяет значение перед снятием (MB6, гонка). В продукт не входит.

## Известные пределы

- Смена длины соли или хеша у хешера — отдельной поставкой с миграцией: сверка формы зовёт прежние
  хеши битыми (decisions; строка у `HASHER`).
- Потолок — постоянными в коде: параметры хешера вверх — только вместе с потолком. Откат подъёма —
  без отката потолка: иначе хеши, созданные после подъёма, станут битыми до перехеша.
- Хук `fork` обновляет пул у детей `os.fork` (rq, пре-форк серверы, mutmut); `subprocess` и
  `posix_spawn` пул не наследуют — им и не нужен.
- Снятие меток сверяет pid в пространстве процессов этой машины: копии с одним корнем в разных
  пространствах pid (контейнеры) не различает; таких запусков нет.
- Случай pid 1 в тесте оснастки верен для пользователя не root: в CI джобы на ubuntu-24.04 без
  контейнера (workflow).

## Дайджест утверждений

`BASE=ee88fd6 LINT_SPEC=delivery/active/spec.md bash scripts/lint/assert_digest.sh` на `3b415bb`:
новых и изменённых утверждений 106, без ссылки на пример спеки — 61; привязаны 45: A130 — 7,
A131 — 6, A132 — 6, A133 — 3, A135 — 8, A136 — 4, A140 — 8, A141 — 3. Метка каждого утверждения
совпадает с первым номером в докстринге его теста — 106 из 106 (сверка сценарием по AST).

Метки — по решению ведущей 2026-12-03: номер примера у теста — только если строка спеки обещает
ровно то, что тест утверждает; чего строка не обещает — отдельным тестом без номера (decisions).
Дельта к `82e0748` (100 утверждений, без примера 6 — оснастка Redis): перенос меток — ожидания те
же, разложены по тестам, одно сужено под строку: у A140 «в Argon2 разом не больше двух» — `<= 2`, а
«ровно два» (пул из двух потоков, «Скоуп» спеки) держат тесты без номера с `== 2` — порча «пул из
одного потока» (MA8) краснеет на них; новых утверждений 5 — потолок [П1], оба края.

Без примера — по источнику ожидания:
- «Обозначения» спеки — образцы теста — 11;
- «Скоуп» спеки без строки примера — 11: граница до NFC в 1024 точки — 5; пул из двух потоков у
  сверки — 4 (тест второй проверяющей); `user_id` через обёртку — 2;
- соседи строк A132 и A141 (decisions) — 5;
- сверка формы до Argon2 — решение ведущей 2026-12-03 — 5;
- потолок параметров хеша из строки — находка [П1] второй, решение ведущей 2026-12-03 — 5: выше
  потолка — 3, слабее — 2;
- выбор в коде: тексты записей ERROR и запись без трассы — 7; отказ без исключения кодека в
  цепочке — 1;
- тест второй проверяющей «нет ERROR у несовпадения» — 1;
- своя проверка: тики A140 меряют настоящий хеш — 2;
- пул после `fork` — решение ведущей 2026-12-03 — 7;
- оснастка Redis — снятие меток мёртвых сессий, решение ведущей 2026-12-03 — 6.

Суммы: 11 + 11 + 5 + 5 + 5 + 8 + 1 + 2 + 7 + 6 = 61; 61 + 45 = 106.

### Список владельцу: файл:строка — что утверждает

Строки — на `3b415bb`; у каждого теста — откуда ожидание.
**`test_samples`** · образцы теста — откуда: «Обозначения» спеки; 80 знаков — строка A135, 72 байта — предел bcrypt из «Проблемы» спеки.
- `backend/tests/test_access_passwords.py:185` — `P` — 21 знак.
- `backend/tests/test_access_passwords.py:186` — `Й15` — 15 кодовых точек, с краткой — 16.
- `backend/tests/test_access_passwords.py:187` — NFC сводит «и» с краткой в «й» одним знаком.
- `backend/tests/test_access_passwords.py:188` — байты двух записей `Й15` разные: без NFC сверка их различила бы.
- `backend/tests/test_access_passwords.py:189` — NFC лигатуру U+FB01 не трогает.
- `backend/tests/test_access_passwords.py:190` — NFKC её раскрыл бы: образец отличает NFC от NFKC.
- `backend/tests/test_access_passwords.py:191` — `К256` — 256 знаков, 512 байт.
- `backend/tests/test_access_passwords.py:192` — 256 знаков U+1F85 в NFD — 1024 точки, после NFC — 256 знаков.
- `backend/tests/test_access_passwords.py:193` — «тот же пароль» строк A136 — 20 знаков.
- `backend/tests/test_access_passwords.py:194` — образец «80 знаков» — 80 знаков.
- `backend/tests/test_access_passwords.py:195` — он же без последнего знака длиннее 72 байт: обрезку до 72 байт сверка заметила бы.

**`test_no_error_record`** — откуда: тест второй проверяющей «нет ERROR у несовпадения»; запись ERROR в спеке — только у хеша чужого вида и битого (A132), строки «без записи» нет.
- `backend/tests/test_access_passwords.py:259` — записи ERROR нет в шести случаях: пароль совпал, не совпал, пароль пуст, хеш пуст, хеша нет, пароль с одиноким суррогатом.

**`test_verify_other_forms`** — откуда: соседи строки A132 — правило спеки «битый хеш — `False` и запись ERROR»: `H` без пяти знаков, хеш 28 байт и соль 8 байт — проба формы, «!» и «ж» — проба T1 п. 2 (decisions); сверка формы — решение ведущей 2026-12-03.
- `backend/tests/test_access_passwords.py:284` — `False` у пяти соседей `B`: `H` без пяти знаков, хеш `P` в 28 байт, соль 8 байт, `H` с «!» и с «ж» последним знаком.
- `backend/tests/test_access_passwords.py:286` — запись ERROR одна, с `user_id=7`.
- `backend/tests/test_access_passwords.py:287` — пароля в записи нет.
- `backend/tests/test_access_passwords.py:288` — хеша в записи нет.

**`test_broken_record`** — откуда: текст записи выбран в коде — слов в спеке нет; без трассы — decisions: у `UnicodeEncodeError` в `.object` хеш целиком.
- `backend/tests/test_access_passwords.py:300` — текст записи у `B` и пяти соседей — «Хеш пароля испорчен».
- `backend/tests/test_access_passwords.py:301` — трассы исключения в записи нет.

**`test_form_before_argon2`** — откуда: сверка формы до Argon2 — проба формы (нашла ручная порча M21) и решение ведущей 2026-12-03, decisions.
- `backend/tests/test_access_passwords.py:312` — `B`, `H` без пяти знаков, хеш 28 байт, соль 8 байт — `False`.
- `backend/tests/test_access_passwords.py:313` — подменный Argon2 при этом не зван ни разу.
- `backend/tests/test_access_passwords.py:314` — запись «Хеш пароля испорчен» — на каждый из четырёх.
- `backend/tests/test_access_passwords.py:315` — хеш своей формы до Argon2 доходит: подменный отвечает «совпал» — `True`.
- `backend/tests/test_access_passwords.py:316` — и зван ровно раз.

**`test_params_above_ceiling`** — откуда: потолок параметров — находка [П1] второй проверяющей и решение ведущей 2026-12-03 (проба второй — decisions); «Прогоны» спеки, п. 3: в Argon2 разом не больше двух вызовов по 64 МиБ; битый — `False` и запись ERROR, как у `B` в A132.
- `backend/tests/test_access_passwords.py:337` — `H` с параметром выше потолка — `m=131072`, `m=65537`, `t=4`, `p=8`, `p=5` в строке — `False`.
- `backend/tests/test_access_passwords.py:338` — подменный Argon2 не зван.
- `backend/tests/test_access_passwords.py:339` — одна запись «Хеш пароля испорчен».

**`test_params_below_ceiling`** — откуда: план, Risks: путь «параметры ниже, с перехешем»; строка A141 `t=2` — о перехеше, а не о сверке; решение ведущей 2026-12-03.
- `backend/tests/test_access_passwords.py:355` — хеш верного пароля с параметром слабее — `t=2`, `m=32768`, `p=2` — сверяется: `True`.
- `backend/tests/test_access_passwords.py:356` — записи ERROR нет.

**`test_foreign_record`** — откуда: текст записи выбран в коде; `user_id` — подпись `verify_password(p, h, *, user_id=None)` в «Скоупе» спеки; без пароля и хеша — как у `B` в A132.
- `backend/tests/test_access_passwords.py:377` — текст записи у хеша `$argon2i$` и bcrypt — «Хеш пароля чужого вида, а не argon2id».
- `backend/tests/test_access_passwords.py:378` — `user_id` — вызывающего; не назван — `None`.
- `backend/tests/test_access_passwords.py:380` — трассы исключения нет.
- `backend/tests/test_access_passwords.py:381` — пароля нет.
- `backend/tests/test_access_passwords.py:382` — хеша нет.

**`test_points_1025`** — откуда: «Скоуп» спеки: «до NFC длиннее 1024 точек — тот же ответ без NFC»; строки примера нет.
- `backend/tests/test_access_passwords.py:444` — 1025 точек до NFC: у `hash_password` отказ `long`.
- `backend/tests/test_access_passwords.py:445` — у сверки — `False`.
- `backend/tests/test_access_passwords.py:446` — NFC не вызван ни там, ни там.
- `backend/tests/test_access_passwords.py:447` — 1024 точки, сверка с `H` (другой пароль) — `False`.
- `backend/tests/test_access_passwords.py:448` — а до NFC эти 1024 точки доходят: NFC зван раз.

**`test_surrogate_no_chain`** — откуда: decisions (проба T1 п. 4: исключение кодека несёт пароль в `.object`), решение ведущей 2026-12-03.
- `backend/tests/test_access_passwords.py:465` — у отказа `encoding` исключения кодека в цепочке нет.

**`test_hash_answer_form`** — откуда: вид хеша — строка A130; что тики A140 меряют настоящий хеш — своя проверка, строки нет.
- `backend/tests/test_access_passwords.py:497` — хеш из пула — вида `$argon2id$v=19$m=65536,t=3,p=4$`.
- `backend/tests/test_access_passwords.py:498` — хеш прямо в цикле — того же вида: тики A140 меряют настоящий хеш.

**`test_async_user_id`** — откуда: A132 через обёртку A140; подпись `user_id` — «Скоуп» спеки.
- `backend/tests/test_access_passwords.py:511` — битый `B` через пул — `False`.
- `backend/tests/test_access_passwords.py:512` — `user_id=7` доходит до записи ERROR.

**`test_five_verify_at_once`** — откуда: тест второй проверяющей; «Скоуп» спеки: «в своём пуле из двух потоков `argon2-…`»; строки A140 — о хеше и «не больше двух».
- `backend/tests/test_access_passwords.py:534` — пять `verify_password_async` разом — `True` у всех.
- `backend/tests/test_access_passwords.py:535` — Argon2 зван пять раз, сверкой.
- `backend/tests/test_access_passwords.py:536` — в Argon2 разом ровно два: пул из двух потоков.
- `backend/tests/test_access_passwords.py:537` — потоки — `argon2-…`: сверка в своём пуле.

**`test_pool_renewed`** — откуда: пул после `fork` — решение ведущей 2026-12-03, decisions.
- `backend/tests/test_access_passwords.py:550` — `_renew_pool` ставит новый пул.
- `backend/tests/test_access_passwords.py:552` — пять хешей разом — готовы все.
- `backend/tests/test_access_passwords.py:553` — в Argon2 разом ровно два.
- `backend/tests/test_access_passwords.py:554` — потоки — `argon2-…`.

**`test_pool_after_fork`** — откуда: пул после `fork` — решение ведущей 2026-12-03, decisions, проба `repro_fork_pool.py`.
- `backend/tests/test_access_passwords.py:568` — родитель хеширует в пуле: поток `argon2-…` остаётся ждать.
- `backend/tests/test_access_passwords.py:580` — ребёнок `fork` хеширует в своём пуле за 5 с, в потоке `argon2-…`: код выхода 0 — оба условия.
- `backend/tests/test_access_passwords.py:581` — пул родителя — прежний.

**`test_needs_rehash_bcrypt`** — откуда: сосед строки A141 `$argon2i$`: на bcrypt библиотека бросает `InvalidHashError` (проба T1 п. 3, decisions).
- `backend/tests/test_access_passwords.py:595` — у хеша bcrypt перехеш нужен — `True`.

**`test_a_dead_session_of_this_copy_is_reclaimed_when_no_database_is_free`** · оснастка — откуда: снятие меток мёртвых сессий — решение ведущей 2026-12-03, decisions.
- `backend/tests/test_redistools.py:169` — свободной базы нет, метка этой копии — с pid процесса, которого нет: заявка снимает её и берёт ту же базу.
- `backend/tests/test_redistools.py:170` — метка — у новой сессии.

**`test_a_label_taken_again_meanwhile_is_not_reclaimed`** · оснастка — откуда: то же решение; гонка — подменой `_dead`.
- `backend/tests/test_redistools.py:192` — метку между чтением и снятием заняла новая сессия — снято 0.
- `backend/tests/test_redistools.py:193` — метка новой сессии цела.

**`test_a_label_of_another_copy_or_a_live_process_stays`** · оснастка — откуда: то же решение.
- `backend/tests/test_redistools.py:219` — метка другой копии с мёртвым pid, этой копии с живым pid и с pid 1 после отказа «нет свободной базы» цела.
- `backend/tests/test_redistools.py:221` — и снимается своим владельцем: значение не подменено.

Подпись владельца под дайджестом — поле `asserts_reviewed_by`, через ведущую.

## Сверка с ТЗ (п. 12)

Сверено 2026-12-03, заново на вершине verify (12:32Z), по `docs/TZ.md` — тот же файл, что в спеке
(sha256 `1ed57b602b7f`); строки `TZ.md:39`, `:43`, `:44`, `:337`, `:352` на месте и о том же.
- Исполняет — как в разделе «Сверка с ТЗ» спеки: основа входа — хеш и сверка паролей
  (`TZ.md:39`, `:352`); пароль каждого человека команды хранится только хешем (`TZ.md:43`);
  механика хеша соседа — с переделкой (`TZ.md:337`); A23 по файлам (`TZ.md:44`, правило LOGIC-10).
- Сверх ТЗ: сверка формы хеша до Argon2 и потолок его параметров, пул Argon2, переживающий `fork`,
  снятие меток Redis мёртвых сессий в оснастке тестов — решения ведущей 2026-12-03.
- Меньше ТЗ — нет: строки ТЗ не сняты и не сужены; перенесённое — вход, учётки, список частых,
  правило нового пароля — по спеке, в Ч1.7а2, Ч1.7б и Ч1.8–Ч1.10.

## Дефект канона — в «Разбор» STACK-ACCEPTANCE (на сдаче)

CQG 3.30 (`scripts/lint/payload.lock.json`, `canon: cqg`), `scripts/lint/mutation_verdict.sh:133–144`:
итог доли — `killed + survived` из `mutmut-stats.json`; сроки (⏰) и подозрительные не входят ни в
убитые, ни в «не просудил», а число порч (`py_population`, `:56`) с итогом не сверяется. На
`7f6f9a8` локально — «мутантов 94» и «убито 74 из 75 (98%)»: 19 сроков выпали молча, гейт зелёный.
Для канона: итог доли — против числа порч, разница — «не просудил» с числом.

## Убрано исполнителем (CONSTITUTION, п. 10)

- `backend/mutants/` и `reports/` прогона гейта на `3b415bb` — сняты сразу после прогона; копий баз
  гейта после прогона 0, шаблон снят (журнал гейта).
- Копии `src` ручных порч и красного на коде `82e0748` — в scratchpad копии, сняты после сборки
  таблицы; `redistools.py` после порч (Б) — сумма равна вершине.
- Контейнер пробы T2a `f47-probe-redis` — снят с `-v`; монитор меток — остановлен.
- Остаются до приёма вершины ведущей: свои `f47-pg` (127.0.0.1:5497) и `f47-redis` (127.0.0.1:6497)
  — снять `docker rm -f -v`. На сдаче — сценарии и журналы scratchpad копии (`t1-7a1/`,
  `gate-probe/`) и черновики `.drafts-7a/`.
