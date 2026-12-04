"""Сборка списка частых и утёкших паролей (A142): малый источник `R` и подменные сканеры.

`R` — 15 строк «Обозначений» спеки; знаки, которых на глаз не различить, — кодами: «ё» в NFC и в
NFD, `İ` (L128); длины и байты сверяет `test_samples`. Сборку зовёт `main` в процессе — так её
судит mutmut; вход `python -m` — ещё и подпроцессом (L123). Подменные сканеры — настоящие
подпроцессы и отвечают, как настоящие (проба 8, L84): «секретов» — как `detect-secrets-hook`, с
флагом `--baseline <файл>` и путём пачки; «слов» — как сканер A23, ровно с одним путём. Оба
называют строки, равные слову целиком, строкой `Location:    <файл>:<номер>`; код 0 — чисто,
1 — названы, 2 — не те аргументы.
"""

from __future__ import annotations

import gzip
import os
import shlex
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import dbtools
import pytest

from ai_geo_audit.access import password_list_build as build

SRC = dbtools.BACKEND / "src"
YO = chr(0x451)
#: «ёлка-ёжик-ёмкость» в NFC: «ё» — U+0451, 17 кодовых точек.
YOLKA = f"{YO}лка-{YO}жик-{YO}мкость"
#: `R` — малый поддельный источник (спека, «Обозначения»).
R = (
    "short-pass-14c",
    "long-enough-15c",
    "Long-Enough-15C",
    "",
    "  padded-line-15c  ",
    "name@example.test",
    "www.example.test/x1",
    "https://example.test",
    "a" * 256,
    "a" * 257,
    unicodedata.normalize("NFD", YOLKA),
    YOLKA,
    YOLKA.upper(),
    "scanner-names-this",
    "alpha-beta-gamma-1",
)
#: Данные сборки из `R` с `--target 5`: строки 2, 5, 9, 11, 15.
DATA5 = ["long-enough-15c", "padded-line-15c", "a" * 256, YOLKA, "alpha-beta-gamma-1"]
#: Строка из 256 знаков `İ` (U+0130): после нижнего регистра — 512 знаков.
DOTTED = chr(0x130) * 256
HASHED = "#line-with-hash-15c"
DATE = "2026-11-19"
#: Перевод каретки (CR, U+000D): сканеры читают пачку с универсальным переводом строки.
CR = chr(0x0D)
#: Строки на краях правил: адрес — «Обозначения» спеки, NFC и нижний регистр — In scope. Годны 1, 2,
#: 4, 5, 6: `www.` не в начале; зона из одной буквы; имя и домен через пробел; лигатура fi
#: (U+FB01) — NFC, а не NFKC; `ß` (U+00DF) — нижний регистр, а не casefold. Строка 3 — адрес с
#: зоной из двух букв: `zz` — код ISO 3166 для частного употребления, в корне DNS такой зоны нет.
EDGES = (
    "my-www.example-pass",
    "pass-name@host.x-yz",
    "pass-name@example.zz",
    "my pass@word with.dots",
    f"con{chr(0xFB01)}dential-pass-15",
    f"stra{chr(0xDF)}e-passwort-15c",
)
#: Подделка `detect-secrets-hook`: `--baseline <файл слов>` и ровно один путь пачки.
SECRETS = """
import sys
from pathlib import Path

args = sys.argv[1:]
if len(args) != 3 or args[0] != "--baseline" or not Path(args[1]).is_file():
    print("usage: detect-secrets-hook [-h] [--baseline FILENAME] [filenames ...]", file=sys.stderr)
    sys.exit(2)
words = set(Path(args[1]).read_text(encoding="utf-8").split("\\n")) - {""}
lines = Path(args[2]).read_text(encoding="utf-8").split("\\n")
hits = [n for n, line in enumerate(lines, 1) if line in words]
if hits:
    print("ERROR: Potential secrets about to be committed to git repo!")
for n in hits:
    print()
    print("Secret Type: Keyword")
    print(f"Location:    {args[2]}:{n}")
if hits:
    print()
    print("Possible mitigations:")
sys.exit(1 if hits else 0)
"""
#: Подделка сканера слов A23: ровно один путь пачки; слова вписаны вместо `@WORDS@`.
WORDS = """
import sys
from pathlib import Path

WORDS = @WORDS@
if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
    print("нужен ровно один путь к файлу строк", file=sys.stderr)
    sys.exit(2)
lines = Path(sys.argv[1]).read_text(encoding="utf-8").split("\\n")
hits = [n for n, line in enumerate(lines, 1) if line in WORDS]
if hits:
    print(f"A23: совпадений {len(hits)}")
for n in hits:
    print(f"Location:    {sys.argv[1]}:{n}")
sys.exit(1 if hits else 0)
"""
#: Сканер не по форме: печатает `@OUT@` (`{path}` — путь пачки) и выходит кодом `@CODE@`.
ODD = """
import sys

print(@OUT@.replace("{path}", sys.argv[-1]), end="")
sys.exit(@CODE@)
"""
#: Сканер-счётчик: дописывает в файл `@LOG@` число строк каждой пачки, строк не называет.
SIZES = """
import sys
from pathlib import Path

lines = Path(sys.argv[-1]).read_bytes().count(b"\\n")
with open(@LOG@, "a", encoding="utf-8") as log:
    print(lines, file=log)
"""


def command(script: Path, *flags: str) -> str:
    """Команда `--scanner`: тот же Python без site и байткода; путь пачки сборка допишет сама."""
    return shlex.join([sys.executable, "-I", "-S", "-B", str(script), *flags])


class Fakes:
    """Подменные сканеры в своей папке: каждый метод пишет сценарий и отдаёт команду."""

    def __init__(self, root: Path) -> None:
        root.mkdir()
        self.root = root
        self.count = 0

    def _script(self, text: str) -> Path:
        self.count += 1
        path = self.root / f"fake{self.count}.py"
        path.write_text(text, encoding="utf-8")
        return path

    def words(self, *words: str) -> str:
        """Как сканер A23: называет строки, равные словам."""
        return command(self._script(WORDS.replace("@WORDS@", repr(set(words)))))

    def secrets(self, *words: str) -> str:
        """Как `detect-secrets-hook`: слова — в файле `--baseline`."""
        script = self._script(SECRETS)
        baseline = self.root / f"baseline{self.count}.txt"
        baseline.write_text("".join(f"{word}\n" for word in words), encoding="utf-8")
        return command(script, "--baseline", str(baseline))

    def odd(self, code: int, out: str) -> str:
        """Ответ не по форме: вывод `out` и код `code`."""
        return command(self._script(ODD.replace("@OUT@", repr(out)).replace("@CODE@", str(code))))

    def sizes(self, log: Path) -> str:
        """Счётчик: число строк каждой пачки — строкой в `log`; код 0, строк не называет."""
        return command(self._script(SIZES.replace("@LOG@", repr(str(log)))))


@dataclass
class Built:
    """Итог сборки в процессе: код, вывод и файл; строки распакованного файла."""

    code: int
    out: str
    path: Path

    @property
    def lines(self) -> list[str]:
        return gzip.decompress(self.path.read_bytes()).decode().removesuffix("\n").split("\n")

    @property
    def header(self) -> list[str]:
        return [line for line in self.lines if line.startswith("#")]

    @property
    def data(self) -> list[str]:
        return [line for line in self.lines if not line.startswith("#")]


def write_source(path: Path, lines: tuple[str, ...] | list[str]) -> Path:
    path.write_bytes("".join(f"{line}\n" for line in lines).encode())
    return path


def argv(sources: list[Path], out: Path, scanners: list[str], target: int | None = 5) -> list[str]:
    """Аргументы сборки: дата — `2026-11-19`; `target=None` — без `--target`."""
    args = [*map(str, sources), "--out", str(out), "--date", DATE]
    if target is not None:
        args += ["--target", str(target)]
    for scanner in scanners:
        args += ["--scanner", scanner]
    return args


def built(
    capsys: pytest.CaptureFixture[str],
    sources: list[Path],
    out: Path,
    scanners: list[str],
    target: int = 5,
) -> Built:
    code = build.main(argv(sources, out, scanners, target))
    return Built(code, capsys.readouterr().out, out)


def refused(args: list[str]) -> str:
    """Фраза отказа сборки в процессе: `SystemExit` с текстом — код 1 у процесса."""
    with pytest.raises(SystemExit) as stop:
        build.main(args)
    return str(stop.value)


def entry(args: list[str], **extra: str) -> subprocess.CompletedProcess[str]:
    """Вход `python -m` подпроцессом: окружение с нуля; `PYTHONPATH` окружения проходит — порчам на
    копии `src`, без него — исходный `src`; покрытию — `COVERAGE_*`."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.environ.get("PYTHONPATH", str(SRC)),
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    env.update({k: v for k, v in os.environ.items() if k.startswith("COVERAGE_")})
    return subprocess.run(
        [sys.executable, "-m", "ai_geo_audit.access.password_list_build", *args],
        env=env | extra,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )


def left(tmp_path: Path) -> list[str]:
    """Что лежит в `tmp_path`: после отказа — только источники и подделки, без файла и `.tmp`."""
    return sorted(path.name for path in tmp_path.iterdir())


@pytest.fixture
def fakes(tmp_path: Path) -> Fakes:
    return Fakes(tmp_path / "fakes")


@pytest.fixture
def r_source(tmp_path: Path) -> Path:
    return write_source(tmp_path / "r.txt", R)


@pytest.fixture
def from_r(
    r_source: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> Built:
    """Сборка из `R`, `--target 5`, `--date 2026-11-19`; сканер называет строку 14."""
    return built(capsys, [r_source], tmp_path / "list.txt.gz", [fakes.words(R[13])])


def test_samples() -> None:
    """Строки `R` — как в «Обозначениях»: длины в знаках; «ё» в NFD и NFC — байтами; `İ`."""
    assert len(R) == 15
    assert [len(R[0]), len(R[1]), len(R[4].strip()), len(R[8]), len(R[9])] == [14, 15, 15, 256, 257]
    assert R[3] == "" and R[2].lower() == R[1]
    assert (len(R[10]), len(R[11])) == (20, 17)
    assert R[10].encode()[:4] == b"\xd0\xb5\xcc\x88" and R[11].encode()[:2] == b"\xd1\x91"
    assert unicodedata.normalize("NFC", R[10]) == R[11] and R[12].lower() == R[11]
    assert (len(DOTTED), len(DOTTED.lower()), len(HASHED)) == (256, 512, 19)


def test_a142_target5(from_r: Built) -> None:
    """A142: сборка из `R`, `--target 5`, `--date 2026-11-19` — код 0; данные — строки 2, 5, 9,
    11, 15."""
    assert from_r.code == 0
    assert from_r.data == DATA5


@pytest.mark.parametrize("tail", [(), ("LONG-ENOUGH-15C",)], ids=["R", "R-repeat-of-2-at-end"])
def test_a142_order(
    tmp_path: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str], tail: tuple[str, ...]
) -> None:
    """A142: тот же итог: порядок строк — 2, 5, 9, 11, 15, как шли; от повтора — первая встреча:
    повтор строки 2 в конце `R` её места не меняет."""
    source = write_source(tmp_path / "r.txt", [*R, *tail])
    done = built(capsys, [source], tmp_path / "list.txt.gz", [fakes.words(R[13])])
    assert done.data == DATA5


def test_a142_short_empty_long(from_r: Built) -> None:
    """A142: тот же итог: строк 1, 4 и 10 нет — короче 15 знаков, пустая, длиннее 256."""
    assert R[0] not in from_r.data and "" not in from_r.data and R[9] not in from_r.data


def test_a142_repeats(from_r: Built) -> None:
    """A142: тот же итог: строк 3, 12 и 13 нет — повторы 2 и 11 после NFC и нижнего регистра."""
    assert from_r.data.count(R[1]) == 1 and from_r.data.count(YOLKA) == 1
    assert R[2] not in from_r.data and R[12] not in from_r.data and R[10] not in from_r.data


def test_a142_addresses(from_r: Built) -> None:
    """A142: тот же итог: строк 6, 7, 8 нет — адреса."""
    assert not {R[5], R[6], R[7]} & set(from_r.data)


def test_a142_strip_and_nfc(from_r: Built) -> None:
    """A142: тот же итог: строка 5 — без пробелов по краям; строка 11 — в NFC, 17 кодовых точек."""
    assert from_r.data[1] == "padded-line-15c"
    assert from_r.data[3] == YOLKA and len(from_r.data[3]) == 17


def test_a142_scanner_removed(from_r: Built) -> None:
    """A142: тот же итог: строки 14 нет; «сканер убрал: 1» — в выводе и в шапке."""
    assert R[13] not in from_r.lines
    assert "сканер убрал: 1" in from_r.out
    assert "# сканер убрал: 1" in from_r.header


def test_a142_header(from_r: Built) -> None:
    """A142: шапка итога — `# строк: 5`; `# собрано: 2026-11-19` — ровно аргумент; источники."""
    assert "# строк: 5" in from_r.header
    assert "# собрано: 2026-11-19" in from_r.header
    assert any("r.txt" in line for line in from_r.header)


def test_header_whole(from_r: Built) -> None:
    """Шапка — строки с `#` по порядку: заголовок, источник и сколько его строк прочитано, лицензия,
    правила, дата, число строк, сколько убрал сканер (план, «Approach»: состав шапки; строка на
    источник — decisions); шапка сверху, за ней — только строки данных."""
    assert from_r.header == [
        "# Список частых и утёкших паролей: строка данных — пароль после правил; "
        "шапка — строки с #",
        "# источник: r.txt — прочитано строк: 15",
        "# лицензия: MIT, сборник SecLists; текст лицензии и правообладатель — NOTICE.txt",
        "# правила: NFC, нижний регистр, без пробелов по краям; 15–256 знаков; не адрес; "
        "без # в начале; из повторов — первая встреча",
        "# собрано: 2026-11-19",
        "# строк: 5",
        "# сканер убрал: 1",
    ]
    assert from_r.lines == from_r.header + from_r.data


def test_a142_target3(
    r_source: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A142: `--target 3` — данные — строки 2, 5, 9: первые три годные по порядку."""
    done = built(capsys, [r_source], tmp_path / "list.txt.gz", [fakes.words(R[13])], target=3)
    assert done.data == DATA5[:3]


def test_a142_source_ended(r_source: Path, fakes: Fakes, tmp_path: Path) -> None:
    """A142: `--target 6` — код 1: «источник кончился: 5 строк из 6»; файла нет."""
    out = tmp_path / "list.txt.gz"
    assert refused(argv([r_source], out, [fakes.words(R[13])], target=6)) == (
        "источник кончился: 5 строк из 6"
    )
    assert left(tmp_path) == ["fakes", "r.txt"]


def test_a142_no_scanner(r_source: Path, tmp_path: Path) -> None:
    """A142: без `--scanner` — код 1: «нужен путь к сканеру»; файла нет."""
    assert refused(argv([r_source], tmp_path / "list.txt.gz", [])) == "нужен путь к сканеру"
    assert left(tmp_path) == ["r.txt"]


def test_a142_two_scanners(
    r_source: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A142: два сканера называют строки 14 и 15, `--target 4` — данные — 2, 5, 9, 11;
    «убрал: 2»."""
    scanners = [fakes.secrets(R[13]), fakes.words(R[14])]
    done = built(capsys, [r_source], tmp_path / "list.txt.gz", scanners, target=4)
    assert done.data == DATA5[:4]
    assert "сканер убрал: 2" in done.out and "# сканер убрал: 2" in done.header


def test_a142_two_builds_equal(r_source: Path, fakes: Fakes, tmp_path: Path) -> None:
    """A142: две сборки из `R` в разные пути — файлы равны побайтно: входом `python -m`, в двух
    процессах с разным `PYTHONHASHSEED` (L251)."""
    outs = [tmp_path / "one.txt.gz", tmp_path / "two" / "other-name.txt.gz"]
    outs[1].parent.mkdir()
    scanner = fakes.words(R[13])
    for seed, out in zip(("1", "4242"), outs, strict=True):
        done = entry(argv([r_source], out, [scanner]), PYTHONHASHSEED=seed)
        assert done.returncode == 0, done.stderr
    assert outs[0].read_bytes() == outs[1].read_bytes()


def test_gzip_header(from_r: Built) -> None:
    """Файл — gzip без имени файла и с нулевым временем (план, Decisions): флаги 0, время 0;
    система — 255, «не названа», как пишет `GzipFile` на любой машине (проба 6)."""
    head = from_r.path.read_bytes()[:10]
    assert head[:4] == b"\x1f\x8b\x08\x00" and head[4:8] == bytes(4) and head[9] == 255


def test_a142_batch_of_4(
    r_source: Path,
    fakes: Fakes,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A142: сборка из `R` с пачкой сканерам в 4 строки — итог тот же, что с пачкой 10 000."""
    scanner = fakes.words(R[13])
    whole = built(capsys, [r_source], tmp_path / "whole.txt.gz", [scanner])
    monkeypatch.setattr(build, "BATCH", 4)
    by_4 = built(capsys, [r_source], tmp_path / "by-4.txt.gz", [scanner])
    assert by_4.path.read_bytes() == whole.path.read_bytes()
    assert by_4.data == DATA5


def test_removed_summed_over_batches(
    r_source: Path,
    fakes: Fakes,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Сканер называет строку в каждой из двух пачек по 4, `--target 4`: «убрал» — сумма пачек, 2,
    а не число последней пачки; файл — тот же, что с пачкой 10 000."""
    scanner = fakes.words(DATA5[1], R[13])
    whole = built(capsys, [r_source], tmp_path / "whole.txt.gz", [scanner], target=4)
    monkeypatch.setattr(build, "BATCH", 4)
    by_4 = built(capsys, [r_source], tmp_path / "by-4.txt.gz", [scanner], target=4)
    assert by_4.out == f"строк: 4; сканер убрал: 2; файл: {by_4.path}\n"
    assert by_4.header[-1] == "# сканер убрал: 2"
    assert by_4.data == [DATA5[0], *DATA5[2:]]
    assert by_4.path.read_bytes() == whole.path.read_bytes()


def test_reading_stops_after_batch(
    r_source: Path,
    fakes: Fakes,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Пачка в 4, `--target 3`: чтение кончается на пачке, где набралось 3, — из `R` прочитано 11
    строк, а не 15; данные — первые три годные."""
    monkeypatch.setattr(build, "BATCH", 4)
    done = built(capsys, [r_source], tmp_path / "list.txt.gz", [fakes.words(R[13])], target=3)
    assert "# источник: r.txt — прочитано строк: 11" in done.header
    assert done.data == DATA5[:3]


def test_batch_of_10000(tmp_path: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str]) -> None:
    """Кандидаты идут к сканерам пачками по 10 000 (спека, In scope): 10 001 годная строка,
    `--target 10001` — две пачки, 10 000 строк и 1."""
    source = write_source(tmp_path / "many.txt", [f"pass phrase {n:05d}" for n in range(10_001)])
    log = tmp_path / "sizes.log"
    done = built(capsys, [source], tmp_path / "list.txt.gz", [fakes.sizes(log)], target=10_001)
    assert log.read_text(encoding="utf-8").split() == ["10000", "1"]
    assert len(done.data) == 10_001


def test_a142_dotted_i(tmp_path: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str]) -> None:
    """A142: `R` и строка из 256 знаков `İ` (U+0130) — её нет: после нижнего регистра 512 знаков."""
    source = write_source(tmp_path / "r.txt", [DOTTED, *R])
    done = built(capsys, [source], tmp_path / "list.txt.gz", [fakes.words(R[13])])
    assert DOTTED.lower() not in done.lines and DOTTED not in done.lines
    assert done.data == DATA5


def test_a142_hash_line(tmp_path: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str]) -> None:
    """A142: `R` и строка `#line-with-hash-15c` — её нет: с `#` начинается шапка."""
    source = write_source(tmp_path / "r.txt", [HASHED, *R])
    done = built(capsys, [source], tmp_path / "list.txt.gz", [fakes.words(R[13])])
    assert HASHED not in done.lines
    assert done.data == DATA5


def test_rules_edges(tmp_path: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str]) -> None:
    """Края правил отбора (адрес — «Обозначения» спеки, NFC и нижний регистр — In scope): `www.` —
    только в начале; зона адреса — от двух букв; имя и домен адреса — без пробелов; NFC оставляет
    лигатуру fi (U+FB01), нижний регистр — `ß`. Данные — строки 1, 2, 4, 5, 6; строка 3 — адрес."""
    source = write_source(tmp_path / "edges.txt", EDGES)
    done = built(capsys, [source], tmp_path / "list.txt.gz", [fakes.words()])
    assert done.data == [*EDGES[:2], *EDGES[3:]]


def test_default_target(r_source: Path, fakes: Fakes, tmp_path: Path) -> None:
    """Без `--target` нужно 3000 строк: из `R` — «источник кончился: 5 строк из 3000»."""
    args = argv([r_source], tmp_path / "list.txt.gz", [fakes.words(R[13])], target=None)
    assert refused(args) == "источник кончился: 5 строк из 3000"


@pytest.mark.parametrize("drop", ["--out", "--date"])
def test_required_arguments(
    r_source: Path, fakes: Fakes, tmp_path: Path, capsys: pytest.CaptureFixture[str], drop: str
) -> None:
    """Без `--out` или `--date` — отказ разбора, код 2: дата сборки — только аргументом, часов
    машины в шапке нет."""
    args = argv([r_source], tmp_path / "list.txt.gz", [fakes.words(R[13])])
    at = args.index(drop)
    del args[at : at + 2]
    with pytest.raises(SystemExit) as stop:
        build.main(args)
    assert stop.value.code == 2
    assert f"the following arguments are required: {drop}" in capsys.readouterr().err
    assert left(tmp_path) == ["fakes", "r.txt"]


def test_missing_source(fakes: Fakes, tmp_path: Path) -> None:
    """Нет файла источника — «нет файла источника: <путь>», код 1; файла нет."""
    missing = tmp_path / "absent.txt"
    assert refused(argv([missing], tmp_path / "list.txt.gz", [fakes.words(R[13])])) == (
        f"нет файла источника: {missing}"
    )
    assert left(tmp_path) == ["fakes"]


def test_source_not_utf8(tmp_path: Path, fakes: Fakes) -> None:
    """Строка источника не в UTF-8 — источник и номер строки в нём, код 1; файла нет."""
    first = write_source(tmp_path / "first.txt", [R[1]])
    second = tmp_path / "second.txt"
    second.write_bytes(b"alpha-beta-gamma-1\n\xff\xfe-broken-line-15c\n")
    args = argv([first, second], tmp_path / "list.txt.gz", [fakes.words(R[13])])
    assert refused(args) == "источник second.txt: строка 2 не в UTF-8"
    assert left(tmp_path) == ["fakes", "first.txt", "second.txt"]


def test_carriage_return_inside(r_source: Path, fakes: Fakes, tmp_path: Path) -> None:
    """CR внутри годной строки — отказ: источник и номер строки в нём, код 1; файла нет. Сканеры
    читают пачку с универсальным переводом строки, CR для них — конец строки: после такой строки
    номера у сканера и у сборки разошлись бы, и выброшена была бы не та строка."""
    second = write_source(tmp_path / "cr.txt", ["short", f"carriage{CR}return-15c"])
    args = argv([r_source, second], tmp_path / "list.txt.gz", [fakes.words(R[13])])
    assert refused(args) == "источник cr.txt: строка 2 — перевод каретки (CR) внутри строки"
    assert left(tmp_path) == ["cr.txt", "fakes", "r.txt"]


def test_carriage_return_at_edge(
    tmp_path: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str]
) -> None:
    """CR по краю снимает обрезка пробелов, а строка, которую правила не берут, к сканерам не идёт:
    `R` с концами строк CR LF и короткой строкой с CR внутри первой — итог как из `R`."""
    source = tmp_path / "r-crlf.txt"
    source.write_bytes("".join(f"{line}{CR}\n" for line in (f"ab{CR}cd", *R)).encode())
    done = built(capsys, [source], tmp_path / "list.txt.gz", [fakes.words(R[13])])
    assert done.data == DATA5


@pytest.mark.parametrize(
    ("code", "said", "named"),
    [(2, "", 0), (1, "ERROR: снимок не читается\n", 0), (0, "Location:    {path}:1\n", 1)],
    ids=["code-2", "code-1-without-location", "code-0-with-location"],
)
def test_scanner_answer_out_of_form(
    r_source: Path, fakes: Fakes, tmp_path: Path, code: int, said: str, named: int
) -> None:
    """Сканер ответил не по форме — код 2; код 1 без строк `Location:`; код 0 с ними — отказ с
    командой сканера, кодом и числом названных строк, код 1; файла нет. Настоящий хук без снимка
    отвечает кодом 2 (проба 8)."""
    scanner = fakes.odd(code, said)
    assert refused(argv([r_source], tmp_path / "list.txt.gz", [scanner])) == (
        f"сканер «{scanner}» ответил не по форме: код {code}, названо строк {named}"
    )
    assert left(tmp_path) == ["fakes", "r.txt"]


@pytest.mark.parametrize("case", ["missing", "not-executable", "unclosed-quote"])
def test_scanner_does_not_start(r_source: Path, fakes: Fakes, tmp_path: Path, case: str) -> None:
    """Сканер не запускается — файла команды нет, файл не исполняемый, кавычка не закрыта — отказ
    фразой с командой сканера, код 1, а не исключение `OSError` или `ValueError`; файла нет."""
    plain = fakes.root / "plain.py"
    plain.write_text("print()\n", encoding="utf-8")
    scanner = {
        "missing": shlex.join([str(tmp_path / "no-such-scanner"), "--baseline", "b.txt"]),
        "not-executable": shlex.join([str(plain)]),
        "unclosed-quote": f'"{sys.executable}" -I "{plain}',
    }[case]
    assert refused(argv([r_source], tmp_path / "list.txt.gz", [scanner])) == (
        f"сканер «{scanner}» не запускается"
    )
    assert left(tmp_path) == ["fakes", "r.txt"]


def test_scanner_location_whole_line(
    r_source: Path, fakes: Fakes, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Названная строка — только строка вывода `Location:    <файл>:<номер>` целиком: «Location» не
    с начала строки или с хвостом после номера — не название; код 0 с такими строками — чисто."""
    scanner = fakes.odd(0, "note: Location:    {path}:2\nLocation:    {path}:3 (tail)\n")
    done = built(capsys, [r_source], tmp_path / "list.txt.gz", [scanner])
    assert "сканер убрал: 0" in done.out
    assert done.data == [*DATA5[:4], R[13]]


def test_scanner_path_with_space(
    r_source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Команда сканера делится как в оболочке (`shlex`, decisions): путь подделки с пробелом — в
    кавычках, итог как из `R`."""
    spaced = Fakes(tmp_path / "fakes with space")
    done = built(capsys, [r_source], tmp_path / "list.txt.gz", [spaced.words(R[13])])
    assert done.data == DATA5


def test_sources_in_order(
    tmp_path: Path, r_source: Path, fakes: Fakes, capsys: pytest.CaptureFixture[str]
) -> None:
    """Источники читаются по очереди: годная строка первого — раньше строк `R`; в шапке — каждый
    источник со своим числом прочитанных строк."""
    first = write_source(tmp_path / "first.txt", ["first-source-line", "short"])
    done = built(capsys, [first, r_source], tmp_path / "list.txt.gz", [fakes.words(R[13])], 6)
    assert done.data == ["first-source-line", *DATA5]
    assert done.header[1:3] == [
        "# источник: first.txt — прочитано строк: 2",
        "# источник: r.txt — прочитано строк: 15",
    ]


def test_write_failure_leaves_nothing(
    r_source: Path, fakes: Fakes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Сбой записи на `os.replace` — исключение наружу; ни файла, ни временного файла
    (L82, L261)."""

    def refuse(src: object, dst: object) -> None:
        raise OSError("подмена: диск отказал")

    monkeypatch.setattr(build.os, "replace", refuse)
    with pytest.raises(OSError, match="подмена: диск отказал"):
        build.main(argv([r_source], tmp_path / "list.txt.gz", [fakes.words(R[13])]))
    assert left(tmp_path) == ["fakes", "r.txt"]


def test_entry(r_source: Path, fakes: Fakes, tmp_path: Path) -> None:
    """Вход `python -m` подпроцессом (L123): из `R` — код 0 и строка итога; без `--scanner` —
    код 1, во всём выводе — только фраза, без `Traceback`; файла нет."""
    out = tmp_path / "list.txt.gz"
    done = entry(argv([r_source], out, [fakes.words(R[13])]))
    assert (done.returncode, done.stdout, done.stderr) == (
        0,
        f"строк: 5; сканер убрал: 1; файл: {out}\n",
        "",
    )
    stop = entry(argv([r_source], tmp_path / "other.txt.gz", []))
    assert (stop.returncode, stop.stdout, stop.stderr) == (1, "", "нужен путь к сканеру\n")
    assert not (tmp_path / "other.txt.gz").exists()


def test_imports_without_config() -> None:
    """Сборка и загрузка списка `config` не импортируют (L30, L186) — по модулям процесса, а не
    по тексту модуля (L267)."""
    code = (
        "import sys\n"
        "import ai_geo_audit.access.password_list, ai_geo_audit.access.password_list_build\n"
        "print(*sorted(m for m in sys.modules if m.startswith('ai_geo_audit')))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": os.environ.get("PYTHONPATH", str(SRC)),
        },
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert done.stdout.split() == [
        "ai_geo_audit",
        "ai_geo_audit.access",
        "ai_geo_audit.access.password_list",
        "ai_geo_audit.access.password_list_build",
        "ai_geo_audit.access.password_list_rules",
    ], done.stderr
