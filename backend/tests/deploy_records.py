"""Записи ответов внешних команд для подставного исполнителя скрипта выката (Ч1.6а).

«Разведка» — вид сервера по разведке 2026-11-20, собранный тимлидом с заменой имён, портов и
адресов (локальный документ вне git; docker 29.8.1): число контейнеров, проекты, сервисы,
состояния, здоровье, `RestartCount`, виды `StartedAt`, пределы памяти, порты на петле.
«Раннер» — docker 29.9.3 на машине исполнителя, 2026-11-20: JSON-форма ответа шаблона
`INSPECT` — ключи, их порядок, узлы `State`, `Config.Labels`, `HostConfig.PortBindings`; этого
разведка не снимала. Состояние остановленных миграций не снимал никто — оно в обоих видах.
Для `deploy.py check` (6а-3): строки `ss`, маршрутов и файлов compose соседа — разведка, блоки
8, 9 и 11 дословно с заменой; сети, тома и `docker compose config` — раннер, 2026-11-27 (docker
29.9.3, compose 5.7.1; на сервере — 29.8.1 и 5.5.1, сверено ведущей 2026-11-27).
"""

from __future__ import annotations

import hashlib
import ipaddress
import json

#: Разведка: дробная часть `StartedAt` — 6–9 знаков без хвостовых нулей; дни старта — разные.
FRACTIONS = (".152063244", ".09224642", ".610123")
DAYS = ("2026-10-09", "2026-10-30", "2026-11-12", "2026-11-18", "2026-11-19")
#: Разведка, блок 8: сервисы проекта соседа — (имя, контейнеров, предел памяти в байтах).
ALPHA = [("scaled", 16, 1610612736), *((f"svc-{s}", 1, 1610612736) for s in "abcd")]
ALPHA += [("svc-e", 1, 3221225472), ("svc-f", 1, 268435456), ("svc-g", 1, 268435456)]
ALPHA += [("api", 1, 1073741824), ("web", 1, 268435456), ("postgres", 1, 4294967296)]
ALPHA += [("redis", 1, 536870912)]
BETA = [(service, 1, 0) for service in ("web", "api", "svc-a", "svc-b", "postgres", "redis")]


def cid(name: str) -> str:
    """Id контейнера — 64 знака hex, как у `docker ps --no-trunc`; выдуман по имени."""
    return hashlib.sha256(name.encode()).hexdigest()


def inspect_line(
    name: str,
    project: str,
    *,
    status: str = "running",
    health: str | None = "healthy",
    started: str = "2026-11-18T09:12:09.152063244Z",
    memory: int = 0,
    ports: dict[str, list[dict[str, str]]] | None = None,
    image: str = "",
) -> str:
    """Строка ответа `docker container inspect --format <INSPECT>` — форма раннера: без пробелов,
    у узлов-карт ключи по алфавиту; `health=None` — узла `Health` нет."""
    running = status == "running"
    state: dict[str, object] = {"Dead": False, "Error": "", "ExitCode": 0, "OOMKilled": False}
    state |= {"FinishedAt": "0001-01-01T00:00:00Z" if running else "2026-11-18T09:12:40.512083117Z"}
    state |= {"Paused": False, "Pid": 4242 if running else 0, "Restarting": False}
    state |= {"Running": running, "StartedAt": started, "Status": status}
    if health:
        state["Health"] = {"FailingStreak": 0, "Log": [], "Status": health}
    service = name.removeprefix(f"{project}-").rsplit("-", 1)[0]
    labels = {"com.docker.compose.oneoff": "False", "com.docker.compose.project": project}
    labels |= {"com.docker.compose.service": service}
    node = {"id": cid(name), "name": "/" + name, "labels": labels if project else {}}
    node |= {"state": dict(sorted(state.items())), "restarts": 0, "memory": memory}
    # Образ — `{{json .Config.Image}}`: ссылка, по которой контейнер создан (проба
    # 2026-12-01T08:44:34Z, docker 29.9.3: «alpine:latest»).
    return json.dumps(node | {"ports": ports or {}, "image": image}, separators=(",", ":"))


def vary(line: str, **changes: object) -> str:
    """Та же запись с изменёнными полями: `started`, `restarts`, `health`, `id`."""
    raw = json.loads(line)
    paths = {"started": ("state", "StartedAt"), "health": ("state", "Health", "Status")}
    for change, value in changes.items():
        *parents, last = paths.get(change, (change,))
        node = raw
        for part in parents:
            node = node[part]
        node[last] = value
    return json.dumps(raw, separators=(",", ":"))


def loopback(host_port: str) -> dict[str, list[dict[str, str]]]:
    """Разведка: наружу опубликован только веб соседа, `127.0.0.1:P->80/tcp`; форма — раннер."""
    return {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": host_port}]}


def server_machine(
    alpha: str = "nb-alpha", beta: str = "nb-beta", ports: tuple[str, str] = ("9101", "9102")
) -> list[str]:
    """Сервер до выката (разведка, блок 8): 35 контейнеров двух проектов соседа — 33 запущены, у
    всех проверка здоровья и `RestartCount` 0; разовые миграции остановлены."""
    lines: list[str] = []
    for project, services, port in ((alpha, ALPHA, ports[0]), (beta, BETA, ports[1])):
        for service, count, memory in services:
            for replica in range(1, count + 1):
                at = len(lines)
                started = f"{DAYS[at % 5]}T09:12:{at:02d}{FRACTIONS[at % 3]}Z"
                web = loopback(port) if service == "web" else None
                name = f"{project}-{service}-{replica}"
                lines.append(inspect_line(name, project, started=started, memory=memory, ports=web))
        # Состояние остановленной миграции не снималось: у одной узел здоровья есть, у другой нет.
        health = "unhealthy" if project == beta else None
        lines.append(inspect_line(f"{project}-migrate-1", project, status="exited", health=health))
    return lines


#: Образ api прежнего выката — выдуман по виду ссылки файла сервера.
PRIOR_API = "ghcr.io/example-owner/ai-geo-audit-backend@sha256:" + "aa" * 32


def ours() -> list[str]:
    """Наш стек после выката — в снимок соседа не входит (форма — раннер)."""
    api = inspect_line("ai-geo-audit-api-1", "ai-geo-audit", image=PRIOR_API)
    return [api, inspect_line("ai-geo-audit-db-1", "ai-geo-audit")]


def listening(ports: tuple[str, str] = ("9101", "9102")) -> str:
    """Разведка, блок 8 (`ss -ltnH`): девять строк дословно, порты соседа заменены; ширина колонок
    плавает — разбирать по пробелам. Видов `*:P` и `[::1]:P` на сервере нет — их держат тесты."""
    rows = (
        "LISTEN 0      4096      127.0.0.54:53   0.0.0.0:*",
        "LISTEN 0      511          0.0.0.0:443  0.0.0.0:*",
        "LISTEN 0      4096         0.0.0.0:22   0.0.0.0:*",
        "LISTEN 0      511          0.0.0.0:80   0.0.0.0:*",
        "LISTEN 0      4096   127.0.0.53%lo:53   0.0.0.0:*",
        f"LISTEN 0      4096       127.0.0.1:{ports[1]} 0.0.0.0:*",
        f"LISTEN 0      4096       127.0.0.1:{ports[0]} 0.0.0.0:*",
        "LISTEN 0      4096            [::]:22      [::]:*",
        "LISTEN 0      511             [::]:80      [::]:*",
    )
    return "".join(f"{row}\n" for row in rows)


def web_listening(port: str, host: str = "127.0.0.1") -> str:
    """Строка `ss -ltnH` опубликованного порта web — вид строк разведки, блок 8."""
    return f"LISTEN 0      4096       {host}:{port} 0.0.0.0:*\n"


def compose_lines(
    alpha: str = "nb-alpha", beta: str = "nb-beta", ports: tuple[str, str] = ("9101", "9180")
) -> str:
    """Разведка, блок 11: строки портов файлов compose соседа на глубине 2 под `/srv` — вывод
    `find … -exec awk` разведки, блок 12 («путь: строка»); отступы и кавычки дословные, порты
    заменены. Объявленное умолчание у второго проекта не равно живому порту (`ss`)."""

    def web(port: str) -> str:
        return "${WEB_PORT:-" + port + "}"

    rows = [
        (alpha, "", f'      - "127.0.0.1:{web(ports[0])}:80"'),
        (alpha, ".dev", '    ports: ["5544:5432"]'),
        (alpha, ".dev", '    ports: ["6490:6379"]'),
        (beta, "", '      - "${WEB_BIND:-127.0.0.1}:' + web(ports[1]) + ':80"'),
        *((beta, ".dev", f'      - "{port}:{port}"') for port in ("5432", "6379", "8000", "5173")),
    ]
    return "".join(f"/srv/{name}/docker-compose{kind}.yml: {line}\n" for name, kind, line in rows)


def routes(subnets: tuple[str, str] = ("172.28.0.0/16", "172.29.0.0/16")) -> str:
    """Разведка, блок 9 (`ip route show`): четыре строки, в конце каждой — пробел; адреса и мосты
    заменены."""
    rows = [
        "default via 203.0.113.1 dev enp1s0 proto static onlink ",
        "172.17.0.0/16 dev docker0 proto kernel scope link src 172.17.0.1 linkdown ",
    ]
    for subnet, bridge in zip(subnets, ("br-0123456789ab", "br-ba9876543210"), strict=True):
        gateway = next(ipaddress.ip_network(subnet).hosts())
        rows.append(f"{subnet} dev {bridge} proto kernel scope link src {gateway} ")
    return "".join(f"{row}\n" for row in rows)


#: КиБ в ГиБ: `/proc/meminfo` считает в kB.
GIB_KB = 1 << 20


def meminfo(available_kb: int = 50 * GIB_KB) -> str:
    """`/proc/meminfo` — вид ядра Linux; числа выдуманы в пропорциях разведки, блок 12: доступно
    (`MemAvailable`) кратно больше свободного — кэш страниц."""
    rows = [("MemTotal", 64 * GIB_KB), ("MemFree", 14 * GIB_KB), ("MemAvailable", available_kb)]
    rows += [("Buffers", GIB_KB), ("Cached", 38 * GIB_KB), ("SwapTotal", 30 * GIB_KB)]
    return "".join(f"{name + ':':<15}{size:>9} kB\n" for name, size in rows)


#: Разведка, блок 10: `docker info --format '{{.DockerRootDir}}'` — каталог стандартный.
DOCKER_ROOT = "/var/lib/docker\n"


def network_line(name: str, project: str = "", subnet: str | None = None) -> str:
    """Строка ответа `docker network inspect --format <NETWORK_FORMAT>` — форма раннера: у сетей
    проекта compose — его метки по алфавиту; `ipam` — `null` у `host` и `none`."""
    labels: dict[str, str] = {}
    if project:
        labels = {
            "com.docker.compose.config-hash": cid(f"hash:{name}"),
            "com.docker.compose.network": name.partition("_")[2],
            "com.docker.compose.project": project,
            "com.docker.compose.version": "5.7.0",
        }
    ipam = None
    if subnet:
        ipam = [{"Subnet": subnet, "Gateway": str(next(ipaddress.ip_network(subnet).hosts()))}]
    node = {"id": cid(f"network:{name}"), "name": name, "labels": labels, "ipam": ipam}
    return json.dumps(node, separators=(",", ":"))


def networks(
    alpha: str = "nb-alpha",
    beta: str = "nb-beta",
    subnets: tuple[str, str] = ("172.28.0.0/16", "172.29.0.0/16"),
) -> list[str]:
    """Разведка, блоки 6–7: пять сетей — `bridge`, `host`, `none` и по сети на проект соседа, у
    каждой не больше одной подсети IPv4."""
    return [
        network_line("bridge", subnet="172.17.0.0/16"),
        network_line("host"),
        network_line("none"),
        network_line(f"{alpha}_default", alpha, subnets[0]),
        network_line(f"{beta}_default", beta, subnets[1]),
    ]


def volume_line(name: str, project: str = "") -> str:
    """Строка ответа `docker volume ls --format <VOLUME_FORMAT>` — форма раннера: метки проекта
    нет — пустая строка. Томов с нашим именем на сервере нет (разведка, блок 5)."""
    return json.dumps({"name": name, "project": project}, separators=(",", ":"))


#: Пределы памяти боевого наложения — как в `docker-compose.prod.yml` (тест сверяет с файлом).
LIMITS: dict[str, str | None] = {
    "api": "512m",
    "db": "1g",
    "migrate": "256m",
    "redis": "256m",
    "web": "128m",
}


def compose_config(limits: dict[str, str | None] | None = None) -> str:
    """Ответ `docker compose … config --no-interpolate --format json` на наши файлы — форма
    раннера: многострочный JSON с отступом 2; `mem_limit` — строка, как в файле; у сетей и тома
    — имена с именем проекта. Прочие ключи ответа проверке не нужны и опущены; `None` — у
    сервиса нет предела."""
    services = {
        name: {} if size is None else {"mem_limit": size}
        for name, size in (LIMITS if limits is None else limits).items()
    }
    nets = {key: {"name": f"ai-geo-audit_{key}"} for key in ("data", "edge", "front")}
    volumes = {"db-data": {"name": "ai-geo-audit_db-data"}}
    config = {"name": "ai-geo-audit", "networks": nets, "services": services, "volumes": volumes}
    return json.dumps(config, indent=2) + "\n"


#: `up` (6в-1): ответы `git` копии — проба 2026-11-30 около 08:25Z, git 2.52.0 на машине
#: исполнителя, временный репозиторий: `rev-parse HEAD` — 40 знаков hex и перевод строки;
#: `status --porcelain` — «XY путь», имя с пробелом в кавычках; `remote get-url origin` — адрес
#: и перевод строки, без `origin` — код 2; клон не того владельца — код 128 и «detected dubious
#: ownership» (`GIT_TEST_ASSUME_DIFFERENT_OWNER=1`). SHA и владелец выдуманы; путь — свой корень.
SHA = "a1b2c3d4" * 5
ORIGIN = "https://github.com/Example-Owner/ai-geo-audit"
DIRTY = ' M deploy/deploy.py\n?? "new file.txt"\n'
NO_ORIGIN = (2, "", "error: No such remote 'origin'\n")
DUBIOUS = (
    128,
    "",
    "fatal: detected dubious ownership in repository at '/srv/ai-geo-audit'\n"
    "To add an exception for this directory, call:\n\n"
    "\tgit config --global --add safe.directory /srv/ai-geo-audit\n",
)


#: Правила `--prod` (6в-1, срез 2): вывод `python -m ai_geo_audit.ops.stack_rules --prod` — проба
#: 2026-11-30 около 09:17Z на настоящем `compose config --no-interpolate` наших файлов (код 0), на
#: его копии с двумя порчами (код 1) и на вводе не JSON (код 2); в CI тот же итог — шаг A89.
RULES_OK = "итог: сервисов 5, правил 31, нарушений 0\n"
RULES_BAD = (
    "image-digest: сервис web — образ из реестра — не «имя:тег линии@sha256:…» из списка\n"
    "read-only: сервис api — корень на запись, а сервиса нет в исключениях\n"
    "image-from-server: сервис web — образ — не ${WEB_IMAGE:?…} из файла сервера\n"
    "итог: сервисов 5, правил 31, нарушений 3\n"
)
RULES_REFUSED = "отказ: ввод не JSON\n"
#: Ответы реестра на `docker pull` — раннер, прогон 46388132610 (джоба stack, 2026-11-30),
#: временный шаг среза 2: код и первая строка stderr, адрес под маской шага. Нет пакета — `denied`
#: и на метку, и на дайджест (приватный, по выводу, неотличим — вывод); у пакета нет метки или
#: дайджеста — `manifest unknown`; хост не разрешается — `dial tcp … no such host`.
PULL_DENIED = 'Error response from daemon: Head "<адрес>": denied\n'
PULL_UNKNOWN = "Error response from daemon: manifest unknown\n"
PULL_NO_HOST = (
    'Error response from daemon: Get "<адрес>": dial tcp: lookup <адрес> on 127.0.0.53:53: '
    "no such host\n"
)


def repo_digests(*refs: str) -> str:
    """Ответ `docker image inspect --format '{{json .RepoDigests}}'` — форма раннера: список
    `<путь>@sha256:<64>` без пробелов (прогон 46388132610, удачный pull метки)."""
    return json.dumps(list(refs), separators=(",", ":")) + "\n"


#: Образа на машине нет — `docker image inspect`: код 1 (проба 2026-11-30, docker 29.9.3).
NO_IMAGE = "Error response from daemon: No such image: {}\n"

#: `docker container inspect --format …` без Id — код 1, вывод пуст (местная проба
#: 2026-12-04T11:31:11Z, docker 29.9.3).
INSPECT_NO_ID = (
    "docker: 'docker container inspect' requires at least 1 argument\n\n"
    "Usage:  docker container inspect [OPTIONS] CONTAINER [CONTAINER...]\n\n"
    "See 'docker container inspect --help' for more information\n"
)


#: Разовый старт (6в-1, срез 2): `compose run --rm -T --no-deps … python -m
#: ai_geo_audit.ops.config_check <процесс>`. Годный — одна строка stdout (форма `ops.config_check`;
#: в CI — шаг A186 A189 оракула 6а-2; число имён выдумано). Отказ — stderr: строка процесса и по
#: строке на имя (формы `refusal.invalid_settings` и `startup_checks.check_startup`), перед ними —
#: шум compose (L184: годность — по stdout; форма шума не снималась — вывод).
def config_good(process: str, names: int) -> str:
    return f"Конфиг процесса «{process}» годен, режим prod: проверено имён: {names}\n"


COMPOSE_NOISE = " Network ai-geo-audit_data  Creating\n Network ai-geo-audit_data  Created\n"
CONFIG_INVALID = (
    COMPOSE_NOISE
    + "Процесс «migrate» не стартует, негодные настройки:\n"
    + "  DB_POOL_SIZE — Input should be less than or equal to 50\n"
)
CONFIG_PLACEHOLDER = (
    COMPOSE_NOISE
    + "Процесс «api» не стартует в боевом режиме:\n"
    + "  ALERT_TELEGRAM_BOT_TOKEN — стоит заглушка из .env.example — токен бота тревог\n"
)
#: Сеть с подключённым контейнером `docker network rm` не снимает — код 1 (текст выдуман: скрипт
#: судит только код).
NETWORK_BUSY = "Error response from daemon: network {} has active endpoints\n"


#: Тома db в итоговом конфиге — проба 2026-11-30T14:21:01Z (compose 5.7.1, наши файлы, тот же
#: вызов): том данных — `source` ключа тома, его имя — в `volumes` верхнего уровня; скрипт ролей —
#: `bind` без `source` в этом выводе.
DB_MOUNTS = [
    {"source": "db-data", "target": "/var/lib/postgresql/data", "type": "volume", "volume": {}},
    {
        "bind": {"create_host_path": True},
        "read_only": True,
        "target": "/docker-entrypoint-initdb.d/roles.sql",
        "type": "bind",
    },
]


def prod_config(db: str, redis: str) -> str:
    """Ответ `docker compose … --env-file /dev/null --profile '*' config --no-interpolate --format
    json` наших файлов — форма пробы 2026-11-30 (compose 5.7.1 на машине исполнителя): JSON с
    отступом 2; у db и redis — образ по дайджесту из файла, у migrate, api и web — `${…_IMAGE:?…}`;
    у db — тома, у тома данных — имя с именем проекта. Прочие ключи ответа шагу не нужны и
    опущены (в настоящем — абсолютные пути машины)."""
    own = {"backend": "${BACKEND_IMAGE:?образ бэкенда по дайджесту — пишет выкат}"}
    own["web"] = "${WEB_IMAGE:?образ фронта по дайджесту — пишет выкат}"
    services = {"db": {"image": db, "volumes": DB_MOUNTS}, "redis": {"image": redis}}
    services |= {name: {"image": own["backend"]} for name in ("migrate", "api")}
    services["web"] = {"image": own["web"]}
    volumes = {"db-data": {"name": "ai-geo-audit_db-data"}}
    config = {"name": "ai-geo-audit", "services": services, "volumes": volumes}
    return json.dumps(config, indent=2) + "\n"


#: Копия базы (6в-2а, срез 1) — проба П4 агента 2026-11-30T14:29:50Z (docker 29.9.3, compose 5.7.1,
#: образ db из файла compose): `exec -T db pg_dump -Fc` потоком в дескриптор файла 600 — код 0,
#: начало `PGDMP`; тот же вывод строкой с `errors="replace"` — 101 знак U+FFFD, байты не те.
#: Начало — запись пробы, хвост выдуман: все 256 значений байта, и CR, и не UTF-8.
DUMP = b"PGDMP" + bytes(range(256))
#: Отказ `pg_dump` — код 1, одна строка stderr (П4, 14:29:51Z: база, которой нет).
DUMP_REFUSED = (
    'pg_dump: error: connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed: '
    'FATAL:  database "nosuchdb" does not exist\n'
)
#: Чтение копии целиком `pg_restore -f /dev/null` со входом из файла (проба 2026-12-01T08:52:58Z,
#: postgres 16.15): целый архив — код 0, вывода нет; обрезок (60 %, 95 %, 99 %, минус 1 байт) —
#: код 1 и одна строка. `pg_dump --lock-wait-timeout=10s` при чужом замке (08:53:33Z) — код 1
#: через 10 с, две строки, файл пуст.
RESTORE_TRUNCATED = "pg_restore: error: could not read from input file: end of file\n"
DUMP_LOCKED = (
    "pg_dump: error: query failed: ERROR:  canceling statement due to statement timeout\n"
    "pg_dump: detail: Query was: LOCK TABLE public.t IN ACCESS SHARE MODE\n"
)
#: Ревизия — `psql -X -At` через сокет db (П2, 14:29:38Z): строка и перевод строки; таблицы
#: ревизий нет — код 1 и три строки stderr (П2, 14:30:13Z, имя таблицы в пробе выдуманное).
REVISION = "0003\n"
#: `alembic heads` образа backend разовым контейнером без сети (проба А 2026-12-03T12:46Z):
#: строка «<ревизия> (head)», код 0; на двух головах — обе строки, код 0. Номера — как у
#: `REVISION`, выдуманы.
HEADS = "0003 (head)\n"
HEADS_TWO = "0003 (head)\n0004 (head)\n"
REVISION_MISSING = (
    'ERROR:  relation "alembic_version_probe_missing" does not exist\n'
    "LINE 1: SELECT version_num FROM alembic_version_probe_missing\n"
    "                                ^\n"
)
#: Запуск прежнего db `compose start --wait --wait-timeout 180 db` у остановленного (П5-д,
#: 14:33:35Z): код 0, четыре строки stderr — пробел в начале и в конце; имя проекта — наше. Без
#: контейнера — код 1 и «<проект> is missing dependency db» (14:33:29Z), а простой `start db` —
#: код 0 и пустой вывод (14:32:53Z): поэтому «том есть, контейнера нет» — отказ до запуска.
START_DB = "".join(
    f" Container ai-geo-audit-db-1 {event} \n"
    for event in ("Starting", "Started", "Waiting", "Healthy")
)
#: Подъём db и redis `up -d --no-build --wait` — уже запущенные (П1, 14:33:48Z, compose 5.7.1):
#: код 0, строки «Running», «Waiting», «Healthy» в stderr; имя проекта — наше.
UP_BASE = "".join(
    f" Container ai-geo-audit-{service}-1 {event} \n"
    for event, services in (
        ("Running", "db redis"),
        ("Waiting", "db redis"),
        ("Healthy", "redis db"),
    )
    for service in services.split()
)
#: Вызов compose с наложением без BACKEND_IMAGE и WEB_IMAGE в окружении — проба
#: 2026-11-30T15:12:49Z (compose 5.7.1, наши оба файла, `config --format json` с выдуманным файлом
#: окружения): код 1, три строки stderr.
NO_IMAGES = (
    "error while interpolating services.api.image: required variable BACKEND_IMAGE is missing a "
    "value: образ бэкенда по дайджесту — пишет выкат\n"
    "error while interpolating services.migrate.image: required variable BACKEND_IMAGE is missing "
    "a value: образ бэкенда по дайджесту — пишет выкат\n"
    "error while interpolating services.web.image: required variable WEB_IMAGE is missing a "
    "value: образ фронта по дайджесту — пишет выкат\n"
)
#: Первый подъём db и redis — контейнеров и тома ещё нет (П5-б, 14:28:56Z, compose 5.7.1):
#: код 0, сеть, том и оба контейнера заводятся, ждут здоровья; имя проекта — наше.
UP_BASE_FIRST = "".join(
    f" {pair} \n"
    for pair in (
        "Network ai-geo-audit_data Creating",
        "Volume ai-geo-audit_db-data Creating",
        "Volume ai-geo-audit_db-data Created",
        "Network ai-geo-audit_data Created",
        *(
            f"Container ai-geo-audit-{s}-1 {e}"
            for e in ("Creating", "Created")
            for s in ("redis", "db")
        ),
        *(
            f"Container ai-geo-audit-{s}-1 {e}"
            for e in ("Starting", "Started")
            for s in ("redis", "db")
        ),
        *(
            f"Container ai-geo-audit-{s}-1 {e}"
            for e in ("Waiting", "Healthy")
            for s in ("db", "redis")
        ),
    )
)


#: Разовый migrate `run --rm --name ai-geo-audit-up-migrate migrate` (срез 3) — пробы агента
#: 2026-11-30 на наложении с json-file (compose 5.7.1): код 0, stdout пуст, в stderr — пять строк
#: compose и строки alembic JSON; первый проход — три «Running upgrade» (14:40:02Z), второй — без
#: них (14:40:05Z). Раннер (Compose v2.38.2, прогон 46440029653) — одна строка compose и две
#: alembic. Отказ `run` — проба 2026-12-01, у его записи.
def alembic(*messages: str) -> str:
    """Строки alembic в JSON боевого режима — вид пробы, время одно."""
    head = {"ts": "2026-11-30T14:40:05.199+0000", "level": "INFO"}
    head["logger"] = "alembic.runtime.migration"
    tail = {"request_id": "", "audit_id": ""}
    rows = (head | {"message": message} | tail for message in messages)
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


RUN_NOISE = "".join(
    f" Container ai-geo-audit-{pair} \n"
    for pair in (
        "db-1 Running",
        "db-1 Waiting",
        "db-1 Healthy",
        "up-migrate Creating",
        "up-migrate Created",
    )
)
PASS = ("Context impl PostgresqlImpl.", "Will assume transactional DDL.")
RUN_MIGRATE_FIRST = RUN_NOISE + alembic(
    *PASS,
    "Running upgrade  -> 0001, Начало цепочки ревизий: таблиц ещё нет, первые придут с Частью 3.",
    "Running upgrade 0001 -> 0002, Таблицы ключей сервисов и версий обычных настроек "
    "(Ч1.12а, A236).",
    "Running upgrade 0002 -> 0003, Таблицы справочника — редакции, строки проверок, пороги — и "
    "триггер их неизменности (Ч2.1, A300).",
)
RUN_MIGRATE_EMPTY = RUN_NOISE + alembic(*PASS)
RUN_MIGRATE_CI = " Container ai-geo-audit-db-1  Running\n" + alembic(*PASS)
#: Отказ `run` — проба 2026-12-01T10:54:44Z (docker 29.9.3, compose 5.7.1): `docker compose -p
#: c2a-probe -f docker-compose.yml -f docker-compose.prod.yml` и два файла пробы (журнал json-file,
#: портов нет) `--env-file /dev/null run --rm --name c2a-probe-up-migrate migrate`, пароль роли
#: миграций неверный; повтор в 10:54:50Z — те же байты. Код 1, stdout пуст, stderr — 183 строки:
#: пять compose, три сцепленные трассировки текстом, «Background…» и пустая. Здесь — compose,
#: первая строка трассировок и три последние (скрипт судит код, A183); имя проекта — наше.
#: Контейнера по имени после выхода нет: снят до выхода compose.
RUN_MIGRATE_FAILED = RUN_NOISE + (
    "Traceback (most recent call last):\n"
    "sqlalchemy.exc.DBAPIError: (sqlalchemy.dialects.postgresql.asyncpg.Error) password "
    'authentication failed for user "audit_migrate"\n'
    "(Background on this error at: https://sqlalche.me/e/21/dbapi)\n\n"
)
#: Отказ `run` на ревизии, которой нет в образе (живой сбой 6в-2б; решение ведущей 2026-11-30, (а)):
#: проба Б — временный шаг джобы `stack`, CI 46852584626 на `564fa91`, 2026-12-02T09:36:31Z (docker
#: 28.0.4, compose v2.38.2), свой проект `c2b-probe` на наложении, ревизия `ffffffffffff`
#: суперпользователем через сокет db. Код 255 за 1,9 с; stdout — одна строка `FAILED: …`; stderr —
#: compose, две строки INFO и строка ERROR alembic журналом JSON, пустая строка; имя проекта —
#: наше. Код 255 — и на машине исполнителя (проба A, 09:21:36Z, compose v5.7.1); контейнера по
#: имени после выхода нет — снят `--rm`.
RUN_MIGRATE_UNKNOWN_OUT = "FAILED: Can't locate revision identified by 'ffffffffffff'\n"
UNKNOWN_ERROR = (
    json.dumps(
        {
            "ts": "2026-12-02T09:36:31.563+0000",
            "level": "ERROR",
            "logger": "alembic.util.messaging",
            "message": "Can't locate revision identified by 'ffffffffffff'",
            "request_id": "",
            "audit_id": "",
        },
        ensure_ascii=False,
    )
    + "\n"
)
RUN_MIGRATE_UNKNOWN = (
    " Container ai-geo-audit-db-1  Running\n" + alembic(*PASS) + UNKNOWN_ERROR + "\n"
)
#: `sudo -n journalctl -o cat --no-pager -t ai-geo-audit-migrate --since <правка>` на раннере — та
#: же проба Б: код 0, 11 строк — журнал JSON удачного и упавшего запуска и последней строкой
#: «FAILED: …» (подсказка журнала 6в-2а читает вывод упавшего разового migrate). Здесь — строки
#: упавшего; время строк INFO — общее записей alembic.
JOURNAL_MIGRATE = alembic(*PASS) + UNKNOWN_ERROR + RUN_MIGRATE_UNKNOWN_OUT
#: Метка `com.docker.compose.project.config_files` контейнера, поднятого с двумя `-f`, — проба В
#: (CI 46881974326 на `edda304`, 2026-12-02T12:31:55Z, docker 28.0.4, compose v2.38.2): абсолютные
#: пути через запятую без пробела, основной файл первым; здесь — корень сервиса машины джобы.
CONFIG_FILES = "/srv/ai-geo-audit/docker-compose.yml,/srv/ai-geo-audit/docker-compose.prod.yml"
#: Безымянный том redis после пересоздания контейнера — та же проба: после `down -v` остался,
#: метки — только `{"com.docker.volume.anonymous":""}`, фильтр по метке проекта его не видит; имя —
#: 64 знака hex (здесь выдумано).
ANONYMOUS_VOLUME = "a9b7aa37" * 8
#: Подъём `up -d --no-build --wait` (срез 3): второй `up` того же — Id прежние, migrate — пустой
#: проход (П3, 14:35:04Z, compose 5.7.1, 22 строки; так же у раннера, «up 2», прогон 46440029653);
#: упавший migrate внутри `up` — код 1 (П5-е, 14:35:55Z).
UP_STACK_SECOND = "".join(
    f" Container ai-geo-audit-{pair} \n"
    for pair in (
        "redis-1 Running",
        "api-1 Running",
        "web-1 Running",
        "db-1 Running",
        "db-1 Waiting",
        "db-1 Healthy",
        "migrate-1 Starting",
        "migrate-1 Started",
        "migrate-1 Waiting",
        "migrate-1 Exited",
        "api-1 Waiting",
        "api-1 Healthy",
        "redis-1 Waiting",
        "migrate-1 Waiting",
        "api-1 Waiting",
        "web-1 Waiting",
        "db-1 Waiting",
        "migrate-1 Exited",
        "api-1 Healthy",
        "web-1 Healthy",
        "db-1 Healthy",
        "redis-1 Healthy",
    )
)
UP_STACK_FAILED = "".join(
    f" Container ai-geo-audit-{pair} \n"
    for pair in (
        "db-1 Running",
        "redis-1 Running",
        "api-1 Running",
        "web-1 Running",
        "migrate-1 Recreate",
        "migrate-1 Recreated",
        "db-1 Waiting",
        "db-1 Healthy",
        "migrate-1 Starting",
        "migrate-1 Started",
        "migrate-1 Waiting",
    )
) + (
    ' Container ai-geo-audit-migrate-1 Error service "migrate" didn\'t complete successfully: '
    'exit 1\nservice "migrate" didn\'t complete successfully: exit 1\n'
)
#: db не стал здоров — код 1 (текст выдуман: скрипт судит только код).
UP_BASE_FAILED = " Container ai-geo-audit-db-1 Waiting \ncontainer ai-geo-audit-db-1 is unhealthy\n"
#: Скрипт ролей командой README на поднятом томе (П5-в, 14:29:16Z): код 0, 30 строк stdout,
#: stderr пуст; отказ по `lock_timeout` (П7, 14:32:30Z) — код 3, одна строка stderr без значения.
ROLES_OK = (
    'You are now connected to database "audit" as user "audit".\n'
    "SET\nSET\nSET\nBEGIN\nSET\n pg_advisory_xact_lock \n-----------------------\n \n(1 row)\n\n"
    "ALTER ROLE\nALTER ROLE\nREASSIGN OWNED\nALTER DATABASE\nALTER SCHEMA\n"
    + "REVOKE\n" * 4
    + "ALTER DEFAULT PRIVILEGES\n" * 4
    + "REVOKE\nALTER DEFAULT PRIVILEGES\nALTER DEFAULT PRIVILEGES\nGRANT\nGRANT\nCOMMIT\n"
)
#: Скрипт ролей на входе `psql -f -`: приставка ошибки — `psql:<stdin>:N:` (проба
#: 2026-12-01T10:01:26Z, образ db: код 3 и «psql:<stdin>:2: ERROR:  division by zero»); текст отказа
#: по замку — проба 7.
ROLES_LOCK_TIMEOUT = "psql:<stdin>:37: ERROR:  canceling statement due to lock timeout\n"
#: db не стал здоров за предел — код 1 (текст выдуман: скрипт судит только код).
START_UNHEALTHY = (
    " Container ai-geo-audit-db-1 Waiting \ncontainer ai-geo-audit-db-1 is unhealthy\n"
)


def git_answers() -> dict[str, tuple[int, str, str]]:
    """Копия на SHA, чистая, `origin` — адрес GitHub: код, вывод и ошибки по виду команды."""
    return {
        "rev-parse": (0, SHA + "\n", ""),
        "status": (0, "", ""),
        "remote": (0, ORIGIN + "\n", ""),
    }
