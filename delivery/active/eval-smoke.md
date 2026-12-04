# Eval smoke — Ч4.2 «robots.txt и темп обхода»

Derived from spec acceptance. Run during verify. Числа прогонов — `verify-report.md`; здесь — чем
держится каждый пример. Тесты — без сети наружу (запрет сети тестов A30): Сайт подменой внутреннего
транспорта клиента Ч4.1а, ложный DNS; паузы и сроки — 0,1–0,5 с с рамкой времени; в CI — джоба
`tests`.

- [ ] A440 — разбор адреса без исключений: битые — `None`, годный — как `urlsplit`, `clean_url`
      (`test_net_url_parts.py`)
- [ ] A441 — своя группа и группа `*`, имя целиком, слияние групп (`test_crawl_robots.py`)
- [ ] A442 — длина правила, ничья — `Allow`, `*` и `$`, пустой `Disallow`, `/robots.txt`
      (`test_crawl_robots.py`)
- [ ] A443 — проценты пути и образца, `%2F`, `%2A` (`test_crawl_robots_match.py`)
- [ ] A444 — концы строк и BOM, комментарии и чужие поля, правило вне группы, `Sitemap`,
      `Crawl-delay`, предел разбора (`test_crawl_robots.py`)
- [ ] A445 — правила для чужих имён: `for_agent` (`test_crawl_robots.py`)
- [ ] A446 — исходы чтения по кодам и ошибкам, перенаправления, обрезка
      (`test_crawl_robots_read.py`)
- [ ] A447 — повтор с паузой и число попыток (`test_crawl_robots_read.py`)
- [ ] A448 — имя робота и строка User-Agent, настройки с краями с обеих сторон, проверка настроек
      (`test_crawl_settings.py`, `test_config.py`)
- [ ] A449 — «без robots.txt»: запретов нет, `Crawl-delay` и отметка на месте
      (`test_crawl_robots_read.py`)
- [ ] A450 — пауза по режиму и `Crawl-delay`, исход (б): `Crawl-delay` — только в экономном режиме;
      замедление (`test_crawl_pace.py`)
- [ ] A451 — образец с перебором: рамка времени на путь и на тысячу (`test_crawl_robots_match.py`)
- [ ] A452 — предел адреса целиком с перенаправлениями — `ChainDeadlineError`
      (`test_crawl_robots_read.py`)
- [ ] Живой шаг — нет до Ч4.1б: сети наружу у воркера нет; чтение robots.txt настоящего тестового
      сайта (ТЗ:502) из воркера стека — строкой сюда, когда Ч4.1б в main (вывод плана)
- [ ] A23 — скан по новым и изменённым файлам
