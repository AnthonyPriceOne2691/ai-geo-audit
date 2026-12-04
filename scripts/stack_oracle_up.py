"""Шаг оракула «живой подъём» (6в-2б, срез 3; A401; A188; A194, первая строка; A190, вторая):
три настоящих `deploy.py up --rehearsal` от root на машине джобы `stack`, пока образы прогона живы,
— только на запросе на слияние (decisions). Корни сервера, файл владельца, чтение файлов root и
уборку корней ведёт помощник `deploy_check_live.py`; образы прогона — под метками `docker tag`
`<путь>:<SHA>` (расхождение 10): путь — ядром выката от `origin` клона джобы. Первый `up` — первый
выкат на чистой машине, второй — повтор того же SHA, третий — на ревизии, которой нет в образе.
С 6в-3 `up` кончается сверкой: у первого и второго итог сверки судится и стоит в строке шага (A190,
первая строка). Значения — окружением; в строке шага — числа, коды и имена (A183).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from stack_oracle_check import DEPLOY, HELPER, INCOMING, OWNER, free_slot, must, root, sudo
from stack_oracle_compose import StepError, slot, tag, web_address

if TYPE_CHECKING:
    from stack_oracle import Run

#: Клон джобы: в копии прогона `.git` — канарейка (A61), в копии от root `git` откажет.
CLONE = Path(__file__).resolve().parents[1]
PROJECT, SERVICE = "ai-geo-audit", "/srv/ai-geo-audit"
NAMES = tuple(f"{PROJECT}-{service}-1" for service in ("api", "web", "db", "redis"))
FILES, OVERLAY = "com.docker.compose.project.config_files", "docker-compose.prod.yml"
REVISION = "SELECT version_num FROM alembic_version"
#: Строки контейнера, которого нет: Id, здоровья и файлов compose нет.
ABSENT = ("", "", "")
STATE = "{{.Name}} {{.Id}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}} "
STATE += "{{json .Config.Labels}}"
#: Ревизия, которой нет в образе, и ответ alembic на неё (пробы A и Б, decisions 6в-2б).
FAKE = "ffffffffffff"
FAILED = f"FAILED: Can't locate revision identified by '{FAKE}'"
#: Ревизию ставит шаг, как в пробе Б, — суперпользователем через сокет db.
PLANT = "UPDATE alembic_version SET version_num = 'ffffffffffff'"
SQL = 'psql -X -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c'
#: Предел одного `up` — свой у помощника, а не 300 с `check` (план, «Пределы»).
UP_LIMIT = 1200
FIRST = "копия базы: базы нет — копии нет: первый выкат"
#: Итог сверки `up` (6в-3): девять строк, красных нет; живьём — в строке шага (verify-report, L34).
VERIFIED = "сверено строк: 9, красных: 0"
DONE = ("разовый migrate: код 0", VERIFIED, "стек поднят, сверка — ок", "итог: ок")


def git(*argv: str) -> str:
    """`git` клона джобы только читает."""
    try:
        done = subprocess.run(  # noqa: S603 — список без оболочки
            ["git", "-C", str(CLONE), *argv],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as failure:
        raise StepError(f"git {argv[0]}: {type(failure).__name__}") from None
    if done.returncode:
        raise StepError(f"git {argv[0]}: код {done.returncode}")
    return done.stdout.strip()


def run_labels(run: Run, core: ModuleType) -> tuple[str, dict[str, str]]:
    """SHA клона джобы и метки образов прогона `<путь>:<SHA>`; метки — в образах прогона: их
    снимет и уборка оракула."""
    sha = git("rev-parse", "HEAD")
    try:
        paths = core.image_paths(git("remote", "get-url", "origin"))
    except core.RefusedError as refused:
        raise StepError(f"адрес origin клона: {refused}") from None
    images = {"BACKEND_IMAGE": f"{paths[0]}:{sha}", "WEB_IMAGE": f"{paths[1]}:{sha}"}
    for source, label in zip((run.image, tag(run, "web")), images.values(), strict=True):
        run.docker.images.append(label)
        run.docker("image", "tag", source, label, limit="docker")
    return sha, images


def stack(run: Run) -> dict[str, tuple[str, str, str]]:
    """Контейнеры api, web, db и redis: Id, здоровье и файлы compose — метка `config_files`.
    Контейнера нет — нет и строки: `docker inspect` отвечает кодом 1, найденные — в выводе."""
    found = {}
    out = run.docker("inspect", "--format", STATE, *NAMES, limit="docker", check=False)
    for row in out.splitlines():
        name, ident, health, labels = row.split(" ", 3)
        found[name.lstrip("/")] = (ident, health, str(json.loads(labels).get(FILES, "")))
    return found


def database(run: Run, query: str) -> str:
    """Запрос суперпользователем через сокет db — как `up` читает ревизию рядом с копией."""
    command = ("exec", f"{PROJECT}-db-1", "sh", "-c", f'{SQL} "{query}"')
    return run.docker(*command, limit="docker").strip()


def files() -> tuple[list[dict[str, Any]], list[list[Any]]]:
    """Строки истории и копии — файлы 600 root, их читает помощник."""
    done = sudo(HELPER, "read")
    must(done, "чтение истории и копий")
    found = json.loads(done.stdout)
    return [json.loads(row) for row in found["history"]], found["copies"]


def up(sha: str, said: list[str]) -> tuple[int, list[str], str]:
    """`deploy.py up --rehearsal` того же SHA: код, строки без времени и строка итога (нет её —
    последняя строка stderr); вывод — в `said`."""
    done = sudo(DEPLOY, "up", "--rehearsal", sha, limit=UP_LIMIT)
    said.append(done.stdout + done.stderr)
    rows = [line.split(" ", 1)[-1] for line in done.stdout.splitlines()]
    last = next((row for row in reversed(rows) if row.startswith("итог: ")), "")
    return done.returncode, rows, last or (done.stderr.strip().splitlines() or ["вывода нет"])[-1]


def shown(line: str) -> str:
    """Строка вывода `up` для красного — значения файла сервера под маской помощника (A183)."""
    done = sudo(HELPER, "mask", data=line)
    return (
        done.stdout.strip() if not done.returncode else f"строка не показана: код {done.returncode}"
    )


def ran(label: str, code: int, last: str) -> None:
    """Код `up` не 0 — красное сразу, его строкой итога: контейнеры сверяются только после кода 0
    (разбор третьей к CI 46888987134)."""
    if code:
        raise StepError(f"{label}: код {code}; {shown(last)}")


def gone(state: dict[str, tuple[str, str, str]], names: tuple[str, ...] = NAMES) -> list[str]:
    return [f"{name}: нет контейнера" for name in names if name not in state]


def verdict(label: str, wrong: list[str]) -> None:
    if wrong:
        raise StepError(f"{label}: {'; '.join(wrong)}")


def first_up(run: Run, sha: str, images: dict[str, str], said: list[str]) -> dict[str, Any]:
    """A401; A188, вторая строка: первый выкат — копии нет, стек на боевом наложении, api
    здоров (вход ролью сервиса по паролям `env-init`), migrate — код 0; одна строка «выкат»."""
    code, rows, last = up(sha, said)
    ran("первый up", code, last)
    wrong = [f"нет «{text}»" for text in (FIRST, *DONE) if text not in rows]
    state = stack(run)
    wrong += gone(state)
    wrong += [f"{n}: не на наложении" for n in NAMES if n in state and OVERLAY not in state[n][2]]
    wrong += [] if state.get(NAMES[0], ABSENT)[1] == "healthy" else ["api не здоров"]
    history, copies = files()
    want = {"outcome": "выкат", "copy": None, "backend": images["BACKEND_IMAGE"]}
    want |= {"web": images["WEB_IMAGE"]}
    if [{key: row.get(key) for key in want} for row in history] != [want] or copies:
        wrong.append(f"история — не одна строка «выкат» с метками, без копии: строк {len(history)}")
    verdict("первый up", wrong)
    return {"state": state, "revision": database(run, REVISION)}


def second_up(run: Run, sha: str, before: dict[str, Any], said: list[str]) -> None:
    """A194, первая строка; A188, первая: повтор того же SHA — Id прежние, ревизия прежняя,
    копия новая, 600 и начало `PGDMP`; вторая строка «выкат» — с её каталогом."""
    code, rows, last = up(sha, said)
    ran("второй up", code, last)
    wrong = [f"нет «{text}»" for text in DONE if text not in rows]
    state, ids = stack(run), before["state"]
    wrong += gone(state)
    wrong += [f"{n}: Id сменился" for n in NAMES if n in state and state[n][0] != ids[n][0]]
    wrong += [] if database(run, REVISION) == before["revision"] else ["ревизия сменилась"]
    history, copies = files()
    if len(copies) != 1 or copies[0][1:] != ["600", True]:
        wrong.append(f"копия — не одна, 600 и PGDMP: копий {len(copies)}")
    elif len(history) != 2 or history[-1].get("copy") != copies[0][0]:
        wrong.append(f"история — у второй строки не каталог копии: строк {len(history)}")
    verdict("второй up", wrong)


def third_up(run: Run, sha: str, before: dict[str, Any], said: list[str]) -> str:
    """A190, вторая строка: на ревизии, которой нет в образе, — отказ разового migrate с кодом;
    Id api прежний, api здоров, ревизия прежняя выдуманная, копия новая, строка «отказ», в выводе
    — прежний выкат; журнал migrate читается (`journalctl`, подсказка 6в-2а)."""
    database(run, PLANT)
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    code, rows, last = up(sha, said)
    refusal = last if last.startswith("итог: отказ — разовый migrate: код ") else ""
    if code != 1 or not refusal:
        raise StepError(f"третий up: код {code}, отказа migrate нет; {shown(last)}")
    back = f"прежний выкат — {sha[:12]}; вернуть дерево — git checkout --detach {sha}"
    wrong = [] if back in rows else ["нет «прежний выкат» первых up"]
    state = stack(run)
    api = state.get(NAMES[0], ABSENT)
    if absent := gone(state, NAMES[:1]):
        wrong += absent
    else:
        wrong += [] if api[0] == before["state"][NAMES[0]][0] else ["Id api сменился"]
        wrong += [] if api[1] == "healthy" else ["api не здоров"]
    wrong += [] if database(run, REVISION) == FAKE else ["ревизия — не выдуманная"]
    history, copies = files()
    wrong += [] if len(copies) == 2 else [f"новой копии нет: копий {len(copies)}"]
    outcome = history[-1].get("outcome") if history else None
    if outcome != "отказ" or len(history) != 3:
        wrong.append(f"строк истории {len(history)}, последняя — {outcome}")
    tail = ("journalctl", "-o", "cat", "--no-pager", "-t", f"{PROJECT}-migrate", "--since", since)
    journal = root(*tail)
    if FAILED not in journal.stdout:
        wrong.append(f"journalctl: код {journal.returncode}, строки ошибки migrate нет")
    verdict("третий up", wrong)
    return refusal.removeprefix("итог: отказ — ").split(" — ", 1)[0]


def volumes(run: Run) -> set[str]:
    return set(run.docker("volume", "ls", "-q", limit="docker", check=False).split())


def teardown(run: Run, images: dict[str, str], start: set[str]) -> list[str]:
    """Уборка и на красном: стек — `down -v` от root с образами окружением (после упавшего
    первого `up` файл сервера их не знает); тома — по разнице с началом шага: безымянный том
    redis после пересоздания — без метки проекта, `down -v` его не снимает (проба В); корни —
    помощником; чего не снято — имена."""
    named = [a for kind in ("", ".prod") for a in ("--file", f"{SERVICE}/docker-compose{kind}.yml")]
    head = ("docker", "compose", "--project-name", PROJECT, *named)
    left = ["стек"] if root(*head, "down", "-v", "--remove-orphans", env=images).returncode else []
    for volume in sorted(volumes(run) - start):
        run.docker("volume", "rm", volume, limit="docker", check=False)
    left += ["тома"] if volumes(run) - start else []
    return left + (["корни"] if sudo(HELPER, "clean").returncode else [])


def step_live_up(run: Run, core: ModuleType) -> str:
    """Живой подъём: корни, `env-init`, файл владельца, три `up` репетиции, поиск значений,
    уборка — и на красном; причина красного до уборки не теряется."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return "пропуск: не машина CI — шаг пишет в /srv и /etc от root"
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        return "пропуск: не запрос на слияние — живой подъём только на запросе (decisions)"
    neighbor, (port, subnet) = slot(run)[0], free_slot(run, "up")
    sha, images = run_labels(run, core)
    start = volumes(run)  # машина джобы — одноразовая: новые тома за шаг — его (проба В)
    must(sudo(HELPER, "roots", env={"NB_DECLARED_PORT": str(neighbor)}), "корни сервера")
    red, said = "", list[str]()
    try:
        must(sudo(DEPLOY, "env-init"), "env-init")
        values = OWNER | {"WEB_PORT": str(port), "FRONT_SUBNET": subnet}
        values |= {"WEB_ADDRESS": web_address(subnet)}
        values |= {"NEIGHBOR_HEALTH_URLS": f"http://127.0.0.1:{neighbor}/"}
        must(sudo(HELPER, "owner", env=values), "файл владельца")
        must(sudo(DEPLOY, "put-secret", INCOMING), "put-secret")
        before = first_up(run, sha, images, said)
        second_up(run, sha, before, said)
        refusal = third_up(run, sha, before, said)
        leaks = sudo(HELPER, "leaks", data="\n".join(said))
        must(leaks, "поиск значений")
        if leaks.stdout.strip() != "0":
            raise StepError(f"значения в выводе, истории или журнале хода: {leaks.stdout.strip()}")
    except StepError as failure:
        red = f"{failure}; "
        raise
    finally:
        if left := teardown(run, images, start):
            raise StepError(f"{red}уборка: не снято — {', '.join(left)}")
    return (
        f"три up репетиции: первый — копии нет, стек на наложении, api здоров, {VERIFIED}; второй "
        f"— Id {len(NAMES)} прежние, ревизия прежняя, копия 600 и PGDMP, {VERIFIED}; третий — "
        f"{refusal}, Id api прежний, ревизия {FAKE}, копий 2, строка «отказ», журнал migrate — "
        "строка ошибки; значений в выводе и истории 0"
    )
