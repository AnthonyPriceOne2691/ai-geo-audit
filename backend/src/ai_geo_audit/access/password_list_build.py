"""Сборка списка частых и утёкших паролей: `python -m ai_geo_audit.access.password_list_build`.

Без сети, из локальных файлов. Источники читаются по очереди, строка за строкой, в UTF-8; строка
идёт в правила отбора (`password_list_rules`). Кандидаты идут к сканерам пачками по 10 000 строк
— файлом, путь которого дописывается к команде `--scanner`. Кандидат с CR внутри — отказ: сканеры
читают пачку с универсальным переводом строки, и номера строк у них и у сборки разошлись бы.
Сканер отвечает, как `detect-secrets-hook`: строка `Location:    <файл>:<номер>` на каждую
названную строку пачки, код 0 без названных или 1 с ними; не запустился или ответил иначе —
отказ. Названные строки выбрасываются, их число — в выводе и в шапке. Чтение кончается, когда
после пачки годных набралось `--target`; предела чтения нет. Файл пишется только при успехе: gzip
без имени файла и с нулевым временем, дата сборки — аргументом, шапка — строки с `#`. Отказ —
фраза в stderr и код 1, без Traceback; файла нет. Модуль исполняется как `__main__`, поэтому своих
классов исключений не держит; `config` не импортирует. Примеры спеки — A142.
"""

from __future__ import annotations

import argparse
import gzip
import io
import itertools
import os
import re
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import NoReturn

from ai_geo_audit.access import password_list_rules as rules

#: Пачка кандидатов сканерам, строк.
BATCH = 10_000
#: Сколько строк данных нужно, если `--target` не дан.
TARGET = 3000
#: Строка сканера о названной строке пачки — как у `detect-secrets-hook`; вывод — байтами.
LOCATION = re.compile(rb"^Location:\s+.+:(\d+)$", re.MULTILINE)
TITLE = "# Список частых и утёкших паролей: строка данных — пароль после правил; шапка — строки с #"
LICENSE = "# лицензия: MIT, сборник SecLists; текст лицензии и правообладатель — NOTICE.txt"
RULES = (
    "# правила: NFC, нижний регистр, без пробелов по краям; 15–256 знаков; не адрес; "
    "без # в начале; из повторов — первая встреча"
)
#: Фразы отказа по причинам.
PHRASES = {
    "no_scanner": "нужен путь к сканеру",
    "no_source": "нет файла источника: {path}",
    "encoding": "источник {name}: строка {line} не в UTF-8",
    "carriage": "источник {name}: строка {line} — перевод каретки (CR) внутри строки",
    "short": "источник кончился: {have} строк из {target}",
    "start": "сканер «{command}» не запускается",
    "scanner": "сканер «{command}» ответил не по форме: код {code}, названо строк {named}",
}


def fail(reason: str, **values: object) -> NoReturn:
    """Отказ сборки: фраза причины в stderr и код 1, без Traceback."""
    raise SystemExit(PHRASES[reason].format(**values))


def _lines(sources: list[Path], counts: list[int]) -> Iterator[str]:
    """Строки источников по очереди; `counts` — сколько прочитано из каждого."""
    for i, source in enumerate(sources):
        with source.open("rb") as fh:
            for raw in fh:
                counts[i] += 1
                try:
                    text = raw.decode()
                except UnicodeDecodeError:
                    fail("encoding", name=source.name, line=counts[i])
                yield text


def _candidates(sources: list[Path], counts: list[int]) -> Iterator[str]:
    """Годные строки по очереди; CR внутри — отказ с источником и номером строки в нём: текущий
    источник — последний, из которого что-то прочитано."""
    for line in rules.pick(_lines(sources, counts)):
        if "\r" in line:
            at = max(i for i, count in enumerate(counts) if count)
            fail("carriage", name=sources[at].name, line=counts[at])
        yield line


def _scan(command: str, batch: str) -> set[int]:
    """Номера строк пачки, которые назвал сканер; не запустился или ответил не по форме — отказ."""
    try:
        argv = [*shlex.split(command), batch]
        # Команда сканера — аргумент сборки от исполнителя, а не вход сервиса.
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE)  # noqa: S603 -- выше
    except (ValueError, OSError):
        fail("start", command=command)
    with proc:
        out, _ = proc.communicate()
    named = {int(number) for number in LOCATION.findall(out)}
    if (proc.returncode, bool(named)) not in {(0, False), (1, True)}:
        fail("scanner", command=command, code=proc.returncode, named=len(named))
    return named


def _named(scanners: list[str], chunk: tuple[str, ...]) -> set[int]:
    """Номера строк пачки, которые назвал хоть один сканер."""
    with tempfile.NamedTemporaryFile() as batch:
        batch.write("".join(f"{line}\n" for line in chunk).encode())
        batch.flush()
        return set().union(*(_scan(command, batch.name) for command in scanners))


def collect(
    sources: list[Path], scanners: list[str], target: int, batch: int
) -> tuple[list[str], int, list[int]]:
    """Строки данных, сколько убрали сканеры и сколько прочитано из каждого источника."""
    counts = [0] * len(sources)
    kept: list[str] = []
    removed = 0
    for chunk in itertools.batched(_candidates(sources, counts), batch):
        named = _named(scanners, chunk)
        survivors = [line for number, line in enumerate(chunk, 1) if number not in named]
        removed += len(chunk) - len(survivors)
        kept += survivors
        if len(kept) >= target:
            return kept[:target], removed, counts
    fail("short", have=len(kept), target=target)


def _write(out: Path, text: str) -> None:
    """Файл списка: gzip с нулевым временем и без имени файла — у `BytesIO` имени нет; запись —
    временным файлом и `os.replace`, при сбое временный файл убирается."""
    packed = io.BytesIO()
    with gzip.GzipFile(mode="wb", fileobj=packed, mtime=0) as gz:
        gz.write(text.encode())
    tmp = out.with_name(f".{out.name}.tmp")
    try:
        tmp.write_bytes(packed.getvalue())
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink()
        raise


def _parser() -> argparse.ArgumentParser:
    """Источники по очереди, `--out`, `--date`, `--target`; `--scanner` — сколько угодно раз."""
    parser = argparse.ArgumentParser()
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--date", required=True)
    parser.add_argument("--target", type=int, default=TARGET)
    parser.add_argument("--scanner", action="append")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Сборка: код 0 и файл списка; отказ — `SystemExit` с фразой, файла нет."""
    args = _parser().parse_args(argv)
    if not args.scanner:
        fail("no_scanner")
    for source in args.sources:
        if not source.is_file():
            fail("no_source", path=source)
    data, removed, counts = collect(args.sources, args.scanner, args.target, BATCH)
    header = [
        TITLE,
        *(
            f"# источник: {source.name} — прочитано строк: {counts[i]}"
            for i, source in enumerate(args.sources)
        ),
        LICENSE,
        RULES,
        f"# собрано: {args.date}",
        f"# строк: {len(data)}",
        f"# сканер убрал: {removed}",
    ]
    _write(args.out, "".join(f"{line}\n" for line in header + data))
    print(f"строк: {len(data)}; сканер убрал: {removed}; файл: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
