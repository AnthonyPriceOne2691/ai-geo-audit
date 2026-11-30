"""Живые `env-init`, `put-secret` и `last` (6а-2, срез 4 и T5; A182, A183): скрипт шага джобы
`stack` грузится по пути. Без машины CI и без root — отказ словами до любой записи; файл владельца
— ровно имена «задаёт владелец» блока «сервер»; шаг стоит в джобе после оракула; `last` судится
по подставному ответу. Сам прогон — только в CI."""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from deploy_fakes import ROOT

SCRIPT = ROOT / "scripts" / "deploy_live.py"
WORKFLOW = ROOT / ".github" / "workflows" / "quality.yml"
#: Строка шага: переменная машины CI и вид события — отказы `up` только на запросе (6в-1, T4).
STEP = "sudo --preserve-env=GITHUB_ACTIONS,GITHUB_EVENT_NAME python3 scripts/deploy_live.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("deploy_live", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"скрипт живых прогонов не загружается: {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def no_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    """Скрипт, у которого копия клона — красное: отказ обязан прийти раньше записи. Корни сервера
    — во временном каталоге, их ещё нет: тест не зависит от корней машины, где идёт."""
    live = load()

    def copy(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("запись до проверки машины")

    monkeypatch.setattr(live.shutil, "copytree", copy)
    monkeypatch.setattr(live, "SERVICE", tmp_path / "srv" / "ai-geo-audit")
    monkeypatch.setattr(live, "ETC", tmp_path / "etc" / "ai-geo-audit")
    return live


def tree(root: Path) -> list[str]:
    """Всё, что лежит под корнем, — и висячие ссылки: «ничего не записано» сверяется по нему."""
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


@pytest.mark.parametrize("ci", [None, "false"], ids=["нет-переменной", "false"])
def test_a182_live_run_refuses_outside_ci(
    no_copy: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    ci: str | None,
) -> None:
    """A182: не на машине джобы CI — отказ с кодом 2 и словами: скрипт пишет в `/srv` и `/etc`;
    машина CI — только `GITHUB_ACTIONS=true`, не любое значение (мелочь приёмки среза 4). Root
    подставлен: отказ даёт сама эта защита. На диске ничего не появилось."""
    if ci is None:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    else:
        monkeypatch.setenv("GITHUB_ACTIONS", ci)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    before = tree(tmp_path)
    assert no_copy.main() == 2
    assert "отказ: только на машине джобы CI" in capsys.readouterr().err
    assert tree(tmp_path) == before


def test_a182_live_run_refuses_without_root(
    no_copy: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A182: на машине CI, но не от root — отказ с кодом 2: `env-init` ставит владельцев файлов."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(os, "geteuid", lambda: 1001)
    assert no_copy.main() == 2
    assert "отказ: нужен root — шаг джобы под sudo" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("root", "kind"),
    [("SERVICE", "каталог"), ("ETC", "каталог"), ("SERVICE", "ссылка"), ("ETC", "ссылка")],
)
def test_a182_live_run_refuses_on_a_machine_with_server_roots(
    no_copy: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    root: str,
    kind: str,
) -> None:
    """A182, находка 3 приёмки среза 4: на машине CI от root, но корень сервиса или свой `/etc`
    уже есть — каждый отдельно, каталогом или висячей ссылкой — отказ с кодом 2 «машина не
    чистая» до копии клона; ни один шаг не начат, на диске ничего не записано. На машине джобы
    корней не бывает: живой прогон эту защиту не проверит — только тест."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    path: Path = getattr(no_copy, root)
    path.parent.mkdir(parents=True)
    if kind == "каталог":
        path.mkdir()
    else:
        path.symlink_to(tmp_path / "нет")
    before = tree(tmp_path)
    assert no_copy.main() == 2
    out = capsys.readouterr()
    assert "отказ: корни сервера уже есть — машина не чистая" in out.err
    assert out.out == ""
    assert tree(tmp_path) == before


def test_a182_live_owner_file_is_exactly_the_owner_names_of_the_sample() -> None:
    """A182: выдуманный файл владельца живого прогона — ровно имена «задаёт владелец» блока
    «сервер» образца: новое имя владельца без значения в нём — красное здесь, а не в CI."""
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    block = text.split("## задаёт владелец\n", 1)[1].split("## ", 1)[0]
    names = re.findall(r"(?m)^# ([A-Z][A-Z0-9_]*)=", block)
    assert list(load().OWNER) == names


def test_a182_live_step_runs_after_the_oracle_in_the_stack_job() -> None:
    """A182, план «Исполнение рисковых путей»: шаг живых прогонов — в джобе `stack`, после
    оракула, под sudo с переменной машины CI."""
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["stack"]["steps"]
    runs = [step.get("run", "") for step in steps]
    oracle = runs.index("python3 scripts/stack_oracle.py")
    assert runs[oracle + 1 :] == [STEP]


def test_a183_live_steps_in_order_last_after_the_moves() -> None:
    """A182, A183: шаги живого прогона по порядку; `last` — после хода: поздний журнал — второго
    `env-init`, его `last` и обязан показать (имя журнала до микросекунд, находка T5)."""
    assert [title for title, _ in load().STEPS] == [
        "A182 env-init на чистых корнях",
        "A182 put-secret файла владельца",
        "A182 второй env-init",
        "A183 дерево сервиса чистое",
        "A182 compose принимает файл сервера",
        "A183 last после хода",
    ]


#: Ответ `last` после хода: поздний журнал — второго `env-init`, отказ. В цифрах времени имени
#: журнала стоит «18180» — порт из файла сервера: число из одних цифр не ищется.
LAST = (
    "журнал 20261126T121818018000Z-env-init.log: строк 2, показано 2\n"
    "2026-11-26T12:18:18Z env-init: начало\n"
    "2026-11-26T12:18:18Z итог: отказ — файл окружения уже есть — значения не пересоздаются\n"
    "выката нет\n"
)
#: Файл сервера живого прогона — выдуманные значения; образ ещё пуст (его пишет выкат).
SERVER = {
    "JWT_SECRET": "c" * 64,
    "SITE_DOMAIN": "example.test",
    "WEB_PORT": "18180",
    "BACKEND_IMAGE": "",
}


@pytest.fixture
def last_of(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., ModuleType]:
    """Скрипт, у которого `deploy.py last` отвечает заданным кодом, выводом и ошибкой; файл
    сервера — во временном каталоге."""
    live = load()
    monkeypatch.setattr(live, "SERVICE", tmp_path)
    rows = "".join(f"{name}={value}\n" for name, value in SERVER.items())
    (tmp_path / ".env").write_text(rows, encoding="utf-8")

    def answer(code: int, out: str, err: str = "") -> ModuleType:
        done = subprocess.CompletedProcess(["deploy.py", "last"], code, out, err)
        monkeypatch.setattr(live, "deploy", lambda *_args: done)
        return live

    return answer


def test_a183_live_last_shows_the_latest_journal_without_values(last_of) -> None:
    """A183: `last` настоящим процессом после хода — код 0, поздний журнал целиком, «выката нет»,
    ни одного значения файла сервера в выводе."""
    live = last_of(0, LAST)
    assert live.step_last() == "код 0, журнал второго env-init: строк 2, выката нет, значений 0"


@pytest.mark.parametrize(
    ("code", "out", "err", "why"),
    [
        (1, LAST, "", "last — код 1"),
        (0, LAST.replace("-env-init.log", "-put-secret.log"), "", "не поздний журнал"),
        (0, LAST.replace("121818018000Z", "121818Z"), "", "не поздний журнал"),
        (0, LAST.replace("показано 2", "показано 1"), "", "не поздний журнал"),
        (0, "журналов хода нет\nвыката нет\n", "", "не поздний журнал"),
        (0, LAST.replace("выката нет", "идёт выкат: процесс 7 с 2026"), "", "«выката нет»"),
        (0, LAST.replace("начало", "c" * 64), "", "значения в выводе last: JWT_SECRET$"),
        (0, LAST, "домен example.test", "значения в выводе last: SITE_DOMAIN$"),
    ],
    ids=[
        "код",
        "не-поздний",
        "до-секунды",
        "не-целиком",
        "нет-журнала",
        "идёт-выкат",
        "секрет",
        "в-ошибке",
    ],
)
def test_a183_live_last_red(last_of, code: int, out: str, err: str, why: str) -> None:
    """A183: красное шага `last` — код, не поздний журнал или не целиком, нет «выката нет»,
    значение файла сервера в выводе или в ошибке; в причине — имя, не значение."""
    live = last_of(code, out, err)
    with pytest.raises(live.LiveError, match=why):
        live.step_last()


def test_a187_live_up_refusals_in_order() -> None:
    """6в-1, T4 (A187, строки 1–4): отказы `up` по порядку плана — вход, дерево, origin, реестр."""
    assert [title for title, _ in load().UP_STEPS] == [
        "A187 up: короткий SHA, нет дайджестов",
        "A187 up: HEAD не на SHA, правка в дереве",
        "A187 up: origin — адрес ssh",
        "A187 up: метки SHA нет в реестре",
    ]


@pytest.mark.parametrize(
    ("event", "ran"),
    [("pull_request", True), ("push", False), (None, False)],
    ids=["запрос", "push", "нет-переменной"],
)
def test_a187_live_up_refusals_only_on_a_pull_request(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    event: str | None,
    ran: bool,
) -> None:
    """Отказы `up` — только на запросе на слияние: на main после 6в-5 метка SHA опубликована, и
    случай «образа нет» там ломается; на main — строка пропуска с причиной, ход 6а-2 — как был."""
    live = load()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    if event is None:
        monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    else:
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(live, "SERVICE", tmp_path / "srv" / "ai-geo-audit")
    monkeypatch.setattr(live, "ETC", tmp_path / "etc" / "ai-geo-audit")
    monkeypatch.setattr(live.shutil, "copytree", lambda *_args, **_kwargs: None)
    seen: list[str] = []
    monkeypatch.setattr(live, "STEPS", (("ход", lambda: seen.append("ход") or "ок"),))
    monkeypatch.setattr(live, "UP_STEPS", (("up", lambda: seen.append("up") or "ок"),))
    assert live.main() == 0
    assert seen == ["ход", "up"][: 1 + ran]
    out = capsys.readouterr().out
    assert ("отказы up — только на запросе на слияние" in out) is not ran
    assert f"итог: шагов {len(seen)}, красных 0" in out


REFUSAL = "вход: SHA — не 40 знаков hex строчными"
#: Ответ `up` на отказ — форма `deploy.py`: время UTC, перед итогом — две строки отказа.
UP_ROWS = (
    "up: начало",
    "прежнего выката нет",
    "отказ до изменений: стек и файл сервера не тронуты",
    f"итог: отказ — {REFUSAL}",
)


def up_out(rows: tuple[str, ...] = UP_ROWS) -> str:
    return "".join(f"2026-11-30T10:00:00Z {row}\n" for row in rows)


@pytest.mark.parametrize(
    ("code", "out", "same", "why"),
    [
        (1, up_out(), True, None),
        (0, up_out(), True, "up — код 0, нужен 1"),
        (
            1,
            up_out((*UP_ROWS[:3], "итог: отказ — иное")),
            True,
            "отказ up — не тот: итог: отказ — иное",
        ),
        (1, up_out((UP_ROWS[0], UP_ROWS[1], UP_ROWS[3])), True, f"отказ up — не тот: {UP_ROWS[3]}"),
        (1, "", True, "отказ up — не тот: пусто"),
        (1, up_out(), False, "образы, контейнеры, сети или файл сервера тронуты"),
    ],
    ids=["отказ", "код-0", "не-та-строка", "без-не-тронуты", "пусто", "машина-тронута"],
)
def test_a187_live_up_refusal_is_judged_whole(
    monkeypatch: pytest.MonkeyPatch, code: int, out: str, same: bool, why: str | None
) -> None:
    """Отказ `up` судится целиком: код 1; перед итогом — «прежнего выката нет» и «не тронуты»;
    итог — отказ той строкой; образы, контейнеры, сети и файл сервера — как до."""
    live = load()
    shots = iter([("до",), ("до",) if same else ("после",)])
    monkeypatch.setattr(live, "machine", lambda: next(shots))
    done = subprocess.CompletedProcess(["up"], code, out, "")
    monkeypatch.setattr(live, "deploy", lambda *_args: done)
    if why is None:
        live.refused(REFUSAL, "abc1234")
        return
    with pytest.raises(live.LiveError, match=re.escape(why)):
        live.refused(REFUSAL, "abc1234")


#: Адрес origin копии в CI — вид `actions/checkout` (владелец выдуман).
ORIGIN = "https://github.com/Example-Owner/ai-geo-audit"


def fake_git(live: ModuleType, monkeypatch: pytest.MonkeyPatch, sha: str) -> list[str]:
    """Подставной `git` копии: HEAD — `sha`, origin — список из одного адреса, его меняет
    `remote set-url`."""
    origin = [ORIGIN]

    def git(*argv: str) -> subprocess.CompletedProcess[str]:
        if argv[:2] == ("remote", "set-url"):
            origin[0] = argv[3]
        out = origin[0] if argv[:2] == ("remote", "get-url") else sha
        return subprocess.CompletedProcess(list(argv), 0, out + "\n", "")

    monkeypatch.setattr(live, "git", git)
    return origin


def test_a187_live_up_steps_pass_the_plan_cases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Случаи плана: короткий SHA без дайджестов; HEAD не на SHA; правка в дереве — лишний файл;
    origin — адрес ssh того же владельца; метки SHA нет в реестре — с SHA копии. Правку и origin
    шаг возвращает."""
    live = load()
    monkeypatch.setattr(live, "SERVICE", tmp_path)
    sha = "a" * 40
    origin = fake_git(live, monkeypatch, sha)
    calls: list[tuple[str, tuple[str, ...], str, bool]] = []

    def refused(said: str, *args: str) -> None:
        calls.append((said, args, origin[0], (tmp_path / "live-stray.txt").exists()))

    monkeypatch.setattr(live, "refused", refused)
    for _title, step in live.UP_STEPS:
        step()
    no = "дайджест из итога публикации"
    ssh = "git@github.com:Example-Owner/ai-geo-audit.git"
    assert calls == [
        (
            f"{REFUSAL}; нет --backend-digest — {no}; нет --web-digest — {no}",
            ("abc1234",),
            ORIGIN,
            False,
        ),
        (
            f"дерево не на SHA — сначала git checkout --detach {'f' * 40}",
            ("f" * 40, *live.DIGESTS),
            ORIGIN,
            False,
        ),
        (
            "в дереве правки: live-stray.txt — вернуть их и снова up",
            (sha, *live.DIGESTS),
            ORIGIN,
            True,
        ),
        (
            "адрес origin — не https://github.com/<владелец>/<имя>: адрес ssh",
            (sha, *live.DIGESTS),
            ssh,
            False,
        ),
        (
            "образ backend: нет в реестре или нет доступа — повтор после публикации",
            (sha, *live.DIGESTS),
            ORIGIN,
            False,
        ),
    ]
    assert origin == [ORIGIN] and not (tmp_path / "live-stray.txt").exists()


def test_a187_live_up_steps_take_their_changes_back_on_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Красный отказ не оставляет следа шага: лишний файл снят, origin возвращён."""
    live = load()
    monkeypatch.setattr(live, "SERVICE", tmp_path)
    origin = fake_git(live, monkeypatch, "a" * 40)

    def red(_said: str, *_args: str) -> None:
        raise live.LiveError("отказ up — не тот")

    monkeypatch.setattr(live, "refused", red)
    for step in (live.step_up_tree, live.step_up_origin):
        with pytest.raises(live.LiveError):
            step()
    assert origin == [ORIGIN] and not (tmp_path / "live-stray.txt").exists()


def test_a187_live_machine_snapshot_and_git_of_the_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Снимок «как до» — образы, контейнеры и сети докера по Id, по порядку, и байты файла
    сервера; `git` — в каталоге копии сервиса (L88: тела помощников исполняются, не подменены;
    заметка третьей к T4)."""
    live = load()
    monkeypatch.setattr(live, "SERVICE", tmp_path)
    (tmp_path / ".env").write_bytes(b"SITE_DOMAIN=example.test\n")
    answers = {
        ("docker", "images", "-q", "--no-trunc"): "i2\ni1\n",
        ("docker", "ps", "-aq", "--no-trunc"): "c1\n",
        ("docker", "network", "ls", "-q", "--no-trunc"): "n2\nn1\n",
    }
    seen: list[tuple[str, ...]] = []

    def run(*argv: str, env: Any = None) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        return subprocess.CompletedProcess(list(argv), 0, answers.get(argv, "a" * 40 + "\n"), "")

    monkeypatch.setattr(live, "run", run)
    want = (["i1", "i2"], ["c1"], ["n1", "n2"], b"SITE_DOMAIN=example.test\n")
    assert live.machine() == want
    assert live.head() == "a" * 40
    assert seen == [*answers, ("git", "-C", str(tmp_path), "rev-parse", "HEAD")]


def test_a187_live_tree_step_red_when_the_tree_moved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """После отказов HEAD на чужом SHA — красное «дерево переключено»: `up` дерево не трогает, и
    шаг это сверяет; лишний файл снят и тогда."""
    live = load()
    monkeypatch.setattr(live, "SERVICE", tmp_path)
    fake_git(live, monkeypatch, "f" * 40)
    monkeypatch.setattr(live, "refused", lambda _said, *_args: None)
    with pytest.raises(live.LiveError, match="дерево переключено"):
        live.step_up_tree()
    assert not (tmp_path / "live-stray.txt").exists()
