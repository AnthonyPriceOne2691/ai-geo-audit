"""Список частых и утёкших паролей пакета (A143, A144): файл пакета, `NOTICE.txt`, загрузка.

Файл пакета читает `load()` без пути — как в образе; шапку, сумму и сканер секретов судят байты
того же ресурса. Загрузка — на файлах в `tmp_path`: строки данных — с пробелом внутри, шапка — пять
строк (A144). Кэш `load()` у каждого теста пустой: mutmut гоняет набор дважды в одном процессе
(L63, L187).
"""

from __future__ import annotations

import gzip
import hashlib
import itertools
import re
import shutil
import subprocess
import sys
import unicodedata
from importlib import resources
from pathlib import Path

import dbtools
import envguard
import pytest

from ai_geo_audit.access import password_list
from ai_geo_audit.access.password_list import PasswordListError

DATA = resources.files("ai_geo_audit.access") / "data"
LIST = DATA / "common-passwords.txt.gz"
NOTICE = DATA / "NOTICE.txt"
#: Адрес — как в «Обозначениях» спеки.
ADDRESS = re.compile(r"://|^www\.|[^\s@]+@[^\s@]+\.[a-z]{2,}")
#: Шапка файла пакета — сборка 2026-12-04 (decisions).
HEADER = [
    "# Список частых и утёкших паролей: строка данных — пароль после правил; шапка — строки с #",
    "# источник: 100k-most-used-passwords-NCSC.txt — прочитано строк: 99840",
    "# источник: xato-net-10-million-passwords.txt — прочитано строк: 971959",
    "# лицензия: MIT, сборник SecLists; текст лицензии и правообладатель — NOTICE.txt",
    "# правила: NFC, нижний регистр, без пробелов по краям; 15–256 знаков; не адрес; "
    "без # в начале; из повторов — первая встреча",
    "# собрано: 2026-12-04",
    "# строк: 3000",
    "# сканер убрал: 3",
]
#: SHA-256 файла LICENSE сборника на коммите источников (T1a): текст MIT в `NOTICE.txt` — он же.
# pragma: allowlist nextline secret
LICENSE_SHA256 = "3dbdc93d5f8829de0941744841730a09c106d0732e5ae0e98ca1d77be7ded66c"
RULES = (
    "Правила отбора строки: NFC, нижний регистр, без пробелов по краям; годна строка от 15 до 256\n"
    "знаков — длина по строке данных, после нижнего регистра; "
    "не адрес (://, начало www. или кусок\n"
    "имя@домен.зона); без # в начале — так начинается шапка; из повторов — первая встреча."
)
#: Шапка файла в `tmp_path` — пять строк (A144).
HEADER5 = ["# a", "# b", "# c", "# d", "# e"]
#: Файлы-источники списка пакета и лицензия — их называет шапка (A143).
NAMED = ("100k-most-used-passwords-NCSC.txt", "xato-net-10-million-passwords.txt", "лицензия: MIT")
#: Знаки, на которых `str.splitlines()` режет строку, кроме LF: CR, VT, FF, FS, GS, RS, NEL, LS, PS.
SEPARATORS = (0x0D, 0x0B, 0x0C, 0x1C, 0x1D, 0x1E, 0x85, 0x2028, 0x2029)


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Кэш `load()` пустой у каждого теста: набор идёт дважды в одном процессе (L63, L187)."""
    monkeypatch.setattr(password_list, "_CACHE", {})


def package_lines() -> list[str]:
    return gzip.decompress(LIST.read_bytes()).decode().removesuffix("\n").split("\n")


def packed(
    tmp_path: Path, count: int, header: list[str] = HEADER5, first: tuple[str, ...] = ()
) -> Path:
    """Файл списка в `tmp_path`: шапка, строки `first` и `count` строк данных с пробелом внутри."""
    path = tmp_path / f"list-{count}.txt.gz"
    lines = [*header, *first, *(f"pass phrase {n:05d}" for n in range(count))]
    path.write_bytes(gzip.compress("".join(f"{line}\n" for line in lines).encode(), mtime=0))
    return path


def test_a143_package_list() -> None:
    """A143: файл списка пакета — не меньше 3000 строк данных; строки шапки начинаются с `#`:
    шапка — сверху, строки данных — без `#`."""
    lines = package_lines()
    header = list(itertools.takewhile(lambda line: line.startswith("#"), lines))
    assert len(password_list.load()) >= 3000
    assert header != []
    assert not [line for line in lines[len(header) :] if line.startswith("#")]


def test_a143_package_rows() -> None:
    """A143: каждая строка данных — NFC, нижний регистр, 15–256 знаков, без повторов, не адрес."""
    data = [line for line in package_lines() if not line.startswith("#")]
    assert len(set(data)) == len(data)
    assert [
        line
        for line in data
        if not unicodedata.is_normalized("NFC", line)
        or line != line.lower()
        or not 15 <= len(line) <= 256
        or ADDRESS.search(line)
    ] == []


def test_package_rows_stripped() -> None:
    """Строки данных пакета — без пробелов по краям (план, правила отбора: обрезка пробелов по
    краям)."""
    data = [line for line in package_lines() if not line.startswith("#")]
    assert [line for line in data if line != line.strip()] == []


def test_a143_header() -> None:
    """A143: шапка файла — `# строк:` равно числу строк данных; источники и лицензия названы."""
    lines = package_lines()
    header = [line for line in lines if line.startswith("#")]
    assert f"# строк: {len(lines) - len(header)}" in header
    assert [name for name in NAMED if not any(name in line for line in header)] == []


def test_package_header_whole() -> None:
    """Шапка файла пакета целиком и сверху — сборка 2026-12-04 (README, пересборка; decisions):
    прочитано 99 840 строк NCSC и 971 959 строк xato, 3000 строк, сканер убрал 3."""
    lines = package_lines()
    assert lines[: len(HEADER)] == HEADER
    assert [line for line in lines if line.startswith("#")] == HEADER


def test_a143_notice() -> None:
    """A143: `NOTICE.txt` — текст лицензии MIT сборника, имена файлов-источников, правила отбора,
    сканеры сборки и sha256 их файлов."""
    text = NOTICE.read_text(encoding="utf-8")
    license_text = text[text.index("MIT License\n") :].encode()
    assert hashlib.sha256(license_text).hexdigest() == LICENSE_SHA256
    assert "Passwords/Common-Credentials/100k-most-used-passwords-NCSC.txt" in text
    assert "Passwords/Common-Credentials/xato-net-10-million-passwords.txt" in text
    assert RULES in text
    wheel = re.search(r"detect_secrets-1\.5\.0-py3-none-any\.whl — sha256\n  ([0-9a-f]{64});", text)
    a23 = re.search(r"scan_a23_lines\.py — sha256\n  ([0-9a-f]{64});", text)
    assert wheel and a23
    locked = (dbtools.BACKEND / "uv.lock").read_text(encoding="utf-8")
    assert f'detect_secrets-1.5.0-py3-none-any.whl", hash = "sha256:{wheel[1]}"' in locked


def test_a143_checksum() -> None:
    """A143: контрольная сумма SHA-256 файла — равна записанной в `NOTICE.txt`."""
    digest = hashlib.sha256(LIST.read_bytes()).hexdigest()
    assert f"SHA-256 файла common-passwords.txt.gz:\n{digest}  " in NOTICE.read_text(
        encoding="utf-8"
    )


def test_a143_secrets_scanner(tmp_path: Path) -> None:
    """A143: сканер секретов по распакованному списку — 0 находок: `detect-secrets-hook` с копией
    снимка репозитория, как в сборке (проба 8)."""
    unpacked = tmp_path / "common-passwords.txt"
    unpacked.write_bytes(gzip.decompress(LIST.read_bytes()))
    baseline = tmp_path / "baseline.json"
    shutil.copyfile(envguard.ROOT / ".secrets.baseline", baseline)
    hook = Path(sys.executable).with_name("detect-secrets-hook")
    done = subprocess.run(
        [str(hook), "--baseline", str(baseline), str(unpacked)],
        capture_output=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_a144_missing(tmp_path: Path) -> None:
    """A144: `load(путь)`, файла нет — `PasswordListError` с путём."""
    path = tmp_path / "absent.txt.gz"
    with pytest.raises(PasswordListError) as caught:
        password_list.load(path)
    assert str(caught.value) == f"Файла списка паролей нет: {path}"


def test_a144_2999(tmp_path: Path) -> None:
    """A144: 2999 строк данных и 5 шапки — `PasswordListError`:
    «2999 строк, нужно не меньше 3000»."""
    path = packed(tmp_path, 2999)
    with pytest.raises(PasswordListError) as caught:
        password_list.load(path)
    assert str(caught.value) == f"В списке паролей 2999 строк, нужно не меньше 3000: {path}"


def test_a144_3000(tmp_path: Path) -> None:
    """A144: 3000 строк данных и 5 шапки — загружен: 3000 строк."""
    loaded = password_list.load(packed(tmp_path, 3000))
    assert loaded == frozenset(f"pass phrase {n:05d}" for n in range(3000))


@pytest.mark.parametrize(
    "damage",
    ["not-gzip", "cut", "crc", "deflate", "not-utf8"],
)
def test_a144_not_unpacking(tmp_path: Path, damage: str) -> None:
    """A144: файл не распаковывается — `PasswordListError`: «не распаковывается» и путь; порча — не
    gzip, обрезан, не та сумма CRC, битый поток deflate, строки не в UTF-8."""
    good = packed(tmp_path, 3000).read_bytes()
    damaged = {
        "not-gzip": b"pass phrase 00001\n",
        "cut": good[:-10],
        "crc": good[:-8] + bytes([good[-8] ^ 0xFF]) + good[-7:],
        "deflate": good[:30] + bytes([good[30] ^ 0xFF]) + good[31:],
        "not-utf8": gzip.compress(b"\xff\xfe-broken-line-15c\n", mtime=0),
    }[damage]
    path = tmp_path / "damaged.txt.gz"
    path.write_bytes(damaged)
    with pytest.raises(PasswordListError) as caught:
        password_list.load(path)
    assert str(caught.value) == f"Файл списка паролей не распаковывается: {path}"


def test_error_reasons(tmp_path: Path) -> None:
    """Причина отказа — ещё и кодом `reason`: файла нет — `missing`, 2999 строк — `short`, не gzip —
    `unpack` (README: «с путём и причиной»; decisions: `PasswordListError(reason, **values)`)."""
    damaged = tmp_path / "damaged.txt.gz"
    damaged.write_bytes(b"pass phrase 00001\n")
    reasons = []
    for path in (tmp_path / "absent.txt.gz", packed(tmp_path, 2999), damaged):
        with pytest.raises(PasswordListError) as caught:
            password_list.load(path)
        reasons.append(caught.value.reason)
    assert reasons == ["missing", "short", "unpack"]


def test_load_splits_on_lf_only(tmp_path: Path) -> None:
    """Файл делится на строки только по LF (докстринг модуля: строки UTF-8 через LF): CR, VT, FF,
    FS, GS, RS, NEL, LS и PS внутри строки данных — та же строка, а не несколько «паролей»."""
    inner = f"pass{''.join(map(chr, SEPARATORS))}-inner-separators"
    loaded = password_list.load(packed(tmp_path, 3000, first=(inner,)))
    assert inner in loaded
    assert len(loaded) == 3001


def test_package_resource_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ресурса пакета нет — `load()` без пути: `PasswordListError` с путём ресурса от модуля, а не
    «годен любой» (план: файл не попал в образ)."""
    monkeypatch.setattr(password_list, "FILE", "data/absent.txt.gz")
    with pytest.raises(PasswordListError) as caught:
        password_list.load()
    path = Path(password_list.__file__).parent / "data" / "absent.txt.gz"
    assert str(caught.value) == f"Файла списка паролей нет: {path}"


def test_load_cached(tmp_path: Path) -> None:
    """Кэш на процесс: второй вызов файла не читает — файл снят после первой загрузки, список тот
    же; другой путь читается своим."""
    first = packed(tmp_path, 3000)
    loaded = password_list.load(first)
    first.unlink()
    assert password_list.load(first) is loaded
    assert len(password_list.load(packed(tmp_path, 3001))) == 3001
