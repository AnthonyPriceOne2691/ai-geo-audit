# Eval smoke — 6в-2а «Копия и подъём»

Derived from spec acceptance. Run during verify. Строки 6в-2а по `split.md`: A188 (три строки), A190
(вторая строка — тестовая часть), A194 (первая строка), A23. Примеры срезов 4–5 — режим репетиции и
живой подъём в CI — и «Чем: репетиция» у A190 (вторая строка) и A194 (первая) перенесены в 6в-2б
словом владельца 2026-12-01T09:40:08Z (decisions 2026-12-01T09:48Z): своего живого прогона у 6в-2а
нет. CI — прогоны ветки: 46440029653 на `2a4272c` (временный шаг проб 6 и 3, снят `fe4fb4a`),
46443746440 на `3667bcd` и 46447649424 на `7a8b1a3` — 11 из 11; 46608738308 на `b3aa74d`,
46612673806 на `9334d27` (временный шаг пробы 9, снят `a7d8d05`) и 46618365785 на `4a85560` — 10 из
11, `gates` — только `cross-spawn`; 46625151334 на `aa39472` — 11 из 11, `gates` зелёная со строкой
`deps_audit_waiver` (слово владельца 2026-12-01T09:40:08Z), `stack` — 306 с; 46639330412 на
`3b6980c` (код = `af574d4`) — 11 из 11, `stack` — 291 с.
Живьём в CI у 6в-2а — шаги ролей оракула: повтор A170 той же командой, что выкат (`psql -f -`,
скрипт копии на входе) — «снимок прежний — ок» (прогоны 46618365785, 09:42:37Z, и 46639330412,
11:48:52Z), и живой шаг 6в-1 (отказы `up`; на `3b6980c` — «итог: шагов 10, красных 0», 11:49:16Z).

- [x] A188, первая строка — копия до подъёма: `test_a188_copy_by_pg_dump_through_the_db_socket`
      (`pg_dump -Fc --lock-wait-timeout=10s` через сокет db, байт в байт, 600, предел 300 с),
      `test_a188_temp_file_600_from_creation_renamed_after_code_0`,
      `test_a188_copy_read_whole_before_the_rename` (`pg_restore -f /dev/null`, файл копии на
      входе), `test_a188_copy_not_taken_is_a_refusal_and_the_temp_file_removed` (коды 1, 2, −9,
      чужой замок, не `PGDMP`, предел), `test_a188_copy_not_readable_is_a_refusal_before_the_raise`,
      `test_a188_copy_read_cut_off_says_taken_not_read`,
      `test_a188_more_than_five_copies_the_oldest_removed_only_own`,
      `test_a188_new_copy_kept_when_the_clock_went_back`,
      `test_a188_broken_copy_dir_is_not_counted_and_is_named`, `test_a188_copy_name_in_utc`,
      `test_a188_revision_not_read_is_named_and_the_copy_stays`,
      `test_a188_revision_time_limit_is_not_read_and_the_copy_stays`,
      `test_a188_copy_dir_removed_on_a_script_failure`,
      `test_a188_copy_dir_removed_on_an_interrupt`,
      `test_a188_refusal_inside_the_copy_is_named_as_such`,
      `test_a188_copy_dir_name_taken_is_a_refusal`; файл версии —
      `test_copy_names_the_deploy_sha_and_the_live_images`,
      `test_version_header_names_each_of_api_and_web`; функции файлов —
      `test_a188_copy_file_functions_stay_in_own_roots`, `test_reader_gives_only_own_regular_files`,
      `test_reader_opens_through_own_checks_read_only_and_always_closes`; сервер — второй выкат
- [x] A188, вторая строка — первый выкат, тома нет: `test_a188_first_deploy_without_the_db_volume`,
      `test_a188_db_volume_from_the_compose_config_not_a_guess`,
      `test_a188_db_volume_name_is_read_from_the_config`,
      `test_a188_db_volume_without_the_project_prefix_is_found`,
      `test_a188_db_volume_not_in_the_config_is_a_refusal`; строки образов, db и redis и скрипт
      ролей на первом выкате — `test_first_deploy_writes_the_lines_and_raises_db_and_redis`; сервер
      — первый выкат
- [x] A188, третья строка — db остановлен:
      `test_a188_stopped_db_started_as_the_same_container_then_copied`,
      `test_a188_running_db_not_yet_healthy_is_no_change`,
      `test_a188_db_not_starting_is_a_refusal_naming_what_to_look_at`,
      `test_a188_db_start_time_limit_is_a_refusal`; том без контейнера db —
      `test_a188_volume_without_a_db_container_is_a_refusal_before_changes`
- [x] A190, вторая строка — тестовая часть: `test_a190_a194_migrate_once_then_the_stack_up` (разовый
      migrate по имени, `--rm`, 300 с, до подъёма),
      `test_a190_migrate_failed_is_a_refusal_api_not_recreated` (коды 1, 2, 125, −9, −15: migrate и
      код, api не пересоздан, копия на месте, снятие по имени только на сигнале; запись упавшего
      `run --rm` — проба 2026-12-01T10:54:44Z),
      `test_a190_first_deploy_migrate_failed_names_no_api_and_no_copy`,
      `test_a190_migrate_failed_with_the_snapshot_unread_says_so`,
      `test_a190_migrate_snapshot_crash_is_a_script_failure`,
      `test_a190_migrate_cut_off_removes_the_container_by_name` (предел и «не запустилась»),
      `test_a190_signal_with_removal_failing_still_names_the_migrate_code`,
      `test_a190_migrate_interrupt_removes_the_container_by_name`,
      `test_a190_migrate_script_failure_is_not_a_refusal`,
      `test_a190_migrate_log_hint_follows_the_overlay_tag` (подсказка журнала — `journalctl -t
      ai-geo-audit-migrate`, метка наложения); живой упавший migrate, подсказка журнала живьём и
      строка истории «отказ» — 6в-2б
- [x] A194, первая строка: `test_a190_a194_migrate_once_then_the_stack_up` (`up -d --no-build --wait
      --wait-timeout 300`), `test_a194_up_recreates_and_removes_nothing`,
      `test_a194_second_up_of_the_same_sha_runs_the_same_commands`,
      `test_a194_stack_not_up_is_a_refusal_naming_what_is_done` (код, предел, «не запустилась», api
      вышел; состояние api по снимку после отказа),
      `test_a194_api_snapshot_crash_is_a_script_failure`; Id контейнеров и проходы migrate живьём —
      6в-2б, сервер — после всей 6в
- [x] Разовые контейнеры `up` — снятие по имени и след (приёмка третьей к срезу 3 и к `cff4610`; у
      `-f` имени, которого нет, — код 0 без вывода: проба 2026-12-01T11:08:47Z):
      `test_prod_rules_time_limit_removes_the_one_off_container`,
      `test_prod_rules_time_limit_with_the_container_left_is_not_untouched`,
      `test_first_start_interrupt_removes_the_container_by_name`,
      `test_first_start_time_limit_with_the_container_left_is_not_untouched`,
      `test_network_left_with_our_container_left_names_it_not_foreign`,
      `test_a190_migrate_cut_off_with_the_container_left_says_so`,
      `test_a190_migrate_interrupt_with_the_container_left_goes_on`
- [x] Отказ и обрыв после изменений — одна подсказка, куда вернуть дерево, и что сделано:
      `test_interrupt_after_changes_gives_the_refusal_hint` (первый выкат и выкат с прежним); обрыв
      до изменений — без подсказки: `test_first_start_interrupt_removes_the_container_by_name`
- [x] Строки образов, db и redis, скрипт ролей (спека, срез 2; расхождения 11 и 12):
      `test_image_lines_by_digest_written_after_the_copy_before_db_and_redis`,
      `test_server_file_lines_not_writable_are_a_refusal_before_changes`,
      `test_server_file_gone_before_the_write_is_an_env_init_refusal`,
      `test_image_lines_keep_crlf_and_other_lines_bytewise`,
      `test_last_line_without_line_end_stays_without_it`,
      `test_server_file_not_utf8_is_a_refusal_before_changes`,
      `test_server_file_not_utf8_before_the_write_is_a_refusal` (тот же чтец у `put-secret`:
      `test_a182_put_secret_refuses_bytes_not_utf8_before_writing`,
      `test_a182_put_secret_keeps_crlf_of_the_server_file`),
      `test_db_and_redis_by_compose_digests_with_their_limit`,
      `test_db_and_redis_not_up_is_a_refusal_naming_what_is_done`,
      `test_roles_script_by_the_readme_command_with_its_limit`,
      `test_roles_input_is_the_real_tree_script_byte_for_byte`,
      `test_roles_input_bigger_than_4kb_with_crlf_and_any_bytes`,
      `test_roles_script_is_read_right_after_the_tree_check`,
      `test_roles_script_missing_in_the_tree_is_a_refusal_before_the_lines`,
      `test_roles_script_as_a_link_is_a_refusal`,
      `test_roles_script_unreadable_is_not_named_missing`,
      `test_roles_refusal_names_the_code_not_the_output`; повтор оракула A170 той же командой —
      `test_a170_script_rerun_keeps_the_snapshot_and_both_roles_log_in` и живьём в CI
- [x] Конец `up`, справка и памятка — «стек поднят; сверки в этой версии нет — 6в-3»:
      `test_a190_a194_migrate_once_then_the_stack_up`, `test_up_help_names_what_this_version_does`,
      `test_memo_names_what_up_does_and_its_end_line`
- [x] A23 — сканер правила LOGIC-10 и «пояса машины» против `c13ec77` на индексе коммита сверки:
      добавленных строк 5616, файлов A/M/R 30, сообщений 51 коммита и сообщение коммита сверки —
      совпадений 0; даты только +0000 (2026-12-01T11:54:32Z)
