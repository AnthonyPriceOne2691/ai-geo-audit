"""Скрипт выката, байты файлов `deploy.py up` (Ч1.6в-2а, приёмка третьей к `4a85560`): файл
сервера читается строго в UTF-8 и без перевода строк — прочие строки побайтно, и `\r\n` тоже; не
UTF-8 — отказ до изменений или до записи. Машина — подставной исполнитель с записями пробы
(`deploy_records`); без Docker и без сети."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from deploy_fakes import IN_DB, ROLES_SH, ROLES_SQL, ROOT, tool
from test_deploy_raise import IMAGES, head, stack_ctx
from test_deploy_up import GOOD, STARTS, refusal, rows, up

#: Файл сервера не в UTF-8 — ручная правка другой кодировкой (проба третьей: `\xff\xfe`).
NOT_UTF8 = b"# \xff\xfe manual edit\n"


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    return stack_ctx(tmp_path, monkeypatch)


def test_image_lines_keep_crlf_and_other_lines_bytewise(ctx: Any) -> None:
    """Пункт 2 приёмки третьей: файл сервера с концами строк `\r\n` — запись строк образов
    меняет только строки BACKEND_IMAGE и WEB_IMAGE, их конец строки — прежний; прочие строки —
    побайтно, голого `\n` нет."""
    crlf = ctx.paths.env_file.read_bytes().replace(b"\n", b"\r\n")
    ctx.paths.env_file.write_bytes(crlf)
    assert up(ctx, *GOOD)[0] == 0
    after = ctx.paths.env_file.read_bytes()
    old, new = crlf.split(b"\r\n"), after.split(b"\r\n")
    assert len(new) == len(old)
    changed = {line.split(b"=")[0] for line, was in zip(new, old, strict=True) if line != was}
    assert changed == {b"BACKEND_IMAGE", b"WEB_IMAGE"}
    assert b"\n" not in after.replace(b"\r\n", b"")


def test_last_line_without_line_end_stays_without_it(ctx: Any) -> None:
    """Пункт 2 приёмки третьей (порча своей серии): у последней строки файла сервера нет конца
    строки — заменённая строка остаётся без него, прочие строки — побайтно."""
    rows = [row for row in ctx.paths.env_file.read_bytes().split(b"\n") if row]
    last = next(row for row in rows if row.startswith(b"WEB_IMAGE="))
    head = b"".join(row + b"\n" for row in rows if row != last)
    ctx.paths.env_file.write_bytes(head + last)
    assert up(ctx, *GOOD)[0] == 0
    after = ctx.paths.env_file.read_bytes()
    assert after.endswith(f"\nWEB_IMAGE={IMAGES['WEB_IMAGE']}".encode())
    assert after.count(b"\n") == head.count(b"\n")


def test_server_file_not_utf8_is_a_refusal_before_changes(ctx: Any) -> None:
    """Мелочь 2 третьей (2026-12-01) и пункт 1 её приёмки к `4a85560`: файл сервера не в UTF-8 —
    отказ строгим чтением уже на `check` перед `up`, до изменений; файл байт в байт прежний."""
    data = ctx.paths.env_file.read_bytes() + NOT_UTF8
    ctx.paths.env_file.write_bytes(data)
    said = refusal(ctx, *GOOD, machine=True, allow=STARTS)
    assert said == "файл окружения не в UTF-8 — поправить руками"
    assert ctx.paths.env_file.read_bytes() == data


def test_server_file_not_utf8_before_the_write_is_a_refusal(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Пункт 1 приёмки третьей: файл сервера стал не-UTF-8 между `check` и записью строк —
    отказ до записи, а не замена битых байтов; файл байт в байт тот, что был к записи."""
    real = tool.predeploy_copy
    spoiled: list[bytes] = []

    def copy_then_spoil(*args: Any) -> None:
        real(*args)
        spoiled.append(ctx.paths.env_file.read_bytes() + NOT_UTF8)
        ctx.paths.env_file.write_bytes(spoiled[0])

    monkeypatch.setattr(tool, "predeploy_copy", copy_then_spoil)
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert rows(log)[-1] == (
        "итог: отказ — файл окружения не в UTF-8 — поправить руками и повторить up"
    )
    assert ctx.paths.env_file.read_bytes() == spoiled[0]


def roles_input(ctx: Any) -> bytes | None:
    """Вход команды скрипта ролей — то, что `up` дал `psql -f -`."""
    at = [argv for argv, _env in ctx.runner.calls].index((*head(ctx), *IN_DB, ROLES_SH))
    found: bytes | None = ctx.runner.stdins[at]
    return found


def test_roles_input_is_the_real_tree_script_byte_for_byte(ctx: Any) -> None:
    """Пункт 3 приёмки третьей к `4a85560`: на входе `psql` — ровно байты настоящего
    `deploy/db/roles.sql` дерева (подставка кладёт копию из рабочей копии), а не начало файла."""
    real = (ROOT / ROLES_SQL).read_bytes()
    assert (ctx.paths.service / ROLES_SQL).read_bytes() == real
    assert up(ctx, *GOOD)[0] == 0
    assert roles_input(ctx) == real


def test_roles_input_bigger_than_4kb_with_crlf_and_any_bytes(ctx: Any) -> None:
    """Пункт 3 и мелочь 2 приёмки третьей: скрипт больше 4 КБ, с `\r\n` и байтом не UTF-8 в
    заметке — на входе `psql` байт в байт, как у оракула: без перевода строк и замены байтов."""
    big = (ROOT / ROLES_SQL).read_bytes() + b"-- \xff\xfe\r\n" + b"-- pad\r\n" * 600
    assert len(big) > 1 << 12
    (ctx.paths.service / ROLES_SQL).write_bytes(big)
    assert up(ctx, *GOOD)[0] == 0
    assert roles_input(ctx) == big


def test_roles_script_is_read_right_after_the_tree_check(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Мелочь 1 приёмки третьей: скрипт ролей читается сразу после сверки дерева, а не через
    минуты копии: правка файла после копии на вход `psql` не попадает."""
    original = (ctx.paths.service / ROLES_SQL).read_bytes()
    real = tool.predeploy_copy

    def copy_then_change(*args: Any) -> None:
        real(*args)
        (ctx.paths.service / ROLES_SQL).write_bytes(b"-- changed after the copy\n")

    monkeypatch.setattr(tool, "predeploy_copy", copy_then_change)
    assert up(ctx, *GOOD)[0] == 0
    assert roles_input(ctx) == original


def test_roles_script_as_a_link_is_a_refusal(ctx: Any, tmp_path: Path) -> None:
    """Порча третьей «скрипт мимо `Files`»: скрипт ролей — ссылка — отказ, как у всех своих
    файлов: за ссылкой может быть чужое; команд докера нет."""
    foreign = tmp_path / "foreign.sql"
    foreign.write_bytes(b"-- not ours\n")
    path = ctx.paths.service / ROLES_SQL
    path.unlink()
    path.symlink_to(foreign)
    assert refusal(ctx, *GOOD) == f"{path} — ссылка: скрипт по ссылкам не ходит"


@pytest.mark.skipif(os.geteuid() == 0, reason="root читает и без прав")
def test_roles_script_unreadable_is_not_named_missing(ctx: Any) -> None:
    """Мелочь 4 приёмки третьей: скрипт есть, но не читается (права) — не «нет в дереве»: сбой
    скрипта с классом ошибки, команд докера нет."""
    path = ctx.paths.service / ROLES_SQL
    path.chmod(0)
    try:
        code, log = up(ctx, *GOOD)
    finally:
        path.chmod(0o644)
    assert code == 1
    assert rows(log)[-1] == "итог: сбой скрипта — PermissionError"
    assert [argv[0] for argv, _env in ctx.runner.calls if argv[0] != "git"] == []
