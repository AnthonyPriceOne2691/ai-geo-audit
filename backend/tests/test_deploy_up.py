"""Скрипт выката, вход `deploy.py up` (Ч1.6в-1): A187, строки 1–3 — полный SHA и оба дайджеста,
дерево на SHA, путь образов только из адреса `origin` вида https://github.com/<владелец>/<имя>.
Отказ — до первой команды докера, словами, без адреса и значений; дерево скрипт не переключает.
Машина — подставной исполнитель с записями пробы `git` (`deploy_records`); без Docker и без
сети."""

from __future__ import annotations

import io
import json
import shlex
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import (
    URLS,
    base_images,
    changed,
    make_ctx,
    server_values,
    tool,
    tree_roles,
    write_env,
)

#: Образы db и redis — из настоящего основного файла compose.
BASE_IMAGES = base_images()
BACKEND, WEB = "sha256:" + "be" * 32, "sha256:" + "0e" * 32
GOOD = (rec.SHA, "--backend-digest", BACKEND, "--web-digest", WEB)
NO_DIGEST = "нет {} — дайджест из итога публикации"
BAD_DIGEST = "{} — не sha256:<64 знака hex>"
NOT_SHA = "SHA — не 40 знаков hex строчными"
ORIGIN = "адрес origin — не https://github.com/<владелец>/<имя>: "
#: Части выдуманных адресов `origin`, которых нет в выводе и журнале ни при каком отказе (A183).
SECRET_PARTS = ("Example-Owner", "example-owner", "gitlab", "8443", "deployer", "tok")
#: Строка перед итогом каждого отказа шагов `up` — словами показа 6в-1 (заметка ведущей 2026-11-30).
UNTOUCHED = "отказ до изменений: стек и файл сервера не тронуты"
#: Отказ любого шага — куда вернуть дерево (план 6в-1, срез 2): истории выкатов до 6в-2 нет.
NO_PREVIOUS = "прежнего выката нет"
#: Путь образов из `origin` записи — строчными; метка — SHA, ссылка правил — по дайджесту флага.
PATH = "ghcr.io/example-owner/ai-geo-audit"
TAGGED = {role: f"{PATH}-{role}:{rec.SHA}" for role in ("backend", "web")}
PINNED = {"backend": f"{PATH}-backend@{BACKEND}", "web": f"{PATH}-web@{WEB}"}
#: Скачивание — изменение машины, что отказ `up` допускает: образы остаются, в стек не идут.
PULLS = (("docker", "pull"),)
END = "стек поднят, сверка — ок"
#: Снятие разового контейнера по имени не прошло (решение ведущей 2026-12-01): само отказало или
#: вернуло не 0; у `-f` имени, которого нет, — код 0 без вывода (проба 2026-12-01T11:08:47Z).
RM_FAILED = [
    pytest.param(tool.RefusedError("docker rm: не запустилась (выдумано)"), id="rm-refused"),
    pytest.param((1, "", "Error response from daemon: (выдумано)"), id="rm-code-1"),
]


def left(name: str) -> str:
    """Хвост отказа, когда разовый контейнер не снят: что осталось и как снять."""
    return f"контейнер {name} не снят — docker rm -f {name}"


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Копия на SHA, чистая, `origin` — адрес GitHub; файл сервера после `env-init` и
    `put-secret`; реестр отдаёт по метке SHA образы с дайджестами из флагов; исполнитель
    подставной (L38)."""
    made = make_ctx(tmp_path, monkeypatch)
    made.runner.become(rec.server_machine())  # сервер до первого выката: своего стека нет
    for role, tagged in TAGGED.items():
        made.runner.images[tagged] = (0, rec.repo_digests(PINNED[role]))
    write_env(made, server_values())
    tree_roles(made)
    return made


def up(ctx: Any, *argv: str) -> tuple[int, str]:
    """Код `deploy.py up` и журнал хода; отказ разбора аргументов — его код и пустой журнал:
    до кода `up` тесты краснеют на утверждении, а не на `SystemExit` (L199)."""
    ctx.out = io.StringIO()
    try:
        code = tool.main(["up", *argv], ctx)
    except SystemExit as exc:
        return int(exc.code or 0), ""
    logs = sorted(ctx.paths.deploy_dir.glob("*-up.log"))
    return code, logs[-1].read_text(encoding="utf-8") if logs else ""


#: Команды, что только читают машину: `git` копии, `deploy.py check`, снимок соседа, сверка
#: образов; `docker compose … config` — тоже чтение.
READS = (
    ("git",),
    ("ss",),
    ("ip",),
    ("cat",),
    ("find",),
    ("docker", "ps"),
    ("docker", "info"),
    ("docker", "container", "inspect"),
    ("docker", "image", "inspect"),
    ("docker", "network", "ls"),
    ("docker", "network", "inspect"),
    ("docker", "volume", "ls"),
)


def changes(
    calls: list[tuple[tuple[str, ...], dict[str, str]]], allow: tuple[tuple[str, ...], ...] = ()
) -> list[str]:
    """Команды, что не только читают машину и не из допущенных `allow`, — началом команды."""
    return [
        " ".join(argv[:3])
        for argv, _env in calls
        if not any(argv[: len(read)] == read for read in (*READS, *allow))
        and not (argv[:2] == ("docker", "compose") and "config" in argv)
    ]


def rows(log: str) -> list[str]:
    """Строки журнала хода без времени."""
    return [row.partition(" ")[2] for row in log.splitlines()]


def refusal(
    ctx: Any, *argv: str, machine: bool = False, allow: tuple[tuple[str, ...], ...] = ()
) -> str:
    """Отказ `up`: код 1, файл сервера как до, и вывод говорит это словами строкой перед итогом;
    до `deploy.py check` — ни одной команды, кроме чтения `git`, с ним (`machine`) — машину только
    читал, кроме допущенного `allow`. Текст — из итога журнала, вывод — тот же."""
    before = ctx.paths.env_file.read_bytes()
    code, log = up(ctx, *argv)
    assert code == 1
    if machine:
        assert changes(ctx.runner.calls, allow) == []
    else:
        assert [argv[0] for argv, _env in ctx.runner.calls if argv[0] != "git"] == []
    assert ctx.paths.env_file.read_bytes() == before
    assert ctx.out.getvalue() == log
    found = rows(log)
    assert found[-3:-1] == [NO_PREVIOUS, UNTOUCHED]
    return found[-1].removeprefix("итог: отказ — ")


@pytest.mark.parametrize(
    ("argv", "reason"),
    [
        pytest.param(GOOD[:1] + GOOD[3:], NO_DIGEST.format("--backend-digest"), id="no-backend"),
        pytest.param(GOOD[:3], NO_DIGEST.format("--web-digest"), id="no-web"),
        pytest.param((rec.SHA[:39], *GOOD[1:]), NOT_SHA, id="short-sha"),
        pytest.param((rec.SHA + "0", *GOOD[1:]), NOT_SHA, id="long-sha"),
        pytest.param((rec.SHA.upper(), *GOOD[1:]), NOT_SHA, id="upper-sha"),
        pytest.param(
            (*GOOD[:2], BACKEND[:-1], *GOOD[3:]), BAD_DIGEST.format("--backend-digest"), id="short"
        ),
        pytest.param((*GOOD[:4], WEB + "0e"), BAD_DIGEST.format("--web-digest"), id="long-digest"),
        pytest.param(
            (*GOOD[:4], "sha512:" + "0e" * 32), BAD_DIGEST.format("--web-digest"), id="sha512"
        ),
        pytest.param(
            (rec.SHA[:7],),
            "; ".join(
                (NOT_SHA, NO_DIGEST.format("--backend-digest"), NO_DIGEST.format("--web-digest"))
            ),
            id="all-at-once",
        ),
    ],
)
def test_input_refused_before_any_command(ctx: Any, argv: tuple[str, ...], reason: str) -> None:
    """A187, строка 1: без дайджеста, с SHA не из 40 знаков hex — отказ до любой команды."""
    assert refusal(ctx, *argv) == "вход: " + reason
    assert ctx.runner.calls == []


def test_head_not_on_sha_names_checkout(ctx: Any) -> None:
    """A187, строка 2: `HEAD` не на SHA — отказ с готовой командой; дерево скрипт не трогает,
    подставной исполнитель краснеет на любом `git`, кроме чтения. Команда — словами `shlex`
    (L204)."""
    ctx.runner.git["rev-parse"] = tool.Result(0, "f" * 40 + "\n", "")
    reason, _, command = refusal(ctx, *GOOD).partition(" — сначала ")
    assert reason == "дерево не на SHA"
    assert shlex.split(command) == ["git", "checkout", "--detach", rec.SHA]
    assert [argv[4:] for argv, _env in ctx.runner.calls] == [("rev-parse", "HEAD")]


def test_dirty_tree_names_changed_files(ctx: Any) -> None:
    """A187, строка 2: правка руками и лишний файл — отказ с их именами, как их пишет `git`."""
    ctx.runner.git["status"] = tool.Result(0, rec.DIRTY, "")
    said = 'в дереве правки: deploy/deploy.py, "new file.txt" — вернуть их и снова up'
    assert refusal(ctx, *GOOD) == said


@pytest.mark.parametrize(
    ("verb", "answer", "reason"),
    [
        pytest.param(
            "rev-parse",
            rec.DUBIOUS,
            "git: клон не от root («dubious ownership») — клон от root, по памятке",
            id="dubious",
        ),
        pytest.param(
            "rev-parse",
            (128, "", "fatal: not a git repository (or any of the parent directories): .git\n"),
            "git rev-parse: код 128 — запустить руками",
            id="not-a-clone",
        ),
        pytest.param(
            "remote", rec.NO_ORIGIN, "git remote: код 2 — запустить руками", id="no-origin"
        ),
    ],
)
def test_git_refusal_names_cause(
    ctx: Any, verb: str, answer: tuple[int, str, str], reason: str
) -> None:
    """Клон не от root — своя причина, а не «дерево не на SHA» (L89, L134); прочий отказ `git` —
    код без текста ошибки."""
    ctx.runner.git[verb] = tool.Result(*answer)
    assert refusal(ctx, *GOOD) == reason


def test_script_failure_does_not_claim_untouched(ctx: Any) -> None:
    """L205: «не тронуты» говорят шаги, что знают, где стоят, — на опознанном отказе; сбой скрипта
    (ответ `git` не строка) — только вид ошибки, без этой строки."""
    ctx.runner.git["status"] = tool.Result(0, None, "")
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert [row.partition(" ")[2] for row in log.splitlines()][-2:] == [
        "up: начало",
        "итог: сбой скрипта — AttributeError",
    ]


def with_user(user_part: str) -> str:
    """Адрес с учётными данными — из частей: в исходнике нет адреса `схема://:…@` (A122, L80)."""
    return "https://" + user_part + "@github.com/Example-Owner/ai-geo-audit"


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("https://gitlab.example.test/Example-Owner/ai-geo-audit", "хост — не github.com или порт"),
        ("https://github.com:8443/Example-Owner/ai-geo-audit", "хост — не github.com или порт"),
        ("http://github.com/Example-Owner/ai-geo-audit", "схема не https"),
        ("git@github.com:Example-Owner/ai-geo-audit.git", "адрес ssh"),
        ("ssh://git@github.com/Example-Owner/ai-geo-audit", "адрес ssh"),
        (with_user("deployer"), "учётные данные в адресе"),
        (with_user(":" + "tok"), "учётные данные в адресе"),
        (with_user(""), "учётные данные в адресе"),
        (with_user(":"), "учётные данные в адресе"),
        ("https://github.com/Example-Owner/ai-geo-audit/tree", "путь — не /<владелец>/<имя>"),
        ("https://github.com/Example-Owner", "путь — не /<владелец>/<имя>"),
        ("https://github.com//ai-geo-audit", "путь — не /<владелец>/<имя>"),
        ("https://github.com/Example-Owner/", "в конце .git или /"),
        ("https://github.com/Example-Owner/ai-geo-audit.git", "в конце .git или /"),
        ("https://github.com/Example-Owner/ai-geo-audit?tab=1", "запрос или якорь"),
        ("https://github.com/Example-Owner/ai-geo-audit#readme", "запрос или якорь"),
        ("https://github.com/Example-Owner/ai_geo_audit_", "владелец или имя — не для пути образа"),
        ("https://[github.com/Example-Owner/ai-geo-audit", "адрес не разобран"),
        ("https://github.com:x/Example-Owner/ai-geo-audit", "адрес не разобран"),
        (
            "http://deployer@gitlab.example.test/Example-Owner/ai-geo-audit/tree?tab=1",
            "схема не https; учётные данные в адресе; хост — не github.com или порт; "
            "запрос или якорь; путь — не /<владелец>/<имя>",
        ),
    ],
)
def test_origin_not_github_https_refused(ctx: Any, url: str, reason: str) -> None:
    """A187, строка 3: адрес `origin` не вида https://github.com/<владелец>/<имя> — отказ до
    первой команды докера, что не так — словами, без адреса (L208: `@` в части хоста, L209:
    разбор внутри `try`)."""
    ctx.runner.git["remote"] = tool.Result(0, url + "\n", "")
    assert refusal(ctx, *GOOD) == ORIGIN + reason
    assert [part for part in SECRET_PARTS if part in ctx.out.getvalue()] == []


def test_up_checks_entry_and_touches_nothing(ctx: Any) -> None:
    """Вход годен: первыми — три читающие команды `git` в каталоге копии, дальше машину только
    читает, кроме скачивания образов, разовых контейнеров (`--rm`) и снятия сетей, что завёл
    разовый старт; конец — «стек поднят, сверка — ок», код 0 (6в-3); в файле сервера — только
    строки образов по дайджесту (6в-2а, срез 2), прочие строки как до."""
    before = ctx.paths.env_file.read_bytes()
    code, log = up(ctx, *GOOD)
    assert code == 0
    found = rows(log)
    assert found[:2] == [
        "up: начало",
        "вход сверен: SHA, оба дайджеста, дерево на SHA, адрес origin",
    ]
    assert found[-2:] == [END, "итог: ок"]
    reads = [("rev-parse", "HEAD"), ("status", "--porcelain"), ("remote", "get-url", "origin")]
    prefix = ("git", "--no-optional-locks", "-C", str(ctx.paths.service))
    assert [argv for argv, _env in ctx.runner.calls[:3]] == [(*prefix, *verb) for verb in reads]
    allowed = (*PULLS, ("docker", "run"), ("docker", "compose"), ("docker", "network", "rm"))
    assert changes(ctx.runner.calls, allowed) == []
    lines = {"BACKEND_IMAGE": PINNED["backend"], "WEB_IMAGE": PINNED["web"]}
    assert ctx.paths.env_file.read_text(encoding="utf-8") == tool.replaced(before.decode(), lines)


def test_images_pulled_by_sha_tag_and_digests_checked(ctx: Any) -> None:
    """A187, строка 4: backend и web — `docker pull` по метке SHA со своим пределом времени, затем
    дайджест — запись ровно `<путь>@<дайджест флага>` в RepoDigests, где бы она ни стояла в списке;
    строка хода — без адресов."""
    other = f"{PATH}-web@sha256:{'11' * 32}"
    ctx.runner.images[TAGGED["web"]] = (0, rec.repo_digests(other, PINNED["web"]))
    code, log = up(ctx, *GOOD)
    assert code == 0
    pulls = [
        (argv, limit)
        for (argv, _env), limit in zip(ctx.runner.calls, ctx.runner.timeouts, strict=True)
        if argv[:2] == ("docker", "pull") and argv[2].startswith(PATH)
    ]
    want = [(("docker", "pull", TAGGED[role]), tool.PULL_TIMEOUT) for role in ("backend", "web")]
    assert pulls == want
    assert tool.PULL_TIMEOUT > tool.TIMEOUT
    assert "образы backend и web: скачаны по метке SHA, дайджесты сверены" in rows(log)
    assert PATH not in log


@pytest.mark.parametrize(
    ("role", "answer", "reason"),
    [
        pytest.param(
            "backend",
            (1, rec.PULL_DENIED),
            "нет в реестре или нет доступа — повтор после публикации",
            id="denied",
        ),
        pytest.param(
            "web",
            (1, rec.PULL_UNKNOWN),
            "метки SHA в реестре нет — повтор после публикации",
            id="manifest-unknown",
        ),
        pytest.param(
            "backend",
            (1, rec.PULL_NO_HOST),
            "реестр не ответил — повтор позже, после паузы",
            id="no-host",
        ),
        pytest.param(
            "web",
            (1, "Error response from daemon: иной ответ (выдуман)\n"),
            "docker pull — код 1, ответ не разобран — запустить руками",
            id="other",
        ),
    ],
)
def test_registry_answer_is_a_refusal_in_words(
    ctx: Any, role: str, answer: tuple[int, str], reason: str
) -> None:
    """A187, строка 4: ответ реестра — по записям раннера (прогон 46388132610): нет пакета или
    доступа, нет метки, реестр не ответил; иной — код без текста ответа (в нём адрес). Отказ — до
    любого изменения стека и файла сервера: скачанное остаётся на машине, не снимается."""
    ctx.runner.pulls[TAGGED[role]] = answer
    assert refusal(ctx, *GOOD, machine=True, allow=PULLS) == f"образ {role}: {reason}"
    pulled = [argv[2] for argv, _env in ctx.runner.calls if argv[:2] == ("docker", "pull")]
    assert pulled == [TAGGED["backend"], TAGGED["web"]][: 1 + (role == "web")]


def test_pull_time_limit_is_a_registry_silence(ctx: Any) -> None:
    """Предел времени скачивания — «реестр не ответил» с пределом; повтор — человеком."""
    ctx.runner.pulls[TAGGED["backend"]] = tool.TimedOutError("docker pull: не уложилась в 600 с")
    said = refusal(ctx, *GOOD, machine=True, allow=PULLS)
    limit = f"{tool.PULL_TIMEOUT:g}"
    assert said == f"образ backend: реестр не ответил за {limit} с — повтор позже, после паузы"


MISMATCH = "дайджест в реестре не тот, что в итоге публикации — сверить итог джобы публикации"


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        pytest.param(
            (0, rec.repo_digests(f"{PATH}-backend@sha256:{'11' * 32}")), MISMATCH, id="other"
        ),
        pytest.param((0, rec.repo_digests(f"{PATH}-web@{BACKEND}")), MISMATCH, id="other-path"),
        pytest.param((1, ""), "дайджест не прочитан — docker image inspect, код 1", id="unread"),
    ],
)
def test_digest_mismatch_is_a_refusal(ctx: Any, answer: tuple[int, str], reason: str) -> None:
    """A187, строка 4: на метку SHA реестр отдал другой дайджест — отказ до изменений стека; сверка
    — по точной записи пути и дайджеста, а не по первой записи и не по одному дайджесту."""
    ctx.runner.images[TAGGED["backend"]] = answer
    assert refusal(ctx, *GOOD, machine=True, allow=PULLS) == f"образ backend: {reason}"


def test_up_runs_check_with_the_lines_of_the_check_command(ctx: Any) -> None:
    """A187, порядок: после входа — `deploy.py check` той же функцией, что команда `check`: те же
    строки сразу за строкой входа (A185, A189)."""
    assert tool.main(["check"], ctx) == 0
    logs = sorted(ctx.paths.deploy_dir.glob("*-check.log"))
    checked = rows(logs[-1].read_text(encoding="utf-8"))[1:-1]
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert checked[-1].startswith("проверено строк: ")
    assert rows(log)[2 : 2 + len(checked)] == checked


def test_check_refusal_is_an_up_refusal_before_any_change(ctx: Any) -> None:
    """A187, A185: отказ `deploy.py check` — отказ `up` той же строкой, до первого изменения:
    машину только читал, файл сервера как до."""
    write_env(ctx, server_values(ALERT_TELEGRAM_CHAT_ID="CHANGE_ME"))
    said = refusal(ctx, *GOOD, machine=True)
    assert said == "отказ в строках: файл окружения — поправить и снова deploy.py check"


def test_image_paths_lowercase_from_origin() -> None:
    """Путь образов — `ghcr.io/<владелец>/<имя>-backend` и `-web` строчными, как в джобе
    публикации 6в-5; ни другого реестра, ни пути по умолчанию."""
    assert tool.image_paths("https://github.com/Example-Owner/AI-Geo-Audit") == (
        "ghcr.io/example-owner/ai-geo-audit-backend",
        "ghcr.io/example-owner/ai-geo-audit-web",
    )


def pulled(ctx: Any) -> list[str]:
    """Что `up` качал — ссылками, по порядку."""
    return [argv[2] for argv, _env in ctx.runner.calls if argv[:2] == ("docker", "pull")]


def test_db_and_redis_by_compose_digest_only_if_missing(ctx: Any) -> None:
    """A187, строка 4: db и redis — по дайджесту из файла compose, только если их нет на машине:
    предел скачиваний Docker Hub общий с соседом (план, Risks); строка хода — без ссылок."""
    ctx.runner.images[BASE_IMAGES["redis"]] = (0, f"sha256:{'ab' * 32}\n")
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert pulled(ctx) == [TAGGED["backend"], TAGGED["web"], BASE_IMAGES["db"]]
    calls = zip(ctx.runner.calls, ctx.runner.timeouts, strict=True)
    limits = [limit for (argv, _env), limit in calls if argv[:2] == ("docker", "pull")]
    assert limits == [tool.PULL_TIMEOUT] * 3  # у скачивания db и redis — тот же свой предел
    states = "db — скачан по дайджесту из файла compose, redis — был на машине"
    assert f"образы db и redis: {states}" in rows(log)
    assert all(image not in log for image in BASE_IMAGES.values())


@pytest.mark.parametrize(
    ("service", "answer", "reason"),
    [
        pytest.param(
            "db",
            (1, "Error response from daemon: иной ответ (выдуман)\n"),
            "нет на машине, docker pull — код 1 — запустить руками",
            id="db-pull",
        ),
        pytest.param(
            "redis",
            tool.TimedOutError("docker pull: не уложилась в 600 с"),
            f"реестр не ответил за {tool.PULL_TIMEOUT:g} с — повтор позже, после паузы",
            id="redis-time-limit",
        ),
    ],
)
def test_db_or_redis_not_pulled_is_a_refusal(
    ctx: Any, service: str, answer: Any, reason: str
) -> None:
    """Нет db или redis на машине и не скачан — отказ до изменений стека (разведка 2026-11-30,
    решение ведущей): записей Docker Hub нет — ответ не разбирается, только код; предел — «реестр
    не ответил»."""
    ctx.runner.pulls[BASE_IMAGES[service]] = answer
    assert refusal(ctx, *GOOD, machine=True, allow=PULLS) == f"образ {service}: {reason}"


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        pytest.param(
            (0, rec.prod_config("postgres:16-alpine", BASE_IMAGES["redis"])),
            "образ db: в файле compose не по дайджесту — сверить файл",
            id="tag-only",
        ),
        pytest.param((1, ""), "docker compose config: код 1 — запустить руками", id="config"),
        *(
            pytest.param(
                (0, out),
                "ответ docker compose config не разобран — сверить с записями тестов",
                id=name,
            )
            # Не той формы — отказ «не разобран», а не сбой скрипта (порчи третьей к срезу 2).
            for out, name in (
                ("[]\n", "shape"),
                ("{}\n", "no-services"),
                ('{"services": []}\n', "services-list"),
            )
        ),
    ],
)
def test_compose_images_not_by_digest_are_a_refusal(
    ctx: Any, answer: tuple[int, str], reason: str
) -> None:
    """Образ db или redis в файле compose не по дайджесту, конфиг не прочитан или не той формы —
    отказ до скачивания db и redis."""
    ctx.runner.answers["compose prod"] = answer
    assert refusal(ctx, *GOOD, machine=True, allow=PULLS) == reason
    assert pulled(ctx) == [TAGGED["backend"], TAGGED["web"]]


#: Правила `--prod` — разовый контейнер с нашей приставкой; на отказе он снимается сам (`--rm`).
RULES_NAME = "ai-geo-audit-up-rules"
RUNS = (("docker", "pull"), ("docker", "run"), ("docker", "rm"))


def test_prod_rules_run_in_the_pulled_image_without_network(ctx: Any) -> None:
    """A187, строка 5: правила `--prod` — внутри скачанного образа backend по дайджесту флага,
    только с машины, без сети, из чужого каталога (модуль — из установленного пакета), со своим
    пределом; на stdin — конфиг своих файлов без файла сервера (как шаг A89 оракула)."""
    config = ctx.runner.answers["compose prod"][1].encode()  # до подъёма: машина после — своя
    code, log = up(ctx, *GOOD)
    assert code == 0
    found = [
        (argv, data, limit)
        for (argv, _env), data, limit in zip(
            ctx.runner.calls, ctx.runner.stdins, ctx.runner.timeouts, strict=True
        )
        if argv[:2] == ("docker", "run") and RULES_NAME in argv  # `alembic heads` сверки — свой
    ]
    flags = (
        "--rm",
        "-i",
        "--pull",
        "never",
        "--network",
        "none",
        "-w",
        "/tmp",
        "--name",
        RULES_NAME,
    )
    module = ("-m", "ai_geo_audit.ops.stack_rules", "--prod")
    argv = ("docker", "run", *flags, "--entrypoint", "python", PINNED["backend"], *module)
    assert found == [(argv, config, tool.START_TIMEOUT)]
    assert "правила --prod в образе: сервисов 5, правил 31, нарушений 0" in rows(log)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        pytest.param(
            (1, rec.RULES_BAD), "; ".join(rec.RULES_BAD.splitlines()[:-1]), id="violations"
        ),
        pytest.param((2, rec.RULES_REFUSED), "отказ: ввод не JSON", id="input-refused"),
        pytest.param((125, ""), "код 125 — запустить руками", id="docker"),
        pytest.param((0, ""), "код 0 — запустить руками", id="no-total"),
        # Несогласные код и итог — выдуманы: модуль так не отвечает, но `up` судит обе приметы.
        pytest.param(
            (0, "итог: сервисов 5, правил 31, нарушений 2\n"),
            "код 0 — запустить руками",
            id="zero-red",
        ),
        pytest.param((1, rec.RULES_OK), "код 1 — запустить руками", id="one-clean"),
    ],
)
def test_prod_rules_refusal_names_the_rule(ctx: Any, answer: tuple[int, str], reason: str) -> None:
    """A187, строка 5: нарушение правил — отказ кодом правила, сервисом и именем переменной —
    значений в строках правил нет; отказ модуля — его строкой; иное — код. До изменений стека."""
    ctx.runner.answers["rules"] = answer
    said = refusal(ctx, *GOOD, machine=True, allow=RUNS)
    assert said == f"правила --prod в образе: {reason}"


def test_prod_rules_time_limit_removes_the_one_off_container(ctx: Any) -> None:
    """Разовый контейнер упёрся в предел — `docker rm -f` по его имени с нашей приставкой, затем
    отказ предела (решение ведущей 2026-11-30); чужое не трогает."""
    ctx.runner.answers["rules"] = tool.TimedOutError("docker run: не уложилась в 180 с")
    said = refusal(ctx, *GOOD, machine=True, allow=RUNS)
    assert said == "docker run: не уложилась в 180 с"
    removed = [argv for argv, _env in ctx.runner.calls if argv[:2] == ("docker", "rm")]
    assert removed == [("docker", "rm", "-f", RULES_NAME)]


def test_prod_rules_time_limit_with_the_container_left_is_not_untouched(ctx: Any) -> None:
    """П. 1 приёмки третьей к `cff4610` (решение ведущей 2026-12-01): контейнер правил упёрся в
    предел, а снятие по имени вернуло не 0 — общий путь `one_off`: отказ называет контейнер и
    команду снять, «стек и файл сервера не тронуты» не говорит — на машине след."""
    ctx.runner.answers["rules"] = tool.TimedOutError("docker run: не уложилась в 180 с")
    ctx.runner.answers["docker rm"] = (1, "", "Error response from daemon: (выдумано)")
    code, log = up(ctx, *GOOD)
    assert code == 1
    why = f"docker run: не уложилась в 180 с; {left(RULES_NAME)}"
    assert rows(log)[-2:] == [NO_PREVIOUS, f"итог: отказ — {why}"]


#: Сети, что заводит разовый старт на чистом сервере: migrate — data, api — ещё front.
OURS = ["ai-geo-audit_data", "ai-geo-audit_front"]
#: После разового старта отказ допускает и его следы: контейнер compose и снятие своих сетей.
STARTS = (*RUNS, ("docker", "compose"), ("docker", "network", "rm"))


def project_nets(ctx: Any) -> list[str]:
    """Сети машины с приставкой проекта — по именам."""
    names = (json.loads(line)["name"] for line in ctx.runner.networks)
    return sorted(name for name in names if name.startswith("ai-geo-audit_"))


def starts(ctx: Any) -> list[tuple[tuple[str, ...], dict[str, str], float]]:
    """Разовые старты `compose run` — команда, окружение, предел."""
    calls = zip(ctx.runner.calls, ctx.runner.timeouts, strict=True)
    return [
        (argv, env, limit)
        for (argv, env), limit in calls
        if argv[:2] == ("docker", "compose") and "ai_geo_audit.ops.config_check" in argv
    ]


def test_first_start_of_migrate_and_api_then_its_networks_dropped(ctx: Any) -> None:
    """A187, строка 5: разовый старт migrate и api — разбор конфига без старта
    (`ops.config_check`) разовым контейнером compose; новые образы — окружением процесса, файл
    сервера на время старта не тронут; годность — по stdout (L184). Сети, что завёл старт, сняты —
    стек не тронут (решение ведущей 2026-11-30). Третий файл — сброс `depends_on`: без него
    `run --no-deps` заводит том базы (пробы Г и Д, решение ведущей 2026-12-02)."""
    before = ctx.paths.env_file.read_bytes()
    ctx.runner.watch = ctx.paths.env_file
    code, log = up(ctx, *GOOD)
    assert code == 0
    service = ctx.paths.service
    head = ("docker", "compose", "--project-name", "ai-geo-audit")
    head += ("--file", str(service / "docker-compose.yml"))
    head += ("--file", str(service / "docker-compose.prod.yml"))
    head += ("--file", str(service / "deploy" / "one-off-start.yml"))
    env = {"BACKEND_IMAGE": PINNED["backend"], "WEB_IMAGE": PINNED["web"]}
    check = ("python", "-m", "ai_geo_audit.ops.config_check")
    run = ("run", "--rm", "-T", "--no-deps", "--name")
    want = [
        ((*head, *run, f"ai-geo-audit-up-{name}", name, *check, name), env, tool.START_TIMEOUT)
        for name in ("migrate", "api")
    ]
    assert starts(ctx) == want
    found = rows(log)
    good = "migrate — годен, проверено имён: 31; api — годен, проверено имён: 35"
    assert f"разовый старт: {good}" in found
    calls = ctx.runner.calls
    dropped = [argv[3] for argv, _env in calls if argv[:3] == ("docker", "network", "rm")]
    assert dropped == OURS
    assert f"сети разового старта: сняты: {', '.join(OURS)}" in found
    assert project_nets(ctx) == []
    seen = zip(calls, ctx.runner.seen, strict=True)
    runs = [file for (argv, _env), file in seen if "ai_geo_audit.ops.config_check" in argv]
    assert runs == [before, before]


def test_project_networks_that_were_there_stay(ctx: Any) -> None:
    """Сети проекта, что были до этого `up`, он не снимает: только заведённые разовым стартом;
    чужие — тем более (подставной исполнитель краснеет на снятии не своей сети)."""
    ctx.runner.networks.append(rec.network_line(OURS[0], "ai-geo-audit"))
    code, _log = up(ctx, *GOOD)
    assert code == 0
    calls = ctx.runner.calls
    dropped = [argv[3] for argv, _env in calls if argv[:3] == ("docker", "network", "rm")]
    assert dropped == OURS[1:]
    assert project_nets(ctx) == OURS[:1]
    ctx.runner.networks.append(rec.network_line(OURS[1], "ai-geo-audit"))
    code, log = up(ctx, *GOOD)
    assert code == 0
    assert "сети разового старта: новых нет" in rows(log)
    assert project_nets(ctx) == OURS


@pytest.mark.parametrize(
    ("service", "answer", "reason"),
    [
        pytest.param(
            "migrate",
            (1, "", rec.CONFIG_INVALID),
            "Процесс «migrate» не стартует, негодные настройки: DB_POOL_SIZE — Input should be "
            "less than or equal to 50",
            id="migrate-invalid",
        ),
        pytest.param(
            "api",
            (1, "", rec.CONFIG_PLACEHOLDER),
            "Процесс «api» не стартует в боевом режиме: ALERT_TELEGRAM_BOT_TOKEN — стоит заглушка "
            "из .env.example — токен бота тревог",
            id="api-placeholder",
        ),
        pytest.param(
            "migrate",
            (125, "", "Error response from daemon: иной ответ (выдуман)\n"),
            "код 125 — запустить руками",
            id="compose",
        ),
        pytest.param(
            "api", (0, "иной вывод (выдуман)\n"), "код 0 — запустить руками", id="no-line"
        ),
        # Выдуманы: строка годности не того процесса, она же с лишней строкой (порча третьей
        # `fullmatch` → `search`) и шум compose после строк проверки.
        pytest.param(
            "api", (0, rec.config_good("migrate", 31)), "код 0 — запустить руками", id="other"
        ),
        pytest.param(
            "migrate",
            (0, rec.config_good("migrate", 31) + "иная строка (выдумана)\n"),
            "код 0 — запустить руками",
            id="extra-line",
        ),
        pytest.param(
            "api",
            (1, "", rec.CONFIG_PLACEHOLDER + " Container ai-geo-audit-up-api  Removed\n"),
            "Процесс «api» не стартует в боевом режиме: ALERT_TELEGRAM_BOT_TOKEN — стоит заглушка "
            "из .env.example — токен бота тревог",
            id="noise-after",
        ),
    ],
)
def test_first_start_refusal_names_the_variable(
    ctx: Any, service: str, answer: tuple[int, ...], reason: str
) -> None:
    """A187, строка 5: разовый старт отказал — отказ с именем переменной и причиной из строк
    проверки, без шума compose и значений; иное — код. Сети старта сняты и на отказе."""
    ctx.runner.answers[f"start {service}"] = answer
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == f"разовый старт {service}: {reason}"
    started = [argv[-1] for argv, _env, _limit in starts(ctx)]
    assert started == ["migrate", "api"][: 1 + (service == "api")]
    assert project_nets(ctx) == []


def test_first_start_interrupt_removes_the_container_by_name(ctx: Any) -> None:
    """Находка 5 приёмки третьей к срезу 3 (решение ведущей 2026-12-01): Ctrl-C во время
    разового старта — разовый контейнер снят по имени сразу после команды: имя у разового migrate
    и у следующего `up` свободно; обрыв идёт дальше; изменений ещё не было — строки «обрыв после
    изменений» и подсказки отказа нет (решение ведущей 2026-12-01: подсказка — на обрыве после
    изменений)."""
    ctx.runner.answers["start migrate"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        up(ctx, *GOOD)
    calls = [argv for argv, _env in ctx.runner.calls]
    at = next(i for i, argv in enumerate(calls) if "ai_geo_audit.ops.config_check" in argv)
    assert calls[at + 1] == ("docker", "rm", "-f", "ai-geo-audit-up-migrate")
    said = rows(ctx.out.getvalue())
    assert not [row for row in said if row.startswith("обрыв после")] and NO_PREVIOUS not in said


def test_first_start_time_limit_removes_the_container_then_networks(ctx: Any) -> None:
    """Порядок уборки (решение ведущей 2026-11-30): сначала разовый контейнер — `docker rm -f` по
    имени с нашей приставкой, потом сети старта; затем отказ предела."""
    ctx.runner.answers["start api"] = tool.TimedOutError("docker compose: не уложилась в 180 с")
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == "docker compose: не уложилась в 180 с"
    tidy = [
        argv[:4]
        for argv, _env in ctx.runner.calls
        if argv[:3] in (("docker", "rm", "-f"), ("docker", "network", "rm"))
    ]
    assert tidy == [("docker", "rm", "-f", "ai-geo-audit-up-api")] + [
        ("docker", "network", "rm", name) for name in OURS
    ]


@pytest.mark.parametrize("rm", RM_FAILED)
def test_first_start_time_limit_with_the_container_left_is_not_untouched(ctx: Any, rm: Any) -> None:
    """П. 1 приёмки третьей к `cff4610` (решение ведущей 2026-12-01): разовый старт упёрся в
    предел, а снятие по имени не прошло — след на машине: отказ называет контейнер и команду снять,
    без «стек и файл сервера не тронуты»; сети старта сняты."""
    ctx.runner.answers["start migrate"] = tool.TimedOutError("docker compose: не уложилась в 180 с")
    ctx.runner.answers["docker rm"] = rm
    code, log = up(ctx, *GOOD)
    assert code == 1
    why = f"docker compose: не уложилась в 180 с; {left('ai-geo-audit-up-migrate')}"
    assert rows(log)[-2:] == [NO_PREVIOUS, f"итог: отказ — {why}"]
    assert project_nets(ctx) == []


@pytest.mark.parametrize(
    ("start", "said"),
    [
        pytest.param(None, "", id="after-good-start"),
        pytest.param(
            (1, "", rec.CONFIG_INVALID),
            "; до того — разовый старт migrate: Процесс «migrate» не стартует, негодные настройки: "
            "DB_POOL_SIZE — Input should be less than or equal to 50",
            id="after-refusal",
        ),
    ],
)
def test_network_left_is_a_refusal_without_untouched(ctx: Any, start: Any, said: str) -> None:
    """Сеть старта не снялась (к ней подключено чужое) — отказ словами, без «не тронуты»; причина
    отказа старта, если был, — следом (решение ведущей 2026-11-30)."""
    if start is not None:
        ctx.runner.answers["start migrate"] = start
    ctx.runner.attached = {OURS[0]}
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert UNTOUCHED not in found and NO_PREVIOUS in found
    left = f"сети проекта не снялись: {OURS[0]} — к ним подключено чужое, снять руками"
    assert found[-1] == f"итог: отказ — {left}{said}"


def test_network_left_with_our_container_left_names_it_not_foreign(ctx: Any) -> None:
    """Приёмка третьей к `cff4610` (решение ведущей 2026-12-01): разовый контейнер старта не снят —
    к сети проекта подключён наш же контейнер, и она не снимается: «чужое» не говорить, назвать
    контейнер и порядок — `docker rm -f <имя>`, затем сеть; без «не тронуты»."""
    name = "ai-geo-audit-up-migrate"
    ctx.runner.answers["start migrate"] = tool.TimedOutError("docker compose: не уложилась в 180 с")
    ctx.runner.answers["docker rm"] = (1, "", "Error response from daemon: (выдумано)")
    ctx.runner.attached = {OURS[0]}  # к сети подключён неснятый разовый контейнер
    code, log = up(ctx, *GOOD)
    assert code == 1
    fix = f"не снят свой контейнер: docker rm -f {name}, затем сеть"
    then = f"docker compose: не уложилась в 180 с; {left(name)}"
    why = f"сети проекта не снялись: {OURS[0]} — {fix}; до того — {then}"
    assert rows(log)[-2:] == [NO_PREVIOUS, f"итог: отказ — {why}"]


def test_networks_not_rechecked_is_a_refusal_without_untouched(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Сети после старта не прочитаны — сверить, что сняты, нельзя: отказ без «не тронуты»."""
    answers = iter([set(), tool.RefusedError("docker network ls: код 1 — запустить руками")])

    def listed(_ctx: Any) -> set[str]:
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(tool, "project_networks", listed)
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert UNTOUCHED not in found and NO_PREVIOUS in found
    why = "docker network ls: код 1 — запустить руками"
    assert found[-1] == f"итог: отказ — сети проекта не сверены после разового старта: {why}"


def test_neighbor_snapshot_around_the_whole_up(ctx: Any) -> None:
    """A186, порядок A187: после `check` — снимок соседа до первого изменения (скачивания), в
    конце — снимок после и сверка числами, без имён; строка хода перед концом `up`."""
    code, log = up(ctx, *GOOD)
    assert code == 0
    found = rows(log)
    first = next(i for i, row in enumerate(found) if row.startswith("образы backend и web"))
    assert ctx.probe.urls.count(URLS.split(",")[0]) == 6  # по два — `check`, `up` и сверка
    line = "общих 35, перезапусков 0, коды прежние; пропало 0, новых 0"
    assert found.index(f"снимок соседа за up: {line}") < found.index(END)
    assert found[-2:] == [END, "итог: ок"]
    assert first > 0
    calls = [argv for argv, _env in ctx.runner.calls]
    shots = [i for i, argv in enumerate(calls) if argv[:2] == ("docker", "ps")]
    pulls = [i for i, argv in enumerate(calls) if argv[:2] == ("docker", "pull")]
    tidy = [i for i, argv in enumerate(calls) if argv[:3] == ("docker", "network", "rm")]
    stack = ("up", "-d", "--no-build", "--wait", "--wait-timeout", "300")
    raised = max((i for i, argv in enumerate(calls) if argv[-6:] == stack), default=len(calls))
    after = min(i for i in shots if i > max(tidy[-1], raised))  # снимок `up`, дальше — сверка
    assert [i for i in shots if i < after][-1] < pulls[0]  # прежний снимок — до изменений


def test_neighbor_changed_during_up_is_a_refusal(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Сосед изменился между снимками `up` — отказ красной строкой снимка; сети старта уже сняты;
    снимок после — после подъёма (6в-2а): отказ называет сделанное, без «не тронуты» (L205)."""
    real, seen = tool.neighbor_snapshot, []

    def shot(made: Any, urls: str) -> Any:
        seen.append(urls)
        if len(seen) == 4:  # снимок после — у соседа перезапуск
            made.runner.become(changed(rec.server_machine(), "nb-alpha-api-1", restarts=1))
        return real(made, urls)

    monkeypatch.setattr(tool, "neighbor_snapshot", shot)
    code, log = up(ctx, *GOOD)
    assert code == 1
    line = "общих 35, перезапусков 1, коды прежние; пропало 0, новых 0 — красное: RestartCount 1"
    done = "строки образов в файле сервера; подъём db и redis; скрипт ролей; разовый migrate; "
    done += "подъём стека"
    assert rows(log)[-3:] == [
        NO_PREVIOUS,
        f"отказ после изменений: сделано — {done}",
        f"итог: отказ — снимок соседа за up: {line}",
    ]
    assert project_nets(ctx) == []
