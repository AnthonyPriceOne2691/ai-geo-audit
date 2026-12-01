# Active delivery status

- **slug:** ch1-04d-buttons
- **stack:** delivery@2.30, cqg@3.30, okf@absent
- **stack-selftest:** external (корень проекта, вне git: копии из ~/Documents/Prepare @ 212443d)
- **class:** M
  <!-- Класс — фича на 1–2 дня (§2.2): кнопки темой, один срез, около 785 строк по мере плана;
       новых пакетов и сетевого кода нет — как у Ч1.4а, Ч1.4б и «Схемы». Приёмка — вторая
       проверяющая (полоса третьей). -->
- **kind:** feature
- **repro_test:** n/a reason=не bugfix
- **diagnosis:** n/a reason=не bugfix
- **phase:** plan
  <!-- Полоса фронта — слово владельца 2026-11-26T08:53:28Z на список ведущей: «Схема» → В1б →
       «Клиент API и связь» → 4г. Черновики 4г — исполнитель 2026-11-19; освежены 2026-11-30 поверх
       «Клиента API» (`5c4d8cb`) и 2026-12-01 на main `8be4cf6`, после его слияния (№42). Спека
       `07e075230db9` и план `d03263e65a34` — побайтно черновики копии исполнителя; показ —
       `docs/deliveries/ch1-04d-sign-show.md` (`2f66ca12a940`). Подпись владельца и окно подписи
       необратимого вносит ведущая. Код — после подписи. -->
- **builder:** agent:front-session
- **verifier:** agent:reviewer2-session
- **human_ok_spec:** yes (by=human:owner at=2026-12-01T15:24Z)
- **human_ok_plan:** yes (by=human:owner at=2026-12-01T15:24Z)
  <!-- Слово владельца 2026-12-01T15:24:01Z — подпись 4г на показ ведущей
       (`docs/deliveries/ch1-04d-sign-show.md`, `2f66ca12a940`), вершина `db33644`: спека
       `07e075230db9` (212 строк), план `d03263e65a34` (269 строк); примеры F40–F46, F50 и A23,
       чтение F15 и F11 Ч1.4б (F50) — этой же подписью. Новых пакетов нет — строк
       `new_dependency` нет. Окно подписи необратимого — тем же словом, запускает ведущая. -->
- **shape-oracles:** cqg-deployed
  <!-- TS-половины гейтов — с В1б: она в main раньше этой поставки. -->
- **behavior-oracles:** tests-present — Vitest и jsdom: стили кнопок текстом, волна, тема (F40, F45 по размерам xs–xl, F15 и F50); проба рамки, нажатия и волны в Chrome без окна, доказанная порчей (F41–F43); снимки в обеих схемах (F46)
- **artifact_oracle:** frontend/scripts/check-dist.mjs
- **ci-oracles:** deployed
  <!-- Джоба `frontend` В1б на каждом запросе. -->
- **worktree:** .claude/worktrees/smoke-run
  <!-- Копия — решение ведущей; новую копию в общем `.claude/worktrees/` изолированная сессия
       исполнителя не заводит. -->
- **parallel_sessions:** manual-deploy
- **hooks:** not-deployed
- **blockers:** none
- **waivers:** none
- **runtime_paths:** frontend/
  <!-- Отклик кнопок видит только исполнение — проба рамки, нажатия и волны в Chrome без окна и
       снимки; сервер разработки — `frontend/vite.config.ts`. -->
- **irreversible_surfaces:** публикация репозитория (публичный GitHub — создание и push), выкат на общий сервер, любая трата на платных сервисах, выпуск отчёта клиенту
  <!-- Строка — как в `delivery/CONSTITUTION.md`. Подпись объявления — окном
       `scripts/sign_irreversible.sh` касанием владельца, после слова на спеку. -->
- **model_surface:** n/a reason=модель продукт не вызывает; поверхность объявляется с первым вызовом модели — волна В3 (§14)
- **rule_enforcers:** n/a reason=model_surface не объявлена
- **canon_drift_waiver:** no
- **baseline_growth_waiver:** no
- **observability:** 1
- **observe_signal:** первый прогон CI после слияния — джоба `frontend` зелёная: тесты кнопок, волны и темы (F40–F46, F50, F15 Ч1.4б), гейт порч TS по `theme.ts`, волне и заглушке — не ниже порога; на заглушке — образцы трёх видов и «Спросить ещё раз» обычной кнопкой в обеих схемах; при «меньше движения» кнопки не движутся
- **observe_until:** pending — назначается на сдаче
- **circuit_breakers:** max_loc_diff=2500 max_files_touched=50
  <!-- Предел 2500 строк вместе с тестами и 50 файлов — слова владельца 2026-11-19T14:26Z и
       14:36Z; сказать ведущей до коммита — мера выше 1000 (план). -->
