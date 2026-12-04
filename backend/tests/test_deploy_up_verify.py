"""Выкат `deploy.py up` со сверкой в конце (Ч1.6в-3, срез 2): A540 — красная сверка — отказ после
изменений, стек не снимается, снимок выката новый; A541 — в строке «выкат» ревизия, что прочла
сверка; A543 (а) — строка `check` «журнал», её чтец сокета и отказ `up` тем же до изменений; замок
`up` со сверкой берётся один раз; `up --rehearsal` передаёт флаг своей сверке; A194, вторая строка
— порядок смены пароля роли сервиса. Машина — подставной исполнитель (`deploy_fakes`); без Docker
и без сети, сокет чтеца — свой, `AF_UNIX`."""

from __future__ import annotations

import dataclasses
import io
import socket
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import IN_DB, ROLES_SH, RUN_MIGRATE, UP_BASE, UP_STACK, ours_line, stack_up, tool
from test_deploy_history import PREVIOUS, deployed, history, lines, seed
from test_deploy_raise import DUMP, head, stack_ctx
from test_deploy_rehearsal import REHEARSAL
from test_deploy_stack import verbs
from test_deploy_up import END, GOOD, TAGGED, refusal, rows, up
from test_deploy_verify import neighbor, neighbor_text
from test_deploy_verify import seed as put_snapshot

RED = "стек поднят, сверка красная: образы"
IMAGE_RED = "образы: отказ — у api Id образа — не образ по ссылке конфига"
JOURNAL_RED = "журнал: отказ — journald не принимает записи: сокета нет"
JOURNAL_REFUSED = "отказ в строках: журнал — поправить и снова deploy.py check"
#: Пароль роли сервиса в файле сервера (`server_values`) и новый — выдуманы.
APP, NEW_APP = "b2" * 24, "f6" * 24
NAMES = tuple(f"ai-geo-audit-{service}-1" for service in ("api", "web", "db", "redis", "migrate"))
STOPS = {"down", "rm", "kill", "stop", "restart", "pause"}


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return stack_ctx(tmp_path, monkeypatch)


@pytest.fixture
def ci(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Машина джобы CI с нашим стеком: образы прогона — под метками SHA, `RepoDigests` пуст."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    made = stack_ctx(tmp_path, monkeypatch)
    for label in TAGGED.values():
        made.runner.images[label] = (0, rec.repo_digests())
    return made


def at_revision(ctx: Any, revision: str) -> None:
    """Подъём удался, база и голова образа — на ревизии `revision`."""
    stack_up(ctx)
    ctx.runner.answers |= {"heads": (0, f"{revision} (head)\n"), "revision": (0, f"{revision}\n")}


def other_api_image(ctx: Any) -> None:
    """Подъём удался, но у api Id образа — не образ по дайджесту файла сервера (A540)."""
    stack_up(ctx)
    name, values = NAMES[0], tool.read_env(ctx.files, ctx.paths.env_file).values
    ctx.runner.envs[rec.cid(name)] = ours_line(name, values | {"BACKEND_IMAGE": rec.PRIOR_API})


def test_a540_red_verify_at_the_end_of_up_refuses_after_changes(ctx: Any) -> None:
    """A540: `up` дошёл до конца, сверка красная — у api Id образа не образ по дайджесту файла
    сервера: строки сверки, затем «стек поднят, сверка красная: образы», код 1; строка истории
    «отказ» — в «сделано» подъём стека, причина — строка сверки; в выводе — прежний выкат; стек не
    снимается; снимок выката — новый: записан до сверки (A545). Порча — «красная сверка `up`
    возвращает прежний снимок»."""
    seed(ctx, deployed())
    old = put_snapshot(ctx, neighbor_text(rec.server_machine(), (500, 500)).encode())
    ctx.runner.on_up = lambda: other_api_image(ctx)
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert IMAGE_RED in found and END not in found
    assert found[-1] == f"итог: отказ — {RED}"
    assert found[-3] == PREVIOUS and found[-2].endswith("; подъём стека")
    row = lines(ctx)[-1]
    assert (row["outcome"], row["done"][-1], row["why"]) == ("отказ", "подъём стека", RED)
    calls, width = verbs(ctx), len(head(ctx))
    after = calls[calls.index((*head(ctx), *UP_STACK)) + 1 :]
    assert [a for a in after if a[:width] == head(ctx) and STOPS & set(a[width : width + 1])] == []
    assert [
        a for a in after if a[0] == "docker" and STOPS & set(a[1:2]) and set(NAMES) & set(a)
    ] == []
    assert neighbor(ctx).read_bytes() == neighbor_text(rec.server_machine()).encode() != old


def test_a541_deploy_line_carries_the_revision_verify_read(ctx: Any) -> None:
    """A541: удачный `up` — сверка «ок»; в строке истории «выкат» поле `revision` — ревизия базы,
    что прочла сверка 4 (здесь 0005, а не 0003 подставной машины по умолчанию)."""
    ctx.runner.on_up = lambda: at_revision(ctx, "0005")
    code, log = up(ctx, *GOOD)
    assert (code, "ревизия: ок — 0005" in rows(log)) == (0, True)
    assert lines(ctx)[-1]["revision"] == "0005"


@pytest.mark.parametrize("revision", ["ffffffffffff", "00a3"], ids=["length", "hex"])
def test_a541_revision_not_of_the_form_is_not_written(ctx: Any, revision: str) -> None:
    """A541, A420: ревизия базы не вида `NNNN` — строку «выкат», что сам не прочтёт, `up` не пишет:
    «история не записана — поля не того вида», без строки для ручной дописи, код 1. Случаи — длина
    и знаки: «00a3» — четыре знака, но не цифры (находка третьей 2026-12-04)."""
    ctx.runner.on_up = lambda: at_revision(ctx, revision)
    code, log = up(ctx, *GOOD)
    found = rows(log)
    assert (code, found[-1]) == (1, "итог: отказ — история не записана — поля не того вида")
    assert END in found and "дописать руками" not in log
    assert not history(ctx).exists()


def test_a543_check_without_the_journald_socket_is_refused(ctx: Any) -> None:
    """A543, вариант (а): на машине без сокета `/run/systemd/journal/socket` — строка «журнал:
    отказ — journald не принимает записи: сокета нет», отказ `check`."""
    ctx.journal = lambda: False
    ctx.out = io.StringIO()
    code = tool.main(["check"], ctx)
    found = rows(ctx.out.getvalue())
    assert (code, JOURNAL_RED in found) == (1, True)
    assert found[-1] == f"итог: отказ — {JOURNAL_REFUSED}"


def test_a543_up_without_the_journald_socket_refuses_before_changes(ctx: Any) -> None:
    """A543 (а): `up` на машине без сокета journald отказывает той же строкой `check` до изменений:
    машину только читал, файл сервера как до."""
    ctx.journal = lambda: False
    assert refusal(ctx, *GOOD, machine=True) == JOURNAL_REFUSED


def test_a543_journal_socket_sees_only_a_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A543 (а): чтец по умолчанию — только вид пути: сокет — есть; обычный файл, каталог и нет
    пути — нет; путь — `/run/systemd/journal/socket`, умолчание поля `Context` — он. Подставная
    машина его подменяет (`make_ctx`), здесь — он сам (L278). Путь сокета — относительный и
    короткий: строка пути `AF_UNIX` у macOS — до 104 байт."""
    monkeypatch.chdir(tmp_path)
    Path("file").write_bytes(b"")
    Path("dir").mkdir()
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as journal:
        journal.bind("journal")
        seen = [tool.journal_socket(Path(name)) for name in ("journal", "file", "dir", "none")]
    assert seen == [True, False, False, False]
    assert tool.journal_socket.__defaults__ == (Path("/run/systemd/journal/socket"),)
    fields = {field.name: field.default for field in dataclasses.fields(tool.Context)}
    assert fields["journal"] is tool.journal_socket


def test_up_with_its_verify_takes_the_lock_once(ctx: Any) -> None:
    """Замок (спека, вопрос 5): `up` со сверкой на настоящем файле замка в свой не упирается —
    замок взят один раз, сверка прошла, строка «выкат» записана. `verify` во время чужого `up` —
    `test_verify_during_a_foreign_up_is_refused_at_once`."""
    code, log = up(ctx, *GOOD)
    assert (code, rows(log)[-2:]) == (0, [END, "итог: ок"])
    locks = [op for op in ctx.files.ops if op[0] == "lock"]
    assert locks == [("lock", str(ctx.paths.deploy_dir / "lock"))]
    assert [row["outcome"] for row in lines(ctx)] == ["выкат"]


def test_up_rehearsal_passes_the_flag_to_its_verify(ci: Any) -> None:
    """`up --rehearsal` передаёт флаг своей сверке (спека, «`up` зовёт `verify`»): строки образов
    файла сервера — метки прогона, сверка образов «ок»; без флага метка — красная (A544)."""
    code, log = up(ci, *REHEARSAL)
    found = rows(log)
    at = next(i for i, row in enumerate(found) if row.startswith("снимок соседа за up: "))
    assert (code, "образы: ок" in found[at:], found[-2:]) == (0, True, [END, "итог: ок"])


def test_a194_service_role_password_change_runs_in_order(ctx: Any) -> None:
    """A194, вторая строка (правка на слово владельца): в файле сервера правлены обе строки пары
    роли сервиса; `check` — пары сходятся; `up` того же SHA: копия → db и redis, файл сервера уже
    с новым паролем → скрипт ролей → разовый migrate → `up -d --wait`, сверка «ок». Кто
    пересоздан, а прежний адрес не входит — живьём (6в-3б). Порча — переставленный шаг."""
    assert up(ctx, *GOOD)[0] == 0
    path = ctx.paths.env_file
    text = path.read_text(encoding="utf-8")
    assert text.count(APP) == 2  # POSTGRES_APP_PASSWORD и API_DATABASE_URL
    path.write_text(text.replace(APP, NEW_APP), encoding="utf-8")
    ctx.out = io.StringIO()
    assert tool.main(["check"], ctx) == 0
    assert "пары «пароль — адрес»: ок" in rows(ctx.out.getvalue())
    done, ctx.runner.watch = len(ctx.runner.calls), path
    code, log = up(ctx, *GOOD)
    assert (code, rows(log)[-2:]) == (0, [END, "итог: ок"])
    calls = verbs(ctx)[done:]
    steps = (DUMP, UP_BASE, (*IN_DB, ROLES_SH), RUN_MIGRATE, UP_STACK)
    at = [calls.index((*head(ctx), *step)) for step in steps]
    assert at == sorted(at)
    assert ctx.runner.seen[at[1]].count(NEW_APP.encode()) == 2
