"""Шаг оракула «живой подъём» (6в-2б, срез 3; A401; A188; A194, первая строка; A190, вторая):
`scripts/stack_oracle_up.py` без root и без Docker. Вывод трёх `deploy.py up --rehearsal` —
настоящий: ядро на подставной машине тестов выката, его история и копии — на временных корнях,
ответ `read` — настоящего помощника по ним; ответы docker, базы и журнала — записями проб (Б и В).
Прогон — в CI."""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import dbtools
import deploy_records as rec
import pytest
from deploy_fakes import make_ctx, tool
from test_deploy_check_live import load_helper
from test_deploy_raise import stack_ctx
from test_deploy_up import TAGGED

sys.path.insert(0, str(dbtools.ROOT / "scripts"))
compose_mod = importlib.import_module("stack_oracle_compose")
#: Модуль шага — грузится в фикстуре: до кода тесты краснеют на утверждении, а не на импорте
#: при сборе (L199).
STEP = dbtools.ROOT / "scripts" / "stack_oracle_up.py"
NAMES = tuple(f"ai-geo-audit-{service}-1" for service in ("api", "web", "db", "redis"))
LABEL = "com.docker.compose.project.config_files"
#: Ревизия, которой нет в образе, — пробы A и Б; её ставит шаг до третьего `up`.
FAKE = "ffffffffffff"
PLANT = "UPDATE alembic_version SET version_num = 'ffffffffffff'"
FIRST = "копия базы: базы нет — копии нет: первый выкат"
#: Итог сверки в конце `up` (6в-3) — судят первый и второй, он же — в строке шага.
VERIFIED = "сверено строк: 9, красных: 0"

NAME = "ai-geo-audit-oracle-0123456789"
#: Порт и подсеть стека прогона — сосед шага; чистые — свои у шага (ряд A82 от его имени).
PORT, SUBNET, CLEAN_PORT, CLEAN_SUBNET = 18123, "172.16.0.32/28", 18140, "172.16.1.0/28"
ORIGIN = "https://github.com/Example-Owner/ai-geo-audit"
IDS = {name: f"{index:064x}" for index, name in enumerate(NAMES, 1)}
#: Метка `config_files` с двумя `-f` и безымянный том redis без метки проекта — проба В.
FILES, LEFT = rec.CONFIG_FILES, rec.ANONYMOUS_VOLUME
#: Том стека прогона — был до шага: уборка шага его не трогает.
ORACLE_VOLUME = f"{NAME}_db-data"
#: Метка значения файла сервера в строке красного: подставной `mask` меняет её, как помощник.
MARKED = "value-marked-for-mask"
#: Предупреждение `sudo` в stderr при коде 0: stderr `up` — тоже во входе поиска значений.
SUDO_WARNING = "sudo: unable to resolve host runnervm: Name or service not known"
#: Каталог копии, которой у первого выката быть не должно.
COPY = f"20261202T000000000000Z-{rec.SHA[:12]}"
DOWN = (
    "docker",
    "compose",
    "--project-name",
    "ai-geo-audit",
    "--file",
    "/srv/ai-geo-audit/docker-compose.yml",
    "--file",
    "/srv/ai-geo-audit/docker-compose.prod.yml",
    "down",
    "-v",
    "--remove-orphans",
)
LINE = (
    f"три up репетиции: первый — копии нет, стек на наложении, api здоров, {VERIFIED}; второй — Id "
    f"4 прежние, ревизия прежняя, копия 600 и PGDMP, {VERIFIED}; третий — разовый migrate: код "
    "255, Id api прежний, ревизия ffffffffffff, копий 2, строка «отказ», журнал migrate — строка "
    "ошибки; значений в выводе и истории 0"
)


def state(
    api: str = "healthy", files: str = FILES, moved: str = "", missing: tuple[str, ...] = ()
) -> str:
    """Ответ `docker inspect` по формату шага: имя, Id, здоровье, метки JSON; `moved` — контейнер
    с новым Id, `missing` — контейнеров нет: их строк нет, `inspect` — код 1 (как на раннере)."""
    labels = {"com.docker.compose.project": "ai-geo-audit", LABEL: files}
    labels_json = json.dumps(labels, separators=(",", ":"))
    rows = []
    for name in (name for name in NAMES if name not in missing):
        ident = "e" * 64 if name == moved else IDS[name]
        health = api if name.endswith("-api-1") else "healthy"
        rows.append(f"/{name} {ident} {health} {labels_json}\n")
    return "".join(rows)


def real_ups(tmp_path: Path) -> tuple[list[tuple[int, str]], list[str]]:
    """Три настоящих `up --rehearsal` ядра на подставной машине CI: первый — на чистой, второй — на
    стеке первого, третий — на ревизии, которой нет в образе (запись пробы Б); после каждого —
    ответ `read` настоящего помощника по корню копий ядра."""
    ups, reads = [], []
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GITHUB_ACTIONS", "true")
        ctx = stack_ctx(tmp_path, patch)
        for label in TAGGED.values():
            ctx.runner.images[label] = (0, rec.repo_digests())
        helper = load_helper()
        patch.setattr(helper, "BACKUPS", ctx.paths.backups, raising=False)
        read = getattr(helper, "read", None)  # до кода помощника — пусто: красное — в `live`
        for at in range(3):
            if not at:  # второй и третий — на стеке первого, что поднял крючок `stack_up`
                ctx.runner.become(rec.server_machine())
            volume = rec.volume_line("ai-geo-audit_db-data", "ai-geo-audit")
            ctx.runner.volumes = [volume] if at else []
            if at == 2:
                failed = (255, rec.RUN_MIGRATE_UNKNOWN_OUT, rec.RUN_MIGRATE_UNKNOWN)
                ctx.runner.answers["run migrate"] = failed
            ctx.out = io.StringIO()
            ups.append((tool.main(["up", rec.SHA, "--rehearsal"], ctx), ctx.out.getvalue()))
            with contextlib.redirect_stdout(io.StringIO()) as said:
                if read is not None:
                    read()
            reads.append(said.getvalue())
    return ups, reads


class Machine:
    """Подставные `docker` прогона и `sudo` шага: ответы — по ходу трёх `up`; команды — в
    `calls`, команды от root с окружением — в `rooted`."""

    def __init__(self, ups: list[tuple[int, str]], reads: list[str]) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.rooted: list[tuple[tuple[str, ...], dict[str, str]]] = []
        #: Предел и вход каждого `sudo` шага — по порядку.
        self.given: list[tuple[float, str | None]] = []
        self.images: list[str] = []
        self.ups, self.reads, self.served = list(ups), list(reads), list[tuple[int, str, str]]()
        #: stderr каждого `up` по порядку: у путей ядра без строки «итог» он не пуст.
        self.errs = ["", "", ""]
        self.states = [state(), state(), state()]
        self.queries = ["0005", "0005", "UPDATE 1", FAKE]
        #: `volume ls -q`: в начале шага, после `down -v` — остался безымянный том, после снятия.
        self.volumes = [[ORACLE_VOLUME], [ORACLE_VOLUME, LEFT], [ORACLE_VOLUME]]
        self.answers = dict.fromkeys(("roots", "owner", "clean", "down"), (0, ""))
        self.answers |= {"env-init": (0, "создано: 9\n"), "put-secret": (0, "внесено: 7\n")}
        self.answers |= {"leaks": (0, "0\n"), "journalctl": (0, rec.JOURNAL_MIGRATE)}
        self.answers["mask"] = (0, "")

    def __call__(self, *args: str, limit: str, check: bool = True) -> str:
        self.calls.append(("docker", *args))
        if args[0] == "inspect":
            found = self.states.pop(0)
            lost = [name for name in NAMES if f"/{name} " not in found]
            if check and lost:  # обёртка docker оракула: код не 0 — красное хвостом stderr
                tail = " | ".join(f"Error: No such object: {name}" for name in lost)
                raise compose_mod.StepError(f"docker inspect — код 1: {tail}")
            return found
        if args[0] == "exec":
            return self.queries.pop(0) + "\n"
        if args[:2] == ("volume", "ls"):
            return "".join(f"{name}\n" for name in (self.volumes.pop(0) if self.volumes else []))
        return ""

    def sudo(
        self,
        *argv: str,
        env: dict[str, str] | None = None,
        limit: float = 300,
        data: str | None = None,
    ) -> Any:
        self.calls.append(("sudo", *argv))
        self.given.append((limit, data))
        self.rooted.append((argv, dict(env or {})))
        if argv[1] == "mask":  # как помощник: значение файла сервера — «<значение>»
            code = self.answers["mask"][0]
            shown = "" if code else (data or "").replace(MARKED, "<значение>")
            return subprocess.CompletedProcess(list(argv), code, shown, "")
        if argv[1] == "up":
            code, out = self.ups.pop(0)
            err = self.errs.pop(0)
            self.served.append((code, out, err))
            return subprocess.CompletedProcess(list(argv), code, out, err)
        if argv[1] == "read" and "read" not in self.answers:
            return subprocess.CompletedProcess(list(argv), 0, self.reads.pop(0), "")
        code, out = self.answers[argv[1]]
        return subprocess.CompletedProcess(list(argv), code, out, "")

    def root(self, *argv: str, env: dict[str, str] | None = None, **_kw: Any) -> Any:
        self.calls.append(("root", *argv))
        self.rooted.append((argv, dict(env or {})))
        code, out = self.answers["journalctl" if argv[0] == "journalctl" else "down"]
        return subprocess.CompletedProcess(list(argv), code, out, "")

    def modes(self) -> list[str]:
        return [call[2] for call in self.calls if call[0] == "sudo"]


def sudos(machine: Machine) -> list[tuple[str, ...]]:
    return [call for call in machine.calls if call[0] == "sudo"]


def real_outs(machine: Machine) -> list[tuple[int, str, str]]:
    """Выводы трёх `up`, что машина отдала шагу: код, stdout и stderr."""
    return machine.served


def masked(machine: Machine) -> list[str | None]:
    """Входы помощника `mask` по порядку."""
    given = zip(machine.given, machine.modes(), strict=True)
    return [data for (_limit, data), mode in given if mode == "mask"]


@pytest.fixture
def step(monkeypatch: pytest.MonkeyPatch) -> ModuleType | None:
    """Шаг на запросе на слияние машины CI; клон джобы — на SHA, `origin` — адрес GitHub. Файла
    шага нет — `None`: тест краснеет на утверждении в `live` (L199)."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    if not STEP.is_file():
        return None
    module = importlib.import_module("stack_oracle_up")
    monkeypatch.setattr(module, "git", lambda *argv: rec.SHA if argv[0] == "rev-parse" else ORIGIN)
    monkeypatch.setattr(module, "free_slot", lambda _run, _step: (CLEAN_PORT, CLEAN_SUBNET))
    return module


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(*real_ups(tmp_path))


def live(step: ModuleType | None, monkeypatch: pytest.MonkeyPatch, machine: Machine) -> str:
    assert step is not None, STEP
    monkeypatch.setattr(step, "sudo", machine.sudo)
    monkeypatch.setattr(step, "root", machine.root)
    run = SimpleNamespace(name=NAME, image=f"{NAME}-backend:oracle", docker=machine)
    run.facts = {"slot": (PORT, SUBNET)}
    result: str = step.step_live_up(run, tool)
    return result


def test_a401_a188_a194_a190_three_rehearsals_in_order(
    step: ModuleType | None, monkeypatch: pytest.MonkeyPatch, machine: Machine
) -> None:
    """A401, A188, A194 (первая строка), A190 (вторая): метки образов прогона, корни, `env-init`,
    файл владельца, три `up` и чтение после каждого, ревизия ставится до третьего, поиск значений
    — и в stderr `up`, уборка — `down -v` на обоих файлах; значения — окружением, в аргументах —
    режимы, пути и метки (A183)."""
    machine.errs[1] = f"{SUDO_WARNING}\n"
    assert live(step, monkeypatch, machine) == LINE
    ups = ["up", "read"] * 3
    assert machine.modes() == ["roots", "env-init", "owner", "put-secret", *ups, "leaks", "clean"]
    tags = [call[3:] for call in machine.calls if call[1:3] == ("image", "tag")]
    sources = (f"{NAME}-backend:oracle", f"{NAME}-web:oracle")
    assert tags == list(zip(sources, TAGGED.values(), strict=True))
    assert machine.images == list(TAGGED.values())
    queries = [call[-1] for call in machine.calls if call[1] == "exec"]
    assert [query.rsplit('"', 2)[1] for query in queries][2] == PLANT
    values = [str(CLEAN_PORT), CLEAN_SUBNET, f"http://127.0.0.1:{PORT}/", "example.test"]
    assert not [arg for call in machine.calls for arg in call if any(v in arg for v in values)]
    owner = next(env for argv, env in machine.rooted if argv[1:2] == ("owner",))
    assert (owner["WEB_PORT"], owner["NEIGHBOR_HEALTH_URLS"]) == (str(CLEAN_PORT), values[2])
    down = next((argv, env) for argv, env in machine.rooted if "down" in argv)
    assert down == (DOWN, {"BACKEND_IMAGE": TAGGED["backend"], "WEB_IMAGE": TAGGED["web"]})
    removed = [call for call in machine.calls if call[1:3] == ("volume", "rm")]
    assert removed == [("docker", "volume", "rm", LEFT)]
    ups = [
        (call[2:], given[0])
        for call, given in zip(sudos(machine), machine.given, strict=True)
        if call[2] == "up"
    ]
    assert ups == [(("up", "--rehearsal", rec.SHA), 1200)] * 3
    data = machine.given[machine.modes().index("leaks")][1] or ""
    assert all(out + err in data for _code, out, err in real_outs(machine))
    assert SUDO_WARNING in data


def spoil_text(at: int, old: str, new: str) -> Callable[[Machine], None]:
    """Вывод `up` с номером `at` — с заменой строки."""

    def change(machine: Machine) -> None:
        code, out = machine.ups[at]
        assert old in out
        machine.ups[at] = (code, out.replace(old, new))

    return change


def spoil_read(at: int, edit: Callable[[dict[str, Any]], None]) -> Callable[[Machine], None]:
    """Ответ `read` после `up` с номером `at` — с правкой."""

    def change(machine: Machine) -> None:
        found = json.loads(machine.reads[at])
        edit(found)
        machine.reads[at] = json.dumps(found, ensure_ascii=False)

    return change


def put(field: str, at: int, value: Any) -> Callable[[Machine], None]:
    """Ответ docker, базы или помощника по очереди — подменённый."""
    return lambda machine: getattr(machine, field).__setitem__(at, value)


REDS = [
    (spoil_text(0, "итог: ок", "итог: x"), "первый up: нет «итог: ок»"),
    (spoil_text(0, FIRST, "копия базы: x"), f"первый up: нет «{FIRST}»"),
    (spoil_text(0, VERIFIED, "сверено строк: 8, красных: 0"), f"первый up: нет «{VERIFIED}»"),
    (spoil_text(1, VERIFIED, "сверено строк: 9, красных: 1"), f"второй up: нет «{VERIFIED}»"),
    (
        put("states", 0, state(files=FILES.split(",", maxsplit=1)[0])),
        "первый up: " + "; ".join(f"{name}: не на наложении" for name in NAMES),
    ),
    (put("states", 0, state(api="starting")), "первый up: api не здоров"),
    (
        put("states", 0, state(missing=("ai-geo-audit-web-1",))),
        "первый up: ai-geo-audit-web-1: нет контейнера",
    ),
    (
        put("states", 0, state(missing=("ai-geo-audit-api-1",))),
        "первый up: ai-geo-audit-api-1: нет контейнера; api не здоров",
    ),
    (
        spoil_read(0, lambda found: found["copies"].append([COPY, "600", True])),
        "первый up: история — не одна строка «выкат» с метками, без копии: строк 1",
    ),
    (
        put("states", 1, state(missing=("ai-geo-audit-db-1",))),
        "второй up: ai-geo-audit-db-1: нет контейнера",
    ),
    (
        put("states", 2, state(missing=("ai-geo-audit-api-1",))),
        "третий up: ai-geo-audit-api-1: нет контейнера",
    ),
    (
        spoil_read(0, lambda found: found["history"].clear()),
        "первый up: история — не одна строка «выкат» с метками, без копии: строк 0",
    ),
    (
        put("states", 1, state(moved="ai-geo-audit-web-1")),
        "второй up: ai-geo-audit-web-1: Id сменился",
    ),
    (put("queries", 1, "0006"), "второй up: ревизия сменилась"),
    (
        spoil_read(1, lambda found: found["copies"][0].__setitem__(1, "644")),
        "второй up: копия — не одна, 600 и PGDMP: копий 1",
    ),
    (
        spoil_read(1, lambda found: found["copies"][0].__setitem__(2, False)),
        "второй up: копия — не одна, 600 и PGDMP: копий 1",
    ),
    (
        spoil_read(1, lambda found: found["history"].pop()),
        "второй up: история — у второй строки не каталог копии: строк 1",
    ),
    (
        spoil_text(2, f"прежний выкат — {rec.SHA[:12]}", "прежний выкат — x"),
        "третий up: нет «прежний выкат» первых up",
    ),
    (
        lambda machine: machine.ups.__setitem__(2, machine.ups[1]),
        "третий up: код 0, отказа migrate нет; итог: ок",
    ),
    (put("states", 2, state(moved="ai-geo-audit-api-1")), "третий up: Id api сменился"),
    (put("states", 2, state(api="unhealthy")), "третий up: api не здоров"),
    (put("queries", 3, "0005"), "третий up: ревизия — не выдуманная"),
    (
        spoil_read(2, lambda found: found["copies"].pop()),
        "третий up: новой копии нет: копий 1",
    ),
    (
        spoil_read(2, lambda found: found["history"].pop()),
        "третий up: строк истории 2, последняя — выкат",
    ),
    (
        spoil_read(2, lambda found: found["history"].pop(0)),
        "третий up: строк истории 2, последняя — отказ",
    ),
    (
        spoil_read(2, lambda found: found["history"].append(found["history"][0])),
        "третий up: строк истории 4, последняя — выкат",
    ),
    (
        lambda machine: machine.answers.__setitem__("read", (2, "")),
        "чтение истории и копий: код 2",
    ),
    (
        lambda machine: machine.answers.__setitem__("journalctl", (0, rec.alembic(*rec.PASS))),
        "третий up: journalctl: код 0, строки ошибки migrate нет",
    ),
    (
        lambda machine: machine.answers.__setitem__("leaks", (0, "API_DATABASE_URL\n")),
        "значения в выводе, истории или журнале хода: API_DATABASE_URL",
    ),
    (lambda machine: machine.answers.__setitem__("leaks", (2, "")), "поиск значений: код 2"),
]


@pytest.mark.parametrize(("spoil", "why"), REDS)
def test_a401_a188_a194_a190_red_on_each_judged_line_and_teardown_runs(
    step: ModuleType | None,
    monkeypatch: pytest.MonkeyPatch,
    machine: Machine,
    spoil: Callable[[Machine], None],
    why: str,
) -> None:
    """План, «шаг красный, если»: каждое расхождение — красное словами, без значений; уборка —
    и на красном."""
    assert step is not None, STEP
    spoil(machine)
    with pytest.raises(compose_mod.StepError) as red:
        live(step, monkeypatch, machine)
    assert str(red.value) == why
    assert machine.modes()[-1] == "clean"


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        (put("volumes", 2, [ORACLE_VOLUME, LEFT]), "уборка: не снято — тома"),
        (lambda machine: machine.answers.__setitem__("down", (1, "")), "уборка: не снято — стек"),
        (lambda machine: machine.answers.__setitem__("clean", (2, "")), "уборка: не снято — корни"),
    ],
    ids=["тома", "стек", "корни"],
)
def test_a401_teardown_left_behind_is_red(
    step: ModuleType | None,
    monkeypatch: pytest.MonkeyPatch,
    machine: Machine,
    spoil: Callable[[Machine], None],
    why: str,
) -> None:
    """Уборка не снята — красное с именем неснятого: иначе `deploy_live.py` откажет на корнях."""
    spoil(machine)
    with pytest.raises(compose_mod.StepError, match=f"^{why}$"):
        live(step, monkeypatch, machine)


def test_a401_red_before_teardown_keeps_its_reason(
    step: ModuleType | None, monkeypatch: pytest.MonkeyPatch, machine: Machine
) -> None:
    """Причина красного до уборки не теряется и при несъятой уборке."""
    machine.answers["clean"] = (2, "")
    machine.ups[0] = (1, machine.ups[0][1])
    with pytest.raises(
        compose_mod.StepError, match=r"^первый up: код 1; итог: ок; уборка: не снято — корни$"
    ):
        live(step, monkeypatch, machine)


def test_a401_roots_refused_is_red_without_teardown(
    step: ModuleType | None, monkeypatch: pytest.MonkeyPatch, machine: Machine
) -> None:
    """`sudo -n` отказал на корнях — красное с кодом; убирать нечего: корни не заведены, метки —
    в образах прогона, их снимет уборка оракула."""
    machine.answers["roots"] = (1, "sudo: a password is required\n")
    with pytest.raises(compose_mod.StepError, match=r"^корни сервера: код 1$"):
        live(step, monkeypatch, machine)
    assert machine.modes() == ["roots"]
    assert machine.images == list(TAGGED.values())


def test_a401_origin_not_of_github_form_is_red_before_any_command(
    step: ModuleType | None, monkeypatch: pytest.MonkeyPatch, machine: Machine
) -> None:
    """Путь меток — ядром выката от `origin` клона джобы (расхождение 10): адрес не вида
    https://github.com/<владелец>/<имя> — красное с отказом ядра до меток и корней: шаг ничего
    не тронул."""
    assert step is not None, STEP
    plain = ORIGIN.replace("https://", "http://", 1)
    monkeypatch.setattr(step, "git", lambda *argv: rec.SHA if argv[0] == "rev-parse" else plain)
    with pytest.raises(compose_mod.StepError) as red:
        live(step, monkeypatch, machine)
    form = "https://github.com/<владелец>/<имя>"
    assert str(red.value) == f"адрес origin клона: адрес origin — не {form}: схема не https"
    assert (machine.calls, machine.images) == ([], [])


def test_a401_git_reads_the_job_clone_and_names_its_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`git` шага только читает клон джобы — `git -C <клон>`: ответ без перевода строки; код не 0
    — красное с подкомандой и кодом; `git` не запустился — с именем сбоя, без текста исключения."""
    module = importlib.import_module("stack_oracle_up")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", ORIGIN], check=True)
    monkeypatch.setattr(module, "CLONE", tmp_path)
    assert module.git("remote", "get-url", "origin") == ORIGIN
    with pytest.raises(compose_mod.StepError, match=r"^git rev-parse: код 128$"):
        module.git("rev-parse", "HEAD")
    monkeypatch.setenv("PATH", "")
    with pytest.raises(compose_mod.StepError, match=r"^git remote: FileNotFoundError$"):
        module.git("remote", "get-url", "origin")


@pytest.mark.parametrize(
    ("env", "said"),
    [
        ({"GITHUB_ACTIONS": None}, "пропуск: не машина CI"),
        ({"GITHUB_EVENT_NAME": "push"}, "пропуск: не запрос на слияние"),
    ],
    ids=["не-CI", "не-запрос"],
)
def test_a401_skips_outside_a_pull_request_in_words(
    step: ModuleType | None,
    monkeypatch: pytest.MonkeyPatch,
    machine: Machine,
    env: dict[str, str | None],
    said: str,
) -> None:
    """Вне машины CI и не на запросе на слияние — пропуск словами, ни одной команды (decisions:
    живой подъём — только на запросе)."""
    for name, value in env.items():
        if value is None:
            monkeypatch.delenv(name)
        else:
            monkeypatch.setenv(name, value)
    assert live(step, monkeypatch, machine).startswith(said)
    assert machine.calls == []


def refused_up(tmp_path: Path) -> tuple[int, str]:
    """Настоящий отказ `up --rehearsal` ядра до стека — A400: `GITHUB_ACTIONS` не «true»."""
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("GITHUB_ACTIONS", raising=False)
        ctx = stack_ctx(tmp_path, patch)
        ctx.runner.become(rec.server_machine())
        ctx.out = io.StringIO()
        return tool.main(["up", rec.SHA, "--rehearsal"], ctx), ctx.out.getvalue()


REFUSED = "итог: отказ — вход: режим репетиции — только на машине джобы CI"


@pytest.mark.parametrize(("at", "label"), [(0, "первый up"), (1, "второй up")])
def test_a401_up_refused_before_the_stack_names_its_result_line(
    step: ModuleType | None,
    monkeypatch: pytest.MonkeyPatch,
    machine: Machine,
    tmp_path: Path,
    at: int,
    label: str,
) -> None:
    """Разбор третьей 2026-12-02 (CI 46888987134): `up` отказал до стека — красное сразу, с кодом и
    строкой «итог» его вывода под маской помощника, а не «No such object» сверки контейнеров:
    контейнеры сверяются только после кода 0. Уборка — и тут."""
    assert step is not None, STEP
    code, said = refused_up(tmp_path / "refused")
    assert (code, REFUSED in said) == (1, True)
    machine.ups[at] = (code, said)
    machine.states[at] = state(missing=NAMES)
    with pytest.raises(compose_mod.StepError) as red:
        live(step, monkeypatch, machine)
    assert str(red.value) == f"{label}: код 1; {REFUSED}"
    assert machine.modes()[-1] == "clean"
    assert masked(machine) == [REFUSED]


def core_outside_session(tmp_path: Path) -> tuple[int, str, str]:
    """Настоящий отказ ядра вне сессии — каталога сервиса нет: код 1, «отказ: …» в stderr, строки
    «итог» нет (`main` ядра)."""
    with pytest.MonkeyPatch.context() as patch:
        ctx = make_ctx(tmp_path, patch)
        ctx.paths.service.rmdir()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = tool.main(["up", rec.SHA, "--rehearsal"], ctx)
        return code, ctx.out.getvalue(), err.getvalue()


def interpreter_without_core(tmp_path: Path) -> tuple[int, str, str]:
    """Настоящий ответ `python3 -I` без файла ядра — код 2, его строка в stderr."""
    argv = [sys.executable, "-I", str(tmp_path / "deploy.py"), "up", "--rehearsal", rec.SHA]
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60)
    return done.returncode, done.stdout, done.stderr


def sudo_refused(_tmp_path: Path) -> tuple[int, str, str]:
    """`sudo -n` без права — код 1, его строка в stderr."""
    return 1, "", "sudo: a password is required\n"


@pytest.mark.parametrize(
    ("at", "made", "head"),
    [
        (0, core_outside_session, "первый up: код 1"),
        (1, interpreter_without_core, "второй up: код 2"),
        (2, sudo_refused, "третий up: код 1, отказа migrate нет"),
    ],
    ids=["ядро-вне-сессии", "python3-без-файла", "sudo-n"],
)
def test_a401_up_without_result_line_is_red_with_its_last_stderr_line(
    step: ModuleType | None,
    monkeypatch: pytest.MonkeyPatch,
    machine: Machine,
    tmp_path: Path,
    at: int,
    made: Callable[[Path], tuple[int, str, str]],
    head: str,
) -> None:
    """Приёмка третьей к `d59a1f1`: строки «итог» нет — отказ ядра вне сессии, `python3 -I` без
    файла, отказ `sudo -n`; красное — кодом (не только 1) и последней строкой stderr под маской;
    третий `up` с кодом 1, но не отказом migrate, — красный. Уборка — и тут."""
    assert step is not None, STEP
    code, out, err = made(tmp_path / "made")
    last = err.strip().splitlines()[-1]
    assert (code != 0, "итог: " in out) == (True, False)
    machine.ups[at], machine.errs[at] = (code, out), err
    with pytest.raises(compose_mod.StepError) as red:
        live(step, monkeypatch, machine)
    assert str(red.value) == f"{head}; {last}"
    assert masked(machine) == [last]
    assert machine.modes()[-1] == "clean"


@pytest.mark.parametrize(
    ("at", "head"),
    [(0, "первый up: код 1"), (2, "третий up: код 1, отказа migrate нет")],
    ids=["первый", "третий"],
)
def test_a183_red_line_of_up_is_the_answer_of_the_helper_mask(
    step: ModuleType | None,
    monkeypatch: pytest.MonkeyPatch,
    machine: Machine,
    tmp_path: Path,
    at: int,
    head: str,
) -> None:
    """A183, приёмка третьей к `d59a1f1`: строка красного `up` — ответ помощника `mask`, а не его
    вход: значение файла сервера в ней — «<значение>», у красного третьего `up` тоже."""
    assert step is not None, STEP
    code, said = refused_up(tmp_path / "refused")
    line = f"{REFUSED}: {MARKED}"
    machine.ups[at] = (code, said.replace(REFUSED, line))
    with pytest.raises(compose_mod.StepError) as red:
        live(step, monkeypatch, machine)
    assert str(red.value) == f"{head}; {REFUSED}: <значение>"
    assert masked(machine) == [line]


def test_a183_helper_mask_refused_shows_no_line_and_names_its_code(
    step: ModuleType | None, monkeypatch: pytest.MonkeyPatch, machine: Machine, tmp_path: Path
) -> None:
    """Помощник `mask` отказал — строка `up` не показана: красное с кодом помощника, вход без
    маски не печатается (A183)."""
    assert step is not None, STEP
    machine.answers["mask"] = (2, "")
    machine.ups[0] = refused_up(tmp_path / "refused")
    with pytest.raises(compose_mod.StepError) as red:
        live(step, monkeypatch, machine)
    assert str(red.value) == "первый up: код 1; строка не показана: код 2"
