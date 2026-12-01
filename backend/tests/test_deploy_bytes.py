"""Скрипт выката, байты файлов `deploy.py up` (Ч1.6в-2а, приёмка третьей к `4a85560`): файл
сервера читается строго в UTF-8 и без перевода строк — прочие строки побайтно, и `\r\n` тоже; не
UTF-8 — отказ до изменений или до записи. Машина — подставной исполнитель с записями пробы
(`deploy_records`); без Docker и без сети."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from deploy_fakes import tool
from test_deploy_raise import IMAGES, stack_ctx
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
