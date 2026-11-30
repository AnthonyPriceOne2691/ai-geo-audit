# Eval smoke — 6в-1 «Вход `up` и образы»

Derived from spec acceptance. Run during verify. Строки 6в-1 по `split.md`: A187, строки 1–5, и
A23; строка «сверить» `check` — текстом по слову владельца 2026-11-27T15:14:41Z, п. 2 (а); строка 6
A187 — порядок `up` целиком — в 6в-4. CI — прогоны ветки, все 11 из 11: 46387104426 на `a6f92b3`,
46388132610 на `c04312f` (временный шаг записей реестра), 46394294835 на `49ac6a3`, 46395785456 на
`86c53aa`, 46397918028 на `a2c0587`, 46399693786 на `b3e25b9`. В джобе `stack` живой шаг «Живые
env-init, put-secret, last и отказы up» — шагов 10, красных 0, четыре случая A187 «машина как до»
(итоги и строки — от ведущей). Оракул на машине исполнителя на `b3e25b9` — шагов 44, красных 0,
«A185 A183» вне CI — «пропуск», своего после уборки не осталось (2026-11-30T10:32:04Z–10:36:51Z);
`scripts/deploy_live.py` вне CI — отказ, код 2, корней в `/srv` и `/etc` нет (10:37:21Z).

- [x] A187, строка 1 — вход: `test_input_refused_before_any_command` (нет `--backend-digest` или
      `--web-digest`; SHA короче или длиннее 40 знаков или не строчными; дайджест не
      `sha256:<64 знака hex>`; всё сразу — причины одной строкой) — отказ до любой команды,
      исполнитель не позван; живьём — «короткий SHA и без дайджестов — отказ, машина как до»
- [x] A187, строка 2 — дерево: `test_head_not_on_sha_names_checkout` (команда `git checkout
      --detach <SHA>` в отказе), `test_dirty_tree_names_changed_files`,
      `test_git_refusal_names_cause` («dubious ownership», код 128),
      `test_script_failure_does_not_claim_untouched`; дерево скрипт не переключает — git только
      читающий (три команды подставного исполнителя); живьём — «HEAD не на SHA и правка в дереве
      — отказы, машина как до», шаг сверяет HEAD после отказов
      (`test_a187_live_tree_step_red_when_the_tree_moved`)
- [x] A187, строка 3 — адрес `origin`: `test_origin_not_github_https_refused` (другой хост и порт,
      `http://`, адрес ssh двух видов, учётные данные четырёх видов, лишний или пустой путь,
      `.git` и `/` в конце, запрос и якорь, имя не для пути образа, адрес не разобран, всё сразу)
      — что не так словами, без адреса, до первой команды докера;
      `test_image_paths_lowercase_from_origin`; живьём — «origin — адрес ssh — отказ без адреса,
      машина как до»
- [x] A187, строка 4 — ответ реестра: `test_images_pulled_by_sha_tag_and_digests_checked`,
      `test_digest_mismatch_is_a_refusal`, `test_registry_answer_is_a_refusal_in_words` (записи
      ответов с раннера, прогон 46388132610: `denied` — нет пакета или доступа, `manifest unknown`
      — нет метки, `dial tcp` — реестр не ответил), `test_pull_time_limit_is_a_registry_silence`;
      db и redis — `test_db_and_redis_by_compose_digest_only_if_missing`,
      `test_db_or_redis_not_pulled_is_a_refusal`, `test_compose_images_not_by_digest_are_a_refusal`;
      отказ — до изменений, «прежнего выката нет», повтор — человеком, после паузы; живьём —
      «метки SHA нет в реестре — отказ «образа нет», машина как до»
- [x] A187, строка 5 — правила `--prod` и разовый старт:
      `test_prod_rules_run_in_the_pulled_image_without_network`,
      `test_prod_rules_refusal_names_the_rule`,
      `test_prod_rules_time_limit_removes_the_one_off_container`,
      `test_first_start_of_migrate_and_api_then_its_networks_dropped`,
      `test_first_start_refusal_names_the_variable` (у api заглушка — имя переменной),
      `test_first_start_time_limit_removes_the_container_then_networks`,
      `test_project_networks_that_were_there_stay`,
      `test_network_left_is_a_refusal_without_untouched`,
      `test_networks_not_rechecked_is_a_refusal_without_untouched` — отказ до копии и до записи
      образов в файл сервера; сервер — наблюдение Ч1.1 (заглушка — только разовому запуску) —
      после первого выката, в конце 6в
- [x] A187, порядок до копии (спека): `test_up_runs_check_with_the_lines_of_the_check_command`,
      `test_check_refusal_is_an_up_refusal_before_any_change`,
      `test_neighbor_snapshot_around_the_whole_up`, `test_neighbor_changed_during_up_is_a_refusal`;
      конец — `test_up_checks_entry_and_touches_nothing` («вход и образы сверены; подъёма в этой
      версии нет — 6в-2», код 0); данные шага — на stdin исполнителя ядра
      (`test_runner_feeds_step_data_on_stdin_not_the_operator_stdin`)
- [x] Строка `check` «сверить» — слово владельца, п. 2 (а):
      `test_a185_check_neighbor_port_not_read_is_to_check_with_the_reason`,
      `test_a185_check_neighbor_port_reasons_are_all_named`,
      `test_a185_neighbor_alias_and_port_in_one_line_list`; живьём — шаг `check` оракула ждёт
      новый текст (`stack_oracle_check.py`)
- [x] A23 — сканер правила LOGIC-10 и «пояса машины» (`a23_clone.py`, рабочий инструмент ведущей
      вне репозитория) против `45f4bde` на `b3e25b9`: добавленных строк 3526, файлов A/M 26,
      сообщений 40 коммитов — совпадений 0; даты только +0000
