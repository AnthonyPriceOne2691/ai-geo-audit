"""Скрипт выката, ядро (Ч1.6а): исполнитель, журнал хода, замок, функция файлов и свои корни,
запрещённые команды, файл сервера, имя сайта."""

from __future__ import annotations

import ast
import contextlib
import fcntl
import hashlib
import io
import os
import pwd
import re
import shutil
import signal
import stat
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import (
    SCRIPT,
    FakeProbe,
    FakeRunner,
    Refused,
    check_like,
    forbidden,
    make_ctx,
    server_values,
    tool,
    write_env,
)


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Корни — во временном каталоге, исполнитель и проба — подставные (L38)."""
    return make_ctx(tmp_path, monkeypatch)


def test_a186_substitution_is_in_place(ctx) -> None:
    """A186 (L38): исполнитель и проба — подставные, настоящий процесс запрещён; команда без
    записи — красное, а не тихий ответ."""
    assert isinstance(ctx.runner, FakeRunner) and isinstance(ctx.probe, FakeProbe)
    with pytest.raises(AssertionError, match="настоящий процесс"):
        tool.Runner().run(["true"])
    with pytest.raises(AssertionError, match="без записи"):
        ctx.runner.run(["docker", "info"])


#: A186: строка на каждую запрещённую команду (L37).
FORBIDDEN = [
    ("docker", "system", "prune", "--all", "--force"),
    ("docker", "volume", "prune", "--force"),
    ("docker", "image", "prune", "--all", "--force"),
    ("docker", "container", "prune", "--force"),
    ("docker", "network", "prune", "--force"),
    ("docker", "stop", rec.cid("nb-alpha-web-1"), rec.cid("ai-geo-audit-api-1")),
    ("docker", "kill", rec.cid("nb-alpha-postgres-1")),
    ("docker", "rm", "--force", rec.cid("nb-beta-migrate-1")),
    ("docker", "restart"),
    ("docker", "container", "stop", rec.cid("nb-beta-web-1")),
    ("docker", "pause", rec.cid("nb-alpha-scaled-1")),
    ("docker", "compose", "up", "--detach"),
    ("docker", "compose", "-p", "nb-alpha", "down"),
    ("docker", "compose", "--project-name", "nb-beta", "ps"),
]

LAWFUL = [tool.PS_ALL, ("docker", "stop", rec.cid("ai-geo-audit-api-1"))]

LAWFUL += [("docker", "compose", "--project-name", "ai-geo-audit", "ps")]


@pytest.mark.parametrize("argv", FORBIDDEN)
def test_a186_forbidden_command_is_red(ctx, argv: tuple[str, ...]) -> None:
    """A186: prune, остановка или удаление не своего, compose не своего стека — красное."""
    with pytest.raises(AssertionError, match="запрещённая команда"):
        ctx.runner.run(argv)


@pytest.mark.parametrize("argv", LAWFUL)
def test_a186_lawful_command_passes_the_table(argv: tuple[str, ...]) -> None:
    """A186: своя команда таблицей запрещённых не судится."""
    assert forbidden(argv, {rec.cid("ai-geo-audit-api-1")}) is None


#: A186: строка на каждый случай пути (L37): операция, путь от временного корня, своё ли.
ROOT_CASES = [
    ("write", "srv/ai-geo-audit/.env", True),
    ("write", "srv/ai-geo-audit/.deploy/x.log", True),
    ("write", "srv/ai-geo-audit-backups/x.dump", True),
    ("write", "etc/ai-geo-audit/master.key", True),
    ("remove", "srv/ai-geo-audit-backups/old.dump", True),
    ("remove", "srv/ai-geo-audit-backups/../x.dump", False),
    ("remove", "srv/ai-geo-audit-backups", False),
    ("write", "srv/nb-alpha/docker-compose.yml", False),
    ("write", "srv/ai-geo-audit-backups-old/x.dump", False),
    ("write", "srv/ai-geo-audit-alias/x.log", False),
    ("write", "etc/nginx/sites-enabled/nb-alpha", False),
    ("write", "srv/ai-geo-audit/link/docker-compose.yml", False),
    ("rename", "srv/x.dump", False),
    ("mkdir", "etc/ai-geo-audit", True),
    ("mkdir", "etc/ai-geo-audit-old", False),
    ("append", "srv/nb-alpha/x.log", False),
    ("mkdir", "srv/ai-geo-audit/link", False),
    ("append", "srv/ai-geo-audit/file-link", False),
]


@pytest.mark.parametrize(("op", "rel", "own"), ROOT_CASES)
def test_a186_files_only_under_own_roots(ctx, tmp_path: Path, op: str, rel: str, own: bool) -> None:
    """A186: запись, переименование, удаление и каталоги — только под своими корнями; путь наружу
    через `..` (ротация копий уровнем выше своего корня) и через ссылку — в середине пути и в
    последнем звене — отказ; путь в соседний каталог с той же приставкой имени — отказ, даже
    если тот ссылкой ведёт внутрь своего корня; чужое цело, права чужого каталога прежние."""
    for name in ("srv/nb-alpha", "etc/nginx/sites-enabled", "srv/ai-geo-audit-backups"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "srv/nb-alpha").chmod(0o755)
    for name in (
        "srv/x.dump",
        "srv/ai-geo-audit-backups/old.dump",
        "srv/nb-alpha/docker-compose.yml",
    ):
        (tmp_path / name).write_text("чужое", encoding="utf-8")
    (ctx.paths.service / ".deploy").mkdir()
    (ctx.paths.service / "link").symlink_to(tmp_path / "srv/nb-alpha")
    (ctx.paths.service / "file-link").symlink_to(tmp_path / "srv/x.dump")
    (tmp_path / "srv/ai-geo-audit-alias").symlink_to(ctx.paths.service / ".deploy")
    path = tmp_path / rel
    if own and op == "write":
        path.parent.mkdir(parents=True, exist_ok=True)
    act = {
        "write": lambda: ctx.files.write(path, b"x"),
        "remove": lambda: ctx.files.remove(path),
        "rename": lambda: ctx.files.rename(path, ctx.paths.backups / "x.dump"),
        "mkdir": lambda: ctx.files.mkdir(path),
        "append": lambda: ctx.files.append(path, "x\n"),
    }[op]
    if own:
        act()
        assert ctx.files.ops[-1][:2] == (op, str(path))
        return
    with pytest.raises(Refused, match=r"вне своих корней|ссылка"):
        act()
    assert ctx.files.ops == []
    others = ("srv/x.dump", "srv/nb-alpha/docker-compose.yml")
    assert [(tmp_path / name).read_text(encoding="utf-8") for name in others] == ["чужое"] * 2
    assert (tmp_path / "srv/nb-alpha").stat().st_mode & 0o777 == 0o755


def test_a186_a183_links_are_not_followed(ctx, tmp_path: Path, capsys) -> None:
    """A186, A183: `.deploy` — ссылка на чужой каталог: `mkdir` и запуск команды — отказ, права
    чужого каталога прежние; `last` — отказ, строки чужого журнала в выводе нет. Свой корень —
    ссылка: запись и `mkdir` — отказ. Цель `mkdir` — не каталог: отказ. Замок — ссылка на чужой
    файл в настоящем `.deploy`: `last` — отказ, чужой метки в выводе нет (порча N6)."""
    foreign = tmp_path / "srv/nb-alpha"
    foreign.mkdir()
    foreign.chmod(0o755)
    (foreign / "neighbor.log").write_text("строка чужого журнала\n", encoding="utf-8")
    ctx.paths.deploy_dir.symlink_to(foreign)
    with pytest.raises(Refused, match=r"\.deploy — ссылка"):
        ctx.files.mkdir(ctx.paths.deploy_dir)
    with pytest.raises(Refused, match="ссылка"), tool.session(ctx, "check"):
        pass
    assert foreign.stat().st_mode & 0o777 == 0o755
    assert tool.main(["last"], ctx) == 1
    shown = ctx.out.getvalue() + "".join(capsys.readouterr())
    assert "чужого журнала" not in shown and "neighbor.log" not in shown and "ссылка" in shown
    ctx.paths.backups.symlink_to(foreign)
    for act in (
        lambda: ctx.files.write(ctx.paths.backups / "x.dump", b"x"),
        lambda: ctx.files.mkdir(ctx.paths.backups),
    ):
        with pytest.raises(Refused, match="ссылка"):
            act()
    assert sorted(p.name for p in foreign.iterdir()) == ["neighbor.log"]
    ctx.paths.etc.parent.mkdir()
    ctx.paths.etc.write_text("не каталог", encoding="utf-8")
    with pytest.raises(Refused, match="не каталог"):
        ctx.files.mkdir(ctx.paths.etc)
    ctx.paths.deploy_dir.unlink()
    ctx.paths.deploy_dir.mkdir()
    (foreign / "lock").write_text("4242 2026-11-20T00:00:00Z\n", encoding="utf-8")
    (ctx.paths.deploy_dir / "lock").symlink_to(foreign / "lock")
    ctx.out = io.StringIO()
    assert tool.main(["last"], ctx) == 1
    assert "4242" not in ctx.out.getvalue() + "".join(capsys.readouterr())


def test_a188_copy_file_functions_stay_in_own_roots(ctx, tmp_path: Path, monkeypatch) -> None:
    """A186, A188: поток копии — новый свой файл сразу 600, второй раз тот же — отказ ОС; начало
    файла — байтами; снятие своего каталога — файлы в нём и он сам, ссылка внутри снимается как
    ссылка; вложенный каталог — отказ; чужой путь — отказ, чужое цело."""
    where = ctx.paths.backups / "predeploy" / "c1"
    where.mkdir(parents=True)
    synced: list[int] = []
    real_fsync = os.fsync
    with monkeypatch.context() as patch:
        patch.setattr(tool.os, "fsync", lambda fd: synced.append(fd) or real_fsync(fd))
        with ctx.files.stream(where / ".db.dump.tmp") as fd:
            assert stat.S_IMODE(os.fstat(fd).st_mode) == 0o600
            os.write(fd, b"PGDMP\x00\xff")
    assert synced == [fd]  # поток на диске до закрытия
    assert ctx.files.head(where / ".db.dump.tmp", 5) == b"PGDMP"
    with pytest.raises(FileExistsError), ctx.files.stream(where / ".db.dump.tmp"):
        pass
    foreign = tmp_path / "srv/nb-alpha"
    foreign.mkdir()
    (foreign / "x").write_text("чужое", encoding="utf-8")
    for act in (
        lambda: ctx.files.stream(foreign / "y").__enter__(),
        lambda: ctx.files.remove_dir(foreign),
        lambda: ctx.files.head(foreign / "x", 5),
    ):
        with pytest.raises(Refused, match="вне своих корней"):
            act()
    (where / "inner").mkdir()
    with pytest.raises(Refused, match="c1: внутри каталог inner — разобрать руками"):
        ctx.files.remove_dir(where)
    assert sorted(p.name for p in where.iterdir()) == [".db.dump.tmp", "inner"]  # ничего не снято
    (where / "inner").rmdir()
    (where / "link").symlink_to(foreign / "x")
    ctx.files.remove_dir(where)
    assert not where.exists()
    assert (foreign / "x").read_text(encoding="utf-8") == "чужое"
    assert [op[0] for op in ctx.files.ops] == ["stream", "remove_dir"]


def test_a186_temp_file_is_600_from_creation_and_crash_keeps_old_file(ctx, monkeypatch) -> None:
    """A186: временный файл создаётся сразу с правами 600 и только новым, права итога — заданные;
    обрыв до переименования прежний файл не портит и временного не оставляет."""
    target, opened, real_open = ctx.paths.env_file, [], os.open
    target.write_text("прежнее\n", encoding="utf-8")

    def spy(path, flags, mode=0o777, **kwargs):
        opened.append((Path(path), flags, mode))
        return real_open(path, flags, mode, **kwargs)

    monkeypatch.setattr(tool.os, "open", spy)
    ctx.files.write(target, b"new\n", mode=0o400)
    created = [(path, flags, mode) for path, flags, mode in opened if flags & os.O_CREAT]
    assert len(created) == 1 and created[0][2] == 0o600 and created[0][1] & os.O_EXCL
    assert created[0][0].parent == target.parent and created[0][0].name.startswith(".")
    assert target.stat().st_mode & 0o777 == 0o400
    target.chmod(0o600)
    target.write_text("прежнее\n", encoding="utf-8")

    def crash(*_args: object) -> None:
        raise OSError("обрыв")

    monkeypatch.setattr(tool.os, "replace", crash)
    with pytest.raises(OSError, match="обрыв"):
        ctx.files.write(target, b"new\n")
    assert target.read_text(encoding="utf-8") == "прежнее\n"
    assert sorted(p.name for p in target.parent.iterdir()) == [".env"]


#: A186: вызовы, что пишут, читают или обходят файлы, — только в классе `Files`; элемент на
#: каждый (L37).
DISK_CALLS = [
    "os.replace(a, b)",
    "os.rename(a, b)",
    "os.unlink(a)",
    "os.remove(a)",
    "os.rmdir(a)",
    "os.mkdir(a)",
    "os.makedirs(a)",
    "os.chmod(a, 0)",
    "os.chown(a, 0, 0)",
    "os.ftruncate(a, 0)",
    "os.pwrite(a, b, 0)",
    "os.write(a, b)",
    "os.symlink(a, b)",
    "os.fdopen(a, 'w')",
    "os.open(a, os.O_WRONLY)",
    "os.open(a, os.O_RDWR | os.O_CREAT)",
    "shutil.rmtree(a)",
    "shutil.move(a, b)",
    "shutil.copyfile(a, b)",
    "open(a, 'w')",
    "open(a, mode='a')",
    "a.write_text('x')",
    "a.write_bytes(b'x')",
    "a.unlink()",
    "a.rename(b)",
    "a.touch()",
    "a.mkdir()",
    "a.rmdir()",
    "a.symlink_to(b)",
    "a.chmod(0)",
    "os.fchmod(a, 0)",
    "os.open(a, os.O_RDONLY)",
    "os.listdir(a)",
    "os.scandir(a)",
    "open(a)",
    "a.read_text()",
    "a.read_bytes()",
    "a.glob('*.log')",
    "a.iterdir()",
]

MODULE_CALLS = {call.split("(")[0] for call in DISK_CALLS if call.startswith(("os.", "shutil."))}

PATH_CALLS = {call.split("(")[0][2:] for call in DISK_CALLS if call.startswith("a.")}


def touches_disk(call: ast.Call) -> bool:
    """A186: функция `os`/`shutil` из списка, `open`, метод пути из списка — не через функцию
    файлов `….files.`."""
    name = ast.unparse(call.func)
    if name in MODULE_CALLS or name == "open":
        return True
    method = call.func.attr if isinstance(call.func, ast.Attribute) else ""
    return method in PATH_CALLS and not name.endswith(f"files.{method}")


def disk_calls_outside_files(source: str) -> list[str]:
    """A186: вызовы, что пишут, читают или обходят файлы, вне класса `Files`."""
    found: list[str] = []

    def visit(node: ast.AST, inside: bool) -> None:
        inside = node.name == "Files" if isinstance(node, ast.ClassDef) else inside
        if isinstance(node, ast.Call) and not inside and touches_disk(node):
            found.append(ast.unparse(node))
        for child in ast.iter_child_nodes(node):
            visit(child, inside)

    visit(ast.parse(source), False)
    return found


@pytest.mark.parametrize("call", DISK_CALLS)
def test_a186_disk_call_outside_the_file_function_is_found(call: str) -> None:
    """A186: проба детектора — вызов, что пишет, читает или обходит файлы, вне `Files` найден,
    внутри — нет."""
    assert disk_calls_outside_files(f"def f(a, b):\n    {call}\n") == [call]
    assert disk_calls_outside_files(f"class Files:\n    def f(a, b):\n        {call}\n") == []


def test_a186_script_touches_files_only_through_the_file_function() -> None:
    """A186: в скрипте нет вызова, что пишет, читает или обходит файлы, вне функции файлов;
    вызовы через `ctx.files` и проверки вида `is_dir` — не находки."""
    assert disk_calls_outside_files(SCRIPT.read_text(encoding="utf-8")) == []
    lawful = "def f(a, ctx):\n    ctx.files.read(a)\n    ctx.files.mkdir(a)\n    a.is_dir()\n"
    assert disk_calls_outside_files(lawful) == []


#: A184: три метки по 63 знака и точки — 192 знака; с `ai-geo-audit.` и меткой в 48 — ровно 253.
LONG = "a" * 63 + "." + "b" * 63 + "." + "c" * 63 + "."


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        ("example.test", "ai-geo-audit.example.test"),
        ("", "пусто"),
        ("*.example.test", "звёздочка"),
        ("example.test.", "точка в конце"),
        ("example.test/site", "«/» и пробелы"),
        ("example test", "«/» и пробелы"),
        (".".join(["c" * 60] * 4), "длиннее 253"),
        ("b" * 64 + ".example.test", "длиннее 63"),
        ("Example.Test", "ai-geo-audit.example.test"),
        (LONG + "d" * 48, "ai-geo-audit." + LONG + "d" * 48),
        (LONG + "d" * 49, "длиннее 253"),
        ("exa_mple.test", "латинские буквы, цифры и дефис"),
    ],
)
def test_a184_site_name_from_server_file_only(domain: str, expected: str) -> None:
    """A184: имя сайта — `ai-geo-audit.<SITE_DOMAIN>` строчными; 253 знака — проходит, 254 —
    отказ; негодный домен — отказ без значения."""
    if expected.startswith("ai-geo-audit."):
        assert tool.site_name(domain) == expected
        return
    with pytest.raises(Refused, match=expected) as refused:
        tool.site_name(domain)
    assert not domain or domain not in str(refused.value)


def test_a184_bad_domain_refused_before_any_command(ctx) -> None:
    """A184: негодный `SITE_DOMAIN` — отказ до любой внешней команды и проб соседа; домена в
    скрипте нет — только в файле сервера."""
    write_env(ctx, server_values(SITE_DOMAIN="*.example.test"))
    with pytest.raises(Refused, match="звёздочка"):
        check_like(ctx)
    assert (ctx.runner.calls, ctx.probe.urls) == ([], [])
    assert "example.test" not in SCRIPT.read_text(encoding="utf-8")


def test_a185_server_file_rights_owner_placeholders_and_empties(ctx) -> None:
    """A185 (ядро): права шире 600, владелец не root, заглушка и пустое — каждое названо именем
    и причиной, без значения; «пишет выкат» до первого выката — не отказ."""
    write_env(ctx, server_values(JWT_SECRET=tool.PLACEHOLDER, redis=""), mode=0o644)
    env = tool.read_env(ctx.files, ctx.paths.env_file)
    problems = tool.env_problems(env, owner=os.getuid() + 1, may_be_empty=frozenset({"WEB_IMAGE"}))
    assert problems == [
        "права файла окружения шире 600 — chmod 600",
        "владелец файла окружения не root — chown root",
        "REDIS_PASSWORD: пусто",
        "JWT_SECRET: заглушка CHANGE_ME",
        "BACKEND_IMAGE: пусто",
    ]
    assert not any("a1a1" in problem or "b2b2" in problem for problem in problems)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("SITE_DOMAIN=example.test\nsecret-without-name\n", "строка 2: не «ИМЯ=значение»"),
        ("=secret-without-name\n", "строка 1: не «ИМЯ=значение»"),
        ("WEB_PORT=1\nWEB_PORT=2\n", "имя WEB_PORT дважды"),
        ("lower=1\n", "строка 1: не «ИМЯ=значение»"),
    ],
)
def test_a185_server_file_read_without_execution(ctx, text: str, expected: str) -> None:
    """A185 (ядро): файл сервера — строки «ИМЯ=значение», без исполнения; негодная строка —
    номером, без текста; нет файла, ссылка вместо файла и не обычный файл — отказ словами."""
    ctx.paths.env_file.write_text(text, encoding="utf-8")
    with pytest.raises(Refused, match=expected) as refused:
        tool.read_env(ctx.files, ctx.paths.env_file)
    assert "secret-without-name" not in str(refused.value)
    ctx.paths.env_file.unlink()
    with pytest.raises(Refused, match="файла окружения нет — сначала env-init"):
        tool.read_env(ctx.files, ctx.paths.env_file)
    ctx.paths.env_file.symlink_to(ctx.paths.service / "other")
    with pytest.raises(Refused, match="ссылка"):
        tool.read_env(ctx.files, ctx.paths.env_file)
    ctx.paths.env_file.unlink()
    ctx.paths.env_file.mkdir()
    with pytest.raises(Refused, match="не обычный файл"):
        tool.read_env(ctx.files, ctx.paths.env_file)


def test_a185_server_file_comments_and_blank_lines_skipped(ctx) -> None:
    """A185 (ядро): строки-комментарии и пустые строки файла сервера пропускаются, и с отступом."""
    ctx.paths.env_file.write_text("# комментарий\n\n   # с отступом\nWEB_PORT=18100\n", "utf-8")
    assert tool.read_env(ctx.files, ctx.paths.env_file).values == {"WEB_PORT": "18100"}


def test_lock_second_run_refused_at_once_stale_mark_named(ctx) -> None:
    """Прогоны, вопросы 5 и 6: второй запуск разом — отказ сразу, с номером процесса и временем;
    метка мёртвого процесса — устаревшая, названа и снята; `last` говорит, идёт ли выкат, и
    показывает последний журнал, а не первый."""
    lock, pid = ctx.paths.deploy_dir / "lock", os.getpid()
    assert tool.main(["last"], ctx) == 0
    assert ctx.out.getvalue() == "журналов хода нет\nвыката нет\n"
    ctx.paths.deploy_dir.mkdir()
    fd, _ = ctx.files.lock(lock)
    try:
        with (
            pytest.raises(Refused, match=rf"идёт выкат: процесс {pid} с 20\d\d-"),
            tool.session(ctx, "check"),
        ):
            pass
        assert ctx.files.lock_state(lock).startswith(f"идёт выкат: процесс {pid} с ")
    finally:
        ctx.files.unlock(fd)
    assert ctx.files.lock_state(lock) == "выката нет"
    lock.write_text("99999999 2026-11-20T00:00:00Z\n", encoding="utf-8")
    assert ctx.files.lock_state(lock).startswith("устаревшая метка: процесс 99999999")
    with tool.session(ctx, "check"):
        pass
    ctx.out = io.StringIO()
    assert tool.main(["last"], ctx) == 0
    shown = ctx.out.getvalue()
    assert "устаревшая метка: процесс 99999999 с 2026-11-20T00:00:00Z — процесс не живёт" in shown
    assert shown.endswith("итог: ок\nвыката нет\n") and "-check.log: строк " in shown
    for stamp, text in (("29991231T235958Z", "старого"), ("29991231T235959Z", "нового")):
        (ctx.paths.deploy_dir / f"{stamp}-check.log").write_text(f"строка {text}\n", "utf-8")
    ctx.out = io.StringIO()
    assert tool.main(["last"], ctx) == 0
    assert "строка нового" in ctx.out.getvalue() and "строка старого" not in ctx.out.getvalue()


def test_runs_in_one_second_each_own_journal_and_last_shows_the_latest(ctx, monkeypatch) -> None:
    """Находка T5 6а-2 (проба 2026-11-26T12:52:25Z): запуски в одну секунду — каждый в своём
    журнале; имя — время до микросекунд постоянной ширины, порядок имён — порядок запусков, `last`
    — поздний. С именем до секунды второй `env-init` дописан в журнал первого, а `last` показывал
    `put-secret`: «итог: ок» вместо отказа."""
    runs = [("env-init", 9), ("put-secret", 10), ("env-init", 100000)]

    class Clock:
        at = datetime(2026, 11, 26, 12, 0, 0, tzinfo=UTC)

        @classmethod
        def now(cls, _tz: object = None) -> datetime:
            return cls.at

    monkeypatch.setattr(tool, "datetime", Clock)
    for number, (command, micro) in enumerate(runs, 1):
        Clock.at = Clock.at.replace(microsecond=micro)
        with tool.session(ctx, command) as rep:
            rep.line(f"запуск {number}")
    names = sorted(path.name for path in ctx.paths.deploy_dir.glob("*.log"))
    assert names == [
        "20261126T120000000009Z-env-init.log",
        "20261126T120000000010Z-put-secret.log",
        "20261126T120000100000Z-env-init.log",
    ]
    ctx.out = io.StringIO()
    assert tool.main(["last"], ctx) == 0
    assert ctx.out.getvalue().splitlines() == [
        f"журнал {names[-1]}: строк 3, показано 3",
        "2026-11-26T12:00:00Z env-init: начало",
        "2026-11-26T12:00:00Z запуск 3",
        "2026-11-26T12:00:00Z итог: ок",
        "выката нет",
    ]


def test_journal_written_first_and_lost_terminal_does_not_stop_the_step(ctx) -> None:
    """Прогоны, вопрос 4: строка хода — сначала в журнал `.deploy/` с правами 600, потом в
    терминал; время — UTC с Z; свой каталог хода — 700, даже если был шире; терминал оборвался —
    шаг идёт дальше, журнал полный."""
    ctx.paths.deploy_dir.mkdir()
    ctx.paths.deploy_dir.chmod(0o755)
    journaled: list[bool] = []

    class Watch(io.StringIO):
        def write(self, text: str) -> int:
            logs = list(ctx.paths.deploy_dir.glob("*-watch.log"))
            journaled.append(bool(logs) and text in logs[0].read_text("utf-8"))
            return super().write(text)

    ctx.out = Watch()
    with tool.session(ctx, "watch") as rep:
        rep.line("шаг при терминале")
    assert journaled == [True, True, True]
    assert ctx.paths.deploy_dir.stat().st_mode & 0o777 == 0o700

    class Gone(io.StringIO):
        def write(self, _text: str) -> int:
            raise BrokenPipeError(32, "Broken pipe")

    ctx.out = Gone()
    with tool.session(ctx, "check") as rep:
        rep.line("шаг после обрыва")
    (log,) = ctx.paths.deploy_dir.glob("*-check.log")
    rows = [line.split(" ", 1) for line in log.read_text("utf-8").splitlines()]
    stamps, texts = zip(*rows, strict=True)
    assert texts == ("check: начало", "шаг после обрыва", "итог: ок")
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp) for stamp in stamps)
    assert log.stat().st_mode & 0o777 == 0o600


def test_refusal_journaled_and_shown_once_no_service_dir_named(ctx, monkeypatch, capsys) -> None:
    """Прогоны, вопрос 7: отказ внутри команды — строкой «итог: отказ — …» в журнале хода и на
    экране, один раз: `main` его не повторяет. Нет каталога сервиса — отказ словами."""

    def refuse(c: object, _args: object) -> int:
        with tool.session(c, "probe"):
            raise Refused("проба отказа")

    monkeypatch.setitem(tool.COMMANDS, "probe", (refuse, "проба отказа"))
    assert tool.main(["probe"], ctx) == 1
    shown = ctx.out.getvalue() + "".join(capsys.readouterr())
    assert shown.count("проба отказа") == 1 and "итог: отказ — проба отказа" in shown
    (log,) = ctx.paths.deploy_dir.glob("*-probe.log")
    assert log.read_text("utf-8").rstrip().endswith("итог: отказ — проба отказа")
    shutil.rmtree(ctx.paths.service)
    assert tool.main(["probe"], ctx) == 1
    assert "— сначала git clone по памятке" in capsys.readouterr().err


@pytest.mark.parametrize("case", ["read", "append", "lock", "lock_state", "last", "names"])
def test_a186_not_a_regular_file_refused_without_waiting(ctx, capsys, case: str) -> None:
    """A186: на месте своего файла — именованный канал: чтение, дозапись журнала, замок,
    состояние замка и `last` отказывают словами сразу, не ожидая второго конца канала (находка
    проверяющего: `last` висел); канал на месте своего каталога хода — отказ «не каталог»."""
    if case == "names":
        fifo = ctx.paths.deploy_dir
    else:
        ctx.paths.deploy_dir.mkdir()
        name = "lock" if case.startswith("lock") else "20261120T000000Z-a.log"
        fifo = ctx.paths.deploy_dir / name
    os.mkfifo(fifo)
    act = {
        "read": lambda: ctx.files.read(fifo),
        "append": lambda: ctx.files.append(fifo, "x\n"),
        "lock": lambda: ctx.files.lock(fifo),
        "lock_state": lambda: ctx.files.lock_state(fifo),
        "last": lambda: tool.main(["last"], ctx),
        "names": lambda: ctx.files.names(fifo),
    }[case]
    box: dict[str, object] = {}

    def run() -> None:
        try:
            box["value"] = act()
        except (Refused, OSError) as error:
            box["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(5)
    hung = thread.is_alive()
    for flags in (os.O_WRONLY | os.O_NONBLOCK, os.O_RDONLY | os.O_NONBLOCK):  # отпустить висящий
        with contextlib.suppress(OSError):
            os.close(os.open(fifo, flags))
    thread.join(5)
    assert not hung, "открытие канала ждёт второй конец"
    if case == "last":
        assert box.get("value") == 1 and "не обычный файл" in capsys.readouterr().err
    else:
        expected = "не каталог" if case == "names" else "не обычный файл"
        assert isinstance(box.get("error"), Refused) and expected in str(box["error"])


def test_hangup_is_ignored_from_the_terminal_entry(ctx, monkeypatch) -> None:
    """Прогоны, вопрос 4: вход с терминала глушит SIGHUP — обрыв ssh шаг не роняет."""
    seen: list[tuple[int, object]] = []
    monkeypatch.setattr(tool.signal, "signal", lambda sig, handler: seen.append((sig, handler)))
    assert tool.entry(["last"], ctx) == 0
    assert seen == [(signal.SIGHUP, signal.SIG_IGN)]


def test_a183_runner_values_only_through_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A183 (исполнитель): значение уходит команде окружением процесса, не аргументом; stdin
    пустой, и когда у оператора он есть; окружение оператора не передаётся — HOME из учётной
    записи пользователя процесса, а не оператора (находка проверяющего: docker читает настройки и
    плагины из $HOME/.docker); дочерний процесс — в своей сессии."""
    monkeypatch.setenv("OPERATOR_MARK", "mkq17")
    monkeypatch.setenv("HOME", "/nonexistent/mkq19-home")
    code = (
        "import os, sys; print(sys.stdin.read() == '', os.environ.get('MARK'), "
        "'OPERATOR_MARK' in os.environ, os.getsid(0) != int(sys.argv[1]), os.environ['HOME'])"
    )
    argv = [sys.executable, "-I", "-c", code, str(os.getsid(0))]
    reader, writer = os.pipe()
    os.write(writer, b"mkq20 operator stdin\n")
    os.close(writer)
    saved = os.dup(0)
    os.dup2(reader, 0)
    try:
        result = tool.Runner().run(argv, env={"MARK": "mkq16"})
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        os.close(reader)
    home = pwd.getpwuid(os.geteuid()).pw_dir
    assert (result.code, result.out.split()) == (0, ["True", "mkq16", "False", "True", home])
    assert not any("mkq16" in arg for arg in argv)


@pytest.mark.parametrize("times", [1, 1 << 17], ids=["line", "megabyte"])
def test_runner_feeds_step_data_on_stdin_not_the_operator_stdin(times: int) -> None:
    """6в-1, срез 2: данные шага — на stdin команды (правила `--prod` читают конфиг с stdin внутри
    образа без сети; канарейка 6в-4); мегабайт не вешает обмен. stdin оператора команда не
    получает и тогда, когда скрипту даны данные."""
    data = b"mkq22 conf\n" * times
    code = (
        "import sys, hashlib; b = sys.stdin.buffer.read(); "
        "print(len(b), hashlib.sha256(b).hexdigest())"
    )
    reader, writer = os.pipe()
    os.write(writer, b"mkq23 operator stdin\n")
    os.close(writer)
    saved = os.dup(0)
    os.dup2(reader, 0)
    try:
        result = tool.Runner().run([sys.executable, "-I", "-c", code], stdin=data)
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        os.close(reader)
    assert (result.code, result.out.split()) == (
        0,
        [str(len(data)), hashlib.sha256(data).hexdigest()],
    )


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_runner_time_limit_kills_the_whole_group(tmp_path: Path) -> None:
    """Прогоны, вопрос 3: у внешней команды предел времени; по пределу гаснет вся группа — и
    процесс, порождённый командой; отказ называет команду, без её аргументов."""
    pidfile = tmp_path / "child.pid"
    code = (
        "import subprocess, sys, time; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"f = open({str(pidfile)!r}, 'w'); f.write(str(p.pid)); f.close(); time.sleep(60)"
    )
    started = time.monotonic()
    with pytest.raises(Refused, match=r"-I: не уложилась в 2 с") as refused:
        tool.Runner().run([sys.executable, "-I", "-c", code], timeout=2)
    assert time.monotonic() - started < 10 and "sleep" not in str(refused.value)
    assert isinstance(refused.value, tool.TimedOutError)  # предел — свой вид отказа: скачивание
    deadline, child = time.monotonic() + 5, int(pidfile.read_text())
    while time.monotonic() < deadline and alive(child):
        time.sleep(0.05)
    assert not alive(child)


def test_runner_streams_binary_output_into_the_descriptor(tmp_path: Path) -> None:
    """6в-2а, срез 1: двоичный вывод (копия базы) — потоком в дескриптор файла, байт в байт:
    строкой с `errors="replace"` он портится (проба П4 2026-11-30: 101 знак U+FFFD); вывода
    строкой нет."""
    data = bytes(range(256)) * 4096
    code = "import sys; sys.stdout.buffer.write(bytes(range(256)) * 4096)"
    target = tmp_path / "copy.bin"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        result = tool.Runner().run([sys.executable, "-I", "-c", code], stdout=fd)
    finally:
        os.close(fd)
    assert result == (0, "", "")
    assert target.read_bytes() == data


def test_runner_feeds_a_file_descriptor_as_the_command_input(tmp_path: Path) -> None:
    """6в-2а, сверх плана (по разведке 01.12): вход команды — и дескриптор своего файла (копия
    читается целиком): команда получает все байты файла."""
    data = bytes(range(256)) * 4096
    source = tmp_path / "copy.bin"
    source.write_bytes(data)
    code = "import sys, hashlib; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())"
    fd = os.open(source, os.O_RDONLY)
    try:
        result = tool.Runner().run([sys.executable, "-I", "-c", code], stdin=fd)
    finally:
        os.close(fd)
    assert (result.code, result.out.strip()) == (0, hashlib.sha256(data).hexdigest())


def test_reader_gives_only_own_regular_files(ctx, tmp_path: Path) -> None:
    """6в-2а, сверх плана: файл на вход команды — только свой обычный и не по ссылке, как у
    `head`; после — дескриптор закрыт."""
    own = ctx.paths.backups / "x.dump"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"PGDMP")
    with ctx.files.reader(own) as fd:
        assert os.read(fd, 5) == b"PGDMP"
    with pytest.raises(OSError):
        os.fstat(fd)
    foreign = tmp_path / "srv" / "nb.dump"
    foreign.write_bytes(b"x")
    (ctx.paths.backups / "link.dump").symlink_to(foreign)
    for path, why in ((foreign, "вне своих корней"), (ctx.paths.backups / "link.dump", "ссылка")):
        with pytest.raises(Refused, match=why), ctx.files.reader(path):
            pass


def test_reader_opens_through_own_checks_read_only_and_always_closes(ctx) -> None:
    """Мелочь 3 приёмки третьей к `4a85560`: `Files.reader` открывает своей проверкой обычного
    файла — каталог отказом, а не дескриптором; только на чтение; дескриптор закрыт и тогда, когда
    внутри — исключение."""
    root = ctx.paths.backups
    root.mkdir(parents=True)
    (root / "dir.dump").mkdir()
    with (
        pytest.raises(Refused, match=r"dir\.dump — не обычный файл"),
        ctx.files.reader(root / "dir.dump"),
    ):
        pass
    own = root / "x.dump"
    own.write_bytes(b"PGDMP")
    with pytest.raises(RuntimeError, match="обрыв"), ctx.files.reader(own) as fd:
        assert fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
        raise RuntimeError("обрыв")
    with pytest.raises(OSError):
        os.fstat(fd)
