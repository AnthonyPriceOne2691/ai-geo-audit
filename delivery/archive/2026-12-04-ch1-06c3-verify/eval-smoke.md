# Eval smoke — 6в-3 «Сверка»

Derived from spec acceptance. Run during verify. Черновик 2026-12-03T14:07Z (`date -u`), v3.1;
заполнен на сверке 2026-12-04. Строки 6в-3 по спеке: A190 (первая строка), A191 (обе строки),
A193 (первая строка), A194 (вторая строка — с правкой на слово владельца), A183 (вторая строка),
A186 (первая строка), A540–A545, A23; поиск значений — как у A183. Срез 3 (живой шаг) — в 6в-3б
запасным путём T5 (decisions 2026-12-04T11:16Z): живые строки среза 3 — там. CI — 4 прогона
ветки, все 11 из 11 (verify-report, «CI по вершинам»).

Живьём — шаг «A401 A188 A194 A190 живой подъём: три up репетиции» джобы `stack`: прогон
47325643247 на `58e0c96` — первый и второй `up --rehearsal` прошли конец «стек поднят, сверка —
ок» (11:33:28Z), первая живая сверка; прогон 47330741884 на `589c3af`, 12:07:57Z: «ок: три up
репетиции: первый — копии нет, стек на наложении, api здоров, сверено строк: 9, красных: 0;
второй — Id 4 прежние, ревизия прежняя, копия 600 и PGDMP, сверено строк: 9, красных: 0; третий —
разовый migrate: код 255, Id api прежний, ревизия ffffffffffff, копий 2, строка «отказ», журнал
migrate — строка ошибки; значений в выводе и истории 0»; оракул — «итог: шагов 45, красных 0».

- [x] A190, первая строка — девять сверок `verify` на записях проб Г и Д, итог «сверено строк: 9,
      красных: 0», код 0: `test_a190_nine_checks_green_after_a_good_deploy`,
      `test_a190_health_set_from_the_config_not_a_list_in_code`,
      `test_a190_migrate_of_the_stack_exited_with_code_0`,
      `test_a190_image_id_of_each_container_is_the_image_of_its_ref`,
      `test_a190_revision_not_read_or_heads_empty_is_red_not_blank`,
      `test_a190_missing_api_named_in_health_and_mode`,
      `test_a190_none_of_ours_is_red_by_name_without_an_empty_inspect`,
      `test_verify_only_reads_and_asks_the_environment_of_ours_by_id`; живьём — «сверено строк: 9,
      красных: 0» после первого и второго `up` (прогон 47330741884, выше)
- [x] A191, первая строка — правка значения у api в файле сервера без `up` — красная с именем
      файла сервера, литерал compose — «не совпадает с конфигом»:
      `test_a191_container_not_as_the_file_needs_up` (`database-url` и прочие),
      `test_a191_literal_of_compose_named_by_the_container_variable`,
      `test_a191_composite_value_compared_by_compose_only`,
      `test_a191_other_names_compared_config_against_the_container_only`,
      `test_a191_environment_as_a_list_is_read_as_well`; после `up` — «ок»:
      `test_a194_service_role_password_change_runs_in_order`; живьём (правка пары до третьего
      `up`) — в 6в-3б
- [x] A191, вторая строка — «<ИМЯ> дошёл до api» по именам «задаёт владелец»:
      `test_a190_nine_checks_green_after_a_good_deploy` (три имени),
      `test_a191_compose_reads_the_file_otherwise` (пять случаев); живьём с выдуманными значениями
      — в 6в-3б; с настоящими — сервер (ведущая)
- [x] A193, первая строка — порт только у web, на `127.0.0.1` и `WEB_PORT`, `ss -ltnH` — только
      петля: `test_a193_web_only_on_the_loop_and_web_port` (в том числе `ipv6-all-hosts` — `[::]`),
      `test_a193_web_port_on_the_ipv6_loop_too_is_fine`,
      `test_a542_a_line_per_cause_red_and_nothing_touched` (`api-port`, `all-hosts`,
      `nobody-listens`); живьём — сверка первого и второго `up` (прогоны 47325643247 и
      47330741884)
- [x] A183, вторая строка — `git status --porcelain` в каталоге сервера пуст — «дерево: ок»;
      правка — пути без значений: `test_a190_nine_checks_green_after_a_good_deploy`,
      `test_a542_a_line_per_cause_red_and_nothing_touched` (`tree`); живьём — сверка первого `up`
      (прогоны 47325643247 и 47330741884)
- [x] A186, первая строка — сосед против снимка выката; сменился `StartedAt` — красное с числами,
      без имён: `test_a545_verify_after_up_against_the_snapshot_of_the_deploy`,
      `test_a542_a_line_per_cause_red_and_nothing_touched` (`neighbor-started`); живьём — сверка
      первого `up` (прогоны 47325643247 и 47330741884); сервер через сутки — ведущая
- [x] A194, вторая строка (после правки) — порядок смены пароля на подставном исполнителе:
      `test_a194_service_role_password_change_runs_in_order` (порча «копия после db и redis» —
      красная); живьём (третий `up`) — в 6в-3б; проба Б 2026-12-03T12:39Z — то же на машине «рук»
- [x] A540 — красная сверка в конце `up`: код 1, «отказ» с подъёмом стека, стек не снят, снимок
      выката новый: `test_a540_red_verify_at_the_end_of_up_refuses_after_changes` (порчи «снимок
      после зелёной сверки» и «красная сверка `up` возвращает прежний снимок» — красные)
- [x] A541 — `revision` вида `NNNN` в строке «выкат» — ревизия, что прочла сверка; строгий чтец:
      `test_a541_deploy_line_carries_the_revision_verify_read`,
      `test_a541_revision_not_of_the_form_is_not_written` (`length`, `hex`),
      `test_a422_broken_history_is_a_refusal_first` (`no-revision`, `revision-short`,
      `revision-tail`, `revision-type`, `revision-hex`, `refusal-revision`); живьём (ревизия после
      первого и второго `up`) — в 6в-3б
- [x] A542 — строка на причину с именем сервиса, файла сервера или пути, без значений; ничего не
      тронуто: `test_a542_a_line_per_cause_red_and_nothing_touched` — десять случаев
- [x] A543 — вариант (а), сокет journald:
      `test_a543_check_without_the_journald_socket_is_refused`,
      `test_a543_up_without_the_journald_socket_refuses_before_changes`,
      `test_a543_journal_socket_sees_only_a_socket`; на раннере сокет есть — `check` и `up`
      живого шага прошли (прогоны 47325643247 и 47330741884)
- [x] A544 — `verify --rehearsal` вне CI — отказ до первой команды, метка — только с флагом,
      `up --rehearsal` передаёт флаг своей сверке:
      `test_a544_rehearsal_outside_ci_refused_before_the_first_command`,
      `test_a544_tag_of_the_run_only_in_rehearsal_on_ci`,
      `test_up_rehearsal_passes_the_flag_to_its_verify`
- [x] A545 — снимок выката соседа: `test_a545_up_puts_the_snapshot_right_after_its_neighbor_line`,
      `test_a545_up_puts_the_snapshot_after_its_raise_not_before`,
      `test_a545_red_before_after_leaves_the_previous_snapshot`,
      `test_a545_refusal_before_the_neighbor_line_leaves_the_previous_snapshot`,
      `test_a540_red_verify_at_the_end_of_up_refuses_after_changes`,
      `test_a545_verify_after_up_against_the_snapshot_of_the_deploy`,
      `test_a545_other_count_or_no_snapshot_compared_within_verify`,
      `test_a545_change_within_verify_without_the_snapshot_or_at_another_count_is_red` (три
      случая), `test_a545_snapshot_not_read_strictly_is_red` (шестнадцать случаев),
      `test_a545_snapshot_wider_than_600_by_any_one_bit_is_red` (шесть случаев); запись — в
      записях исполнителя A186 (вторая строка); живьём (файл после первого `up`) — в 6в-3б
- [x] Замок — `up` со сверкой не упирается в свой замок, `verify` во время чужого `up` — отказ
      сразу, без вызовов docker: `test_up_with_its_verify_takes_the_lock_once`,
      `test_verify_during_a_foreign_up_is_refused_at_once`
- [x] Значения файла сервера, кроме ссылок на образы (A420), — 0:
      `test_a183_values_not_in_output_journal_or_snapshot` (поиск по полному файлу, L276; метка
      A183 в `NEIGHBOR_HEALTH_URLS`); живьём — «значений в выводе и истории 0» (прогоны 47325643247
      и 47330741884)
- [x] A23 — сканер по новым и изменённым файлам и сообщениям коммитов против `26ecf28` на индексе
      коммита сверки — новых совпадений 0; 4 — строки A23 копий спек, что есть в `26ecf28`
