# Eval smoke — 6в-2б «История и сбой migrate»

Derived from spec acceptance. Run during verify. Строки 6в-2б по спеке: A187 (строки 4–5), A188
(строки 1–2 — живая часть), A190 (вторая строка), A194 (первая строка — живая часть), A400, A401,
A420–A422, A23; пара A183 — подпись владельца 2026-12-03 (`db44f46`). CI — 12 прогонов ветки: 7 — 11
из 11; в 5 красная только `stack`, в ней — только живой шаг (`fc65781`, `d59a1f1`, пробы Г и Д,
`73277d7`), у каждого правка (tasks, T4); 47068905211 на `bf2de3f` и 47074033585 на `e280d10` — 11
из 11, живой шаг «ок».

Живьём — шаг «A401 A188 A194 A190 живой подъём: три up репетиции» джобы `stack`, прогон 47074033585,
джоба 144140480293, 09:18:35Z: «ок: первый — копии нет, стек на наложении, api здоров; второй — Id 4
прежние, ревизия прежняя, копия 600 и PGDMP; третий — разовый migrate: код 255, Id api прежний,
ревизия ffffffffffff, копий 2, строка «отказ», журнал migrate — строка ошибки; значений в выводе и
истории 0»; оракул — «итог: шагов 45, красных 0».

- [x] A187, строки 4–5 — команда вернуть дерево на прежний SHA: «прежний выкат — <12 знаков>;
      вернуть дерево — `git checkout --detach <SHA>`» при строке «выкат», без неё — «прежнего выката
      нет», в отказах до и после изменений:
      `test_a187_refusal_before_changes_names_the_previous_deploy`,
      `test_a421_refusal_after_changes_names_the_last_deploy_line`
- [x] A188, строки 1–2 — живая часть: первый `up --rehearsal` — «копии нет», второй — копия 600 и
      `PGDMP` (шаг CI, выше); шаг — `test_a401_a188_a194_a190_three_rehearsals_in_order`,
      `test_a401_a188_a194_a190_red_on_each_judged_line_and_teardown_runs`,
      `test_a401_teardown_left_behind_is_red`, `test_a401_red_before_teardown_keeps_its_reason`
- [x] A190, вторая строка — «отказ» после упавшего migrate:
      `test_a421_a190_refusal_after_changes_writes_the_refusal_line`; живой сбой — третий `up` на
      ревизии, которой нет в образе: код 255, Id api прежний, ревизия прежняя, копия новая, «отказ»
      в истории, `journalctl -t ai-geo-audit-migrate` — строка ошибки (шаг CI, выше; проба Б —
      запись `RUN_MIGRATE_UNKNOWN`)
- [x] A194, первая строка — живая часть: второй `up` того же SHA — Id 4 прежние, ревизия прежняя,
      копия новая (шаг CI, выше); метки второго `check` — от первого:
      `test_a194_second_rehearsal_check_takes_the_labels_left_by_the_first`
- [x] A400 — `up --rehearsal` без `GITHUB_ACTIONS=true` и с флагом дайджеста — отказ до первой
      команды: `test_a400_rehearsal_off_the_ci_machine_is_refused_before_any_command`,
      `test_a400_digest_flag_with_rehearsal_is_refused_before_any_command`; вторая сторона границы
      (расхождение 10): метка без `--rehearsal` — отказ в каждом из четырёх мест —
      `test_a187_without_rehearsal_the_ci_machine_still_needs_both_digests`,
      `test_a187_without_rehearsal_a_run_label_is_refused_at_the_registry`,
      `test_a181_without_rehearsal_labels_in_the_server_file_are_refused_inside_up`,
      `test_a181_check_command_never_takes_a_label`; пятое место — строка истории:
      `test_a422_rehearsal_line_outside_rehearsal_is_a_refusal_first`,
      `test_a420_label_outside_rehearsal_is_not_written`; на репетиции:
      `test_a181_rehearsal_takes_a_digest_as_well_as_a_label`,
      `test_rehearsal_label_not_on_the_machine_is_refused_before_changes`,
      `test_rehearsal_check_inside_up_refuses_other_image_forms`
- [x] A401 — первый `up --rehearsal`: образы прогона по метке без реестра (путь меток — ядром копии
      прогона от `origin` клона джобы), наложение, api здоров, значений в выводе нет (шаг CI, выше):
      `test_a401_first_rehearsal_takes_the_run_images_by_label_without_a_registry`,
      `test_a401_a188_a194_a190_three_rehearsals_in_order`,
      `test_a401_a188_a194_a190_red_on_each_judged_line_and_teardown_runs`,
      `test_a401_roots_refused_is_red_without_teardown`,
      `test_a401_origin_not_of_github_form_is_red_before_any_command`,
      `test_a401_git_reads_the_job_clone_and_names_its_failure`,
      `test_a401_live_up_takes_the_core_of_the_copy_of_the_run`,
      `test_a401_skips_outside_a_pull_request_in_words`,
      `test_a401_up_refused_before_the_stack_names_its_result_line`,
      `test_a401_up_without_result_line_is_red_with_its_last_stderr_line`; значения — помощником:
      строка красного — ответ маски, поиск значений в выводе и истории —
      `test_a183_red_line_of_up_is_the_answer_of_the_helper_mask`,
      `test_a183_helper_mask_refused_shows_no_line_and_names_its_code`,
      `test_a183_live_helper_leaks_names_values_of_the_server_file`,
      `test_a183_live_helper_mask_hides_values_in_a_line_to_print`,
      `test_a183_a420_live_helper_leaks_after_a_rehearsal_up_skips_the_image_refs`,
      `test_a183_a420_live_helper_mask_and_leaks_skip_only_the_two_image_names`,
      `test_a420_live_helper_read_prints_history_and_copies_without_writing`
- [x] A420 — строка «выкат» последним шагом `up`: каноническая запись, вне репетиции — только
      `<путь>@sha256:<64 знака>`, файл 600, корень копий на чистой машине — 700, прежние строки
      побайтно, других значений файла сервера в строке нет, «история не записана» с готовой строкой
      — код 1: `test_a420_deploy_line_written_last_in_the_canonical_form`,
      `test_a420_first_deploy_makes_the_backups_root_700_and_copy_null`,
      `test_a420_prior_lines_kept_byte_for_byte`,
      `test_a420_deploy_line_not_written_is_code_1_with_the_line_to_add`,
      `test_a420_no_server_file_values_in_the_history`
- [x] A421 — «отказ» и «обрыв» после первого изменения, без строки до него; сбой записи — строкой к
      ним; прежний выкат — в отказах и в обрыве:
      `test_a421_a190_refusal_after_changes_writes_the_refusal_line`,
      `test_a421_interrupt_after_changes_writes_the_break_line`,
      `test_a421_break_line_not_written_is_said_with_the_break`, `test_a421_no_line_before_changes`,
      `test_a421_refusal_after_changes_names_the_last_deploy_line`,
      `test_a421_refusal_line_not_written_is_said_with_the_refusal`
- [x] A422 — строгое чтение истории первым шагом `up`, до сверки входа и дерева: не свой файл,
      владелец, права, не UTF-8, не канонический вид, метка вне репетиции — отказ:
      `test_a422_broken_history_is_a_refusal_first`, `test_a422_history_file_rights_and_owner`,
      `test_a422_history_wider_than_600_by_any_one_bit`, `test_a422_history_not_a_regular_file`,
      `test_a422_backups_root_a_regular_file_is_a_refusal_not_a_crash`,
      `test_a422_history_read_before_the_input_check`
- [x] Разовый старт без тома базы — сверх плана, пробы Г и Д (decisions 2026-12-02T15:01Z):
      `test_fake_compose_run_makes_the_dependency_volume_as_on_the_runner`,
      `test_one_off_start_file_holds_only_the_depends_on_reset`,
      `test_three_compose_files_only_in_the_one_off_run`,
      `test_first_start_refused_on_a_first_deploy_leaves_no_db_volume`,
      `test_up_after_a_refused_first_start_is_a_first_deploy`
- [x] A23 — сканер трёх групп шаблонов `scan_diff.py` (правило LOGIC-10, «пояс машины», список
      фронта) против `af2100f` на индексе коммита сверки, как `lead/a23_clone.py`: добавленных строк
      5891, файлов A/M/R 36, сообщения 42 коммитов и сообщение коммита сверки — новых совпадений 0;
      «уже в main» — 4: строка A23 подписанных спек слово в слово есть в архиве main; даты только
      +0000 (2026-12-03T10:36:13Z)
