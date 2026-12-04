"""Скрипт выката AI GEO Audit на общий сервер (Ч1.6а).

Запуск — `python3 -I deploy/deploy.py <команда>` от root; только стандартная библиотека. Внешние
команды — одним исполнителем, значения — окружением процесса; на диск — одной функцией файлов под
своими корнями; ход — сначала в журнал `.deploy/`; в выводе и журнале нет секретов, адресов,
портов, домена и имён соседа (A183, A186).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
import pwd
import re
import secrets
import shlex
import signal
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, TextIO
from urllib.parse import unquote, urlsplit

PROJECT = "ai-geo-audit"
PROJECT_LABEL = "com.docker.compose.project"
PLACEHOLDER = "CHANGE_ME"
TIMEOUT = 30.0
PROBE_TIMEOUT = 5.0
#: PATH дочерних процессов: окружение оператора командам не передаётся.
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
LAST_LINES = 60
NAME_RE = re.compile(r"[A-Z][A-Z0-9_]*")
LABEL_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")
ID_RE = re.compile(r"[0-9a-f]{64}")
NO_SUCH_RE = re.compile(r"No such (container|object)")
PS_ALL = ("docker", "ps", "--all", "--quiet", "--no-trunc")
#: Только поля снимка и проверки — окружений контейнеров соседа скрипт не получает. Узлы целиком
#: через `json`: docker 29 исполняет шаблон над картой, и `{{if .State.Health}}` без проверки
#: здоровья падает.
INSPECT_FORMAT = (
    '{"id":{{json .Id}},"name":{{json .Name}},"labels":{{json .Config.Labels}},'
    '"state":{{json .State}},"restarts":{{json .RestartCount}},'
    '"memory":{{json .HostConfig.Memory}},"ports":{{json .HostConfig.PortBindings}},'
    '"image":{{json .Config.Image}}}'
)
INSPECT = ("docker", "container", "inspect", "--format", INSPECT_FORMAT)
SNAPSHOT_FIELDS = ("Id", "StartedAt", "RestartCount", "здоровье")
#: Блок «сервер» `.env.example` (A182): строки `# ИМЯ=…` под строкой `## <пометка>` — кто задаёт.
BY_SCRIPT, BY_OWNER, BY_DEPLOY = "создаёт скрипт", "задаёт владелец", "пишет выкат"
MARK_RE = re.compile(f"## ({BY_SCRIPT}|{BY_OWNER}|{BY_DEPLOY})")
SAMPLE_RE = re.compile(r"# ([A-Z][A-Z0-9_]*)=(.*)")
#: «Создаёт скрипт»: пароли — 48 знаков hex, секрет подписи — 64, путь мастер-ключа — свой корень;
#: адрес — строка образца с паролем своей пары вместо заглушки.
PASSWORDS = ("DB_PASSWORD", "POSTGRES_MIGRATE_PASSWORD", "POSTGRES_APP_PASSWORD", "REDIS_PASSWORD")
SIGNING = "JWT_SECRET"
KEY_PATH = "KEYS_MASTER_KEY_HOST_FILE"
PAIRS = {
    "MIGRATE_DATABASE_URL": "POSTGRES_MIGRATE_PASSWORD",
    "API_DATABASE_URL": "POSTGRES_APP_PASSWORD",
    "API_REDIS_URL": "REDIS_PASSWORD",
}
#: Владелец мастер-ключа — пользователь процесса api в образе.
API_UID = 10001


class RefusedError(Exception):
    """Отказ словами: причина и что делать; в тексте только имена и числа, без значений."""

    reported = False


class TimedOutError(RefusedError):
    """Команда не уложилась в предел времени — свой вид: скачивание образа зовёт это «реестр не
    ответил» (A187, строка 4)."""


class LeftoverError(RefusedError):
    """Шаг оставил след на машине — «стек и файл сервера не тронуты» сказать нельзя (решение
    ведущей 2026-11-30); `container` — свой разовый контейнер, если след — он."""

    def __init__(self, text: str, container: str = "") -> None:
        super().__init__(text)
        self.container = container


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Paths:
    """Свои корни на сервере; тесты подставляют временный каталог. `neighbors` — не свой корень:
    там проекты соседа, его файлы compose `deploy.py check` читает на глубине 2."""

    service: Path = Path("/srv/ai-geo-audit")
    backups: Path = Path("/srv/ai-geo-audit-backups")
    etc: Path = Path("/etc/ai-geo-audit")
    neighbors: Path = Path("/srv")

    @property
    def roots(self) -> tuple[Path, ...]:
        return (self.service, self.backups, self.etc)

    @property
    def env_file(self) -> Path:
        return self.service / ".env"

    @property
    def deploy_dir(self) -> Path:
        return self.service / ".deploy"

    @property
    def neighbor(self) -> Path:
        """Снимок выката соседа (A545) — под игнором, как весь `.deploy/` (A183)."""
        return self.deploy_dir / "neighbor.json"

    @property
    def history(self) -> Path:
        """История выкатов — в корне копий: переживает новый клон (A420)."""
        return self.backups / "history.jsonl"

    @property
    def sample(self) -> Path:
        return self.service / ".env.example"

    @property
    def master_key(self) -> Path:
        return self.etc / "master.key"

    @property
    def incoming(self) -> Path:
        return self.etc / "incoming"


class Result(NamedTuple):
    code: int
    out: str
    err: str


class Runner:
    """Единственный исполнитель внешних команд: предел времени, stdin — пустой или данные шага
    (не терминал оператора), своя сессия — по пределу гаснет вся группа; значения — только
    окружением (`env`) или данными stdin, аргументы видны всем. Окружение оператора командам не
    передаётся: HOME — из учётной записи пользователя процесса, иначе docker под root читал бы
    настройки и плагины из чужого `$HOME/.docker`. Вывод — строкой или, двоичный (копия базы),
    потоком в дескриптор файла от `Files.stream`: строка его перекодировала бы. Вход — и
    дескриптор своего файла от `Files.reader`: копия читается целиком."""

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float = TIMEOUT,
        env: Mapping[str, str] | None = None,
        stdin: bytes | int | None = None,
        stdout: int | None = None,
    ) -> Result:
        what = " ".join(argv[:2])
        home = pwd.getpwuid(os.geteuid()).pw_dir
        child = {"PATH": SAFE_PATH, "LC_ALL": "C.UTF-8", "HOME": home}
        data = stdin if isinstance(stdin, bytes) else None
        feed = subprocess.PIPE if data is not None else subprocess.DEVNULL
        if isinstance(stdin, int):  # дескриптор своего файла: копия читается целиком
            feed = stdin
        try:
            proc = subprocess.Popen(  # noqa: S603 — список без шелла, значения окружением (A183)
                list(argv),
                stdin=feed,
                stdout=subprocess.PIPE if stdout is None else stdout,
                stderr=subprocess.PIPE,
                env=child | dict(env or {}),
                start_new_session=True,
            )
        except OSError as exc:
            raise RefusedError(f"{what}: не запустилась ({exc.strerror})") from None
        try:
            out, err = proc.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.communicate(timeout=5)
            raise TimedOutError(f"{what}: не уложилась в {timeout:g} с — повторить позже") from None
        said = (out or b"").decode(errors="replace")
        return Result(proc.returncode, said, err.decode(errors="replace"))


class Files:
    """Единственный путь к своим файлам — запись, чтение и обход только под своими корнями и не
    по ссылке. Запись — временным файлом, сразу 600, и переименованием: обрыв прежний файл не
    портит. Операции видны тесту (`ops`)."""

    def __init__(self, roots: Sequence[Path]) -> None:
        self.roots = tuple(Path(os.path.abspath(root)) for root in roots)
        self.ops: list[tuple[str, ...]] = []

    def own(self, path: Path, *, root_itself: bool = False) -> Path:
        """Путь под своим корнем и по написанию, и по настоящему каталогу; ни корень, ни сам путь
        — не ссылка. Иначе отказ: за ссылкой может быть чужое."""
        full = Path(os.path.abspath(path))
        for root in self.roots:
            if full.is_relative_to(root) and (full != root or root_itself):
                if root.is_symlink() or full.is_symlink():
                    link = root if root.is_symlink() else full
                    raise RefusedError(f"{link} — ссылка: скрипт по ссылкам не ходит")
                parent = os.path.realpath(full if full == root else full.parent)
                if Path(parent).is_relative_to(os.path.realpath(root)):
                    return full
        raise RefusedError("путь вне своих корней: " + ", ".join(map(str, self.roots)))

    def write(self, path: Path, data: bytes, *, mode: int = 0o600) -> None:
        target = self.own(path)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(data)
                os.fsync(out.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, target)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise
        self.ops.append(("write", str(target)))

    def _open(self, target: Path, flags: int) -> int:
        """Свой обычный файл, без ссылки и без ожидания: канал не ждёт второго конца, каталог и
        устройство не открываются — не обычный файл: отказ сразу."""
        try:
            fd = os.open(target, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError as exc:
            if exc.errno not in (errno.ENXIO, errno.EISDIR, errno.ELOOP):
                raise
            raise RefusedError(f"{target.name} — не обычный файл") from None
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise RefusedError(f"{target.name} — не обычный файл")
        os.set_blocking(fd, True)
        return fd

    @contextlib.contextmanager
    def stream(self, path: Path) -> Iterator[int]:
        """Новый свой файл, сразу 600, — дескриптор для вывода команды потоком; файл уже есть —
        отказ ОС; после — fsync и закрытие."""
        target = self.own(path)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        self.ops.append(("stream", str(target)))
        try:
            yield fd
            os.fsync(fd)
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def reader(self, path: Path) -> Iterator[int]:
        """Свой обычный файл на чтение, не по ссылке, — дескриптор для входа команды."""
        fd = self._open(self.own(path), os.O_RDONLY)
        try:
            yield fd
        finally:
            os.close(fd)

    def read_bytes(self, path: Path) -> bytes:
        """Свой обычный файл целиком байтами, не по ссылке, — вход команды байт в байт."""
        chunks: list[bytes] = []
        with self.reader(path) as fd:
            while chunk := os.read(fd, 1 << 16):
                chunks.append(chunk)
        return b"".join(chunks)

    def head(self, path: Path, size: int) -> bytes:
        """Начало своего файла байтами, не по ссылке."""
        fd = self._open(self.own(path), os.O_RDONLY)
        try:
            return os.read(fd, size)
        finally:
            os.close(fd)

    def remove_dir(self, path: Path) -> None:
        """Свой каталог целиком — файлы в нём и он сам, не по ссылке; вложенный каталог — отказ
        до снятия чего-либо: у своих каталогов копий его нет."""
        target = self.own(path)
        names = self.names(target)
        for name in names:
            if stat.S_ISDIR(os.lstat(target / name).st_mode):
                raise RefusedError(f"{target.name}: внутри каталог {name} — разобрать руками")
        for name in names:
            os.unlink(target / name)
        os.rmdir(target)
        self.ops.append(("remove_dir", str(target)))

    def append(self, path: Path, text: str) -> None:
        target = self.own(path)
        fd = self._open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        with os.fdopen(fd, "a", encoding="utf-8") as out:
            out.write(text)
        self.ops.append(("append", str(target)))

    def mkdir(self, path: Path, *, mode: int = 0o700) -> None:
        """Свой каталог; права — через дескриптор самого каталога, не по ссылке."""
        target = self.own(path, root_itself=True)
        if not os.path.lexists(target):
            os.mkdir(target, mode)
            self.ops.append(("mkdir", str(target)))
        try:
            fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except NotADirectoryError:
            raise RefusedError(f"{target} — не каталог") from None
        try:
            os.fchmod(fd, mode)
        finally:
            os.close(fd)

    def read(self, path: Path) -> tuple[str, os.stat_result]:
        """Свой файл целиком, не по ссылке, — с правами и владельцем того же открытого файла. UTF-8
        строго и без перевода строк: байты не UTF-8 — `UnicodeDecodeError`, а не замена, `\r\n`
        остаётся — запись строк файла сервера держит прочие строки побайтно."""
        fd = self._open(self.own(path), os.O_RDONLY)
        info = os.fstat(fd)
        with os.fdopen(fd, encoding="utf-8", newline="") as source:
            return source.read(), info

    def names(self, path: Path) -> list[str]:
        """Имена в своём каталоге, не по ссылке; каталога нет — пусто, не каталог — отказ."""
        try:
            return sorted(os.listdir(self.own(path, root_itself=True)))
        except FileNotFoundError:
            return []
        except NotADirectoryError:
            raise RefusedError(f"{path.name} — не каталог") from None

    def remove(self, path: Path) -> None:
        target = self.own(path)
        os.unlink(target)
        self.ops.append(("remove", str(target)))

    def exists(self, path: Path) -> bool:
        """Есть ли свой путь — и ссылка считается."""
        return os.path.lexists(self.own(path))

    def chown(self, path: Path, uid: int) -> None:
        """Владелец своего файла — не по ссылке."""
        target = self.own(path)
        os.chown(target, uid, -1, follow_symlinks=False)
        self.ops.append(("chown", str(target)))

    def rename(self, source: Path, target: Path) -> None:
        src, dst = self.own(source), self.own(target)
        os.replace(src, dst)
        self.ops.append(("rename", str(src), str(dst)))

    def lock(self, path: Path) -> tuple[int, str]:
        """Замок одного запуска: flock на время команды и метка «процесс и время». Занят — отказ
        сразу; метка без замка — от мёртвого процесса, она возвращается как устаревшая."""
        target = self.own(path)
        fd = self._open(target, os.O_RDWR | os.O_CREAT)
        mark = os.pread(fd, 200, 0).decode(errors="replace").strip()
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise RefusedError(
                f"идёт выкат: {describe(mark)} — дождаться конца; ход — last"
            ) from None
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()} {utc_stamp()}\n".encode(), 0)
        self.ops.append(("lock", str(target)))
        return fd, mark

    def unlock(self, fd: int) -> None:
        os.ftruncate(fd, 0)
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    def lock_state(self, path: Path) -> str:
        """Идёт ли выкат — по своему замку, не трогая метку."""
        try:
            fd = self._open(self.own(path), os.O_RDONLY)
        except FileNotFoundError:
            return "выката нет"
        try:
            mark = os.pread(fd, 200, 0).decode(errors="replace").strip()
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return f"идёт выкат: {describe(mark)}"
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
        return f"устаревшая метка: {describe(mark)} — процесс не живёт" if mark else "выката нет"


def describe(mark: str) -> str:
    pid, _, since = mark.partition(" ")
    return f"процесс {pid} с {since}" if pid.isdigit() and since else "метка без процесса"


class Report:
    """Строка хода — сначала в журнал, потом в терминал, если он ещё есть."""

    def __init__(self, files: Files, log: Path, out: TextIO) -> None:
        self.files, self.log, self.out = files, log, out

    def line(self, text: str) -> None:
        row = f"{utc_stamp()} {text}\n"
        self.files.append(self.log, row)
        with contextlib.suppress(OSError, ValueError):  # обрыв связи шаг не роняет
            self.out.write(row)
            self.out.flush()


def http_code(url: str, timeout: float = PROBE_TIMEOUT) -> int:
    """Код ответа адреса на петле, без перенаправлений; нет ответа — 0."""
    parts = urlsplit(url)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    conn = http.client.HTTPConnection(parts.hostname or "", parts.port or 80, timeout=timeout)
    try:
        conn.request("GET", target)
        return conn.getresponse().status
    except (OSError, http.client.HTTPException):
        return 0
    finally:
        conn.close()


def free_space(path: Path) -> int:
    """Место для записи (`f_bavail`), байт; пути ещё нет — корень копий до первой копии — у
    ближайшего каталога выше."""
    where = next(place for place in (path, *path.parents) if place.is_dir())
    info = os.statvfs(where)
    return info.f_bavail * info.f_frsize


#: Сокет, которым journald принимает записи: драйвер журналов боевого наложения (A543).
JOURNAL_SOCKET = Path("/run/systemd/journal/socket")


def journal_socket(path: Path = JOURNAL_SOCKET) -> bool:
    """Сокет journald есть — только `stat`: путь не свой, `Files` его не читает; нет пути или
    он не сокет — нет."""
    try:
        return stat.S_ISSOCK(os.stat(path).st_mode)
    except OSError:
        return False


@dataclass
class Context:
    """С чем работает команда; тесты подставляют корни, исполнителя, пробу, вывод и место."""

    paths: Paths = field(default_factory=Paths)
    runner: Runner = field(default_factory=Runner)
    probe: Callable[[str], int] = http_code
    out: TextIO = field(default_factory=lambda: sys.stdout)
    owner: int = 0  # владелец файлов сервера — root; в тестах — пользователь прогона
    key_owner: int = API_UID  # владелец мастер-ключа; в тестах — пользователь прогона
    space: Callable[[Path], int] = free_space
    journal: Callable[[], bool] = journal_socket
    files: Files = field(init=False)

    def __post_init__(self) -> None:
        self.files = Files(self.paths.roots)


@contextlib.contextmanager
def session(ctx: Context, command: str) -> Iterator[Report]:
    """Запуск команды: журнал хода, замок, первая и последняя строки; отказ — тоже в журнал."""
    if not ctx.paths.service.is_dir():
        raise RefusedError(f"нет каталога {ctx.paths.service} — сначала git clone по памятке")
    ctx.files.mkdir(ctx.paths.deploy_dir)
    log = ctx.paths.deploy_dir / f"{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}-{command}.log"
    rep = Report(ctx.files, log, ctx.out)
    rep.line(f"{command}: начало")
    fd = -1
    try:
        fd, stale = ctx.files.lock(ctx.paths.deploy_dir / "lock")
        if stale:
            rep.line(f"устаревшая метка: {describe(stale)} — процесс не живёт, метка снята")
        yield rep
    except RefusedError as exc:
        rep.line(f"итог: отказ — {exc}")
        exc.reported = True
        raise
    except Exception as exc:
        rep.line(f"итог: сбой скрипта — {type(exc).__name__}")  # текст ошибки может нести значение
        raise
    else:
        rep.line("итог: ок")
    finally:
        if fd >= 0:
            ctx.files.unlock(fd)


class EnvFile(NamedTuple):
    """Файл окружения сервера, прочитанный без исполнения."""

    values: dict[str, str]
    mode: int
    uid: int


def parse_env(text: str, what: str) -> dict[str, str]:
    """Строки «ИМЯ=значение»; пустые и `#` — мимо; ничего не подставляется и не исполняется."""
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if not sep or not NAME_RE.fullmatch(name):
            raise RefusedError(f"{what}, строка {number}: не «ИМЯ=значение»")
        if name in values:
            raise RefusedError(f"{what}: имя {name} дважды")
        values[name] = value
    return values


#: Файл сервера не в UTF-8 — отказ до записи: замена битых байтов переписала бы прочие строки.
NOT_UTF8 = "файл окружения не в UTF-8 — поправить руками"


def read_env(files: Files, path: Path) -> EnvFile:
    """Файл окружения сервера с правами и владельцем; нет файла — отказ «сначала env-init»."""
    try:
        text, info = files.read(path)
    except FileNotFoundError:
        raise RefusedError("файла окружения нет — сначала env-init") from None
    except UnicodeDecodeError:
        raise RefusedError(NOT_UTF8) from None
    return EnvFile(parse_env(text, "файл окружения"), stat.S_IMODE(info.st_mode), info.st_uid)


def env_problems(env: EnvFile, *, owner: int, may_be_empty: frozenset[str]) -> list[str]:
    """Права, владелец, заглушки и пустые значения — словами, без значений."""
    problems = ["права файла окружения шире 600 — chmod 600"] if env.mode & 0o077 else []
    problems += ["владелец файла окружения не root — chown root"] if env.uid != owner else []
    for name, value in env.values.items():
        if value == PLACEHOLDER:
            problems.append(f"{name}: заглушка {PLACEHOLDER}")
        elif not value and name not in may_be_empty:
            problems.append(f"{name}: пусто")
    return problems


def site_name(domain: str) -> str:
    """Имя сайта — `ai-geo-audit.<SITE_DOMAIN>`; негодное — отказ словами без значения (A184)."""
    if not domain:
        raise RefusedError("SITE_DOMAIN: пусто — задаёт владелец, put-secret")
    if "*" in domain:
        raise RefusedError("SITE_DOMAIN: звёздочка не допускается — нужен один домен, без маски")
    if domain.endswith("."):
        raise RefusedError("SITE_DOMAIN: точка в конце не допускается")
    if re.search(r"[/\s]", domain):
        raise RefusedError("SITE_DOMAIN: «/» и пробелы не допускаются — только имя домена")
    name = f"{PROJECT}.{domain}".lower()
    if len(name) > 253:
        raise RefusedError("имя сайта длиннее 253 знаков")
    if any(len(label) > 63 for label in name.split(".")):
        raise RefusedError("метка имени сайта длиннее 63 знаков")
    if not all(LABEL_RE.fullmatch(label) for label in name.split(".")):
        raise RefusedError("SITE_DOMAIN: метки — только латинские буквы, цифры и дефис")
    return name


def server_env(ctx: Context, *, may_be_empty: frozenset[str] = frozenset()) -> EnvFile:
    """Файл сервера и имя сайта — до любой внешней команды (A184, A185)."""
    env = read_env(ctx.files, ctx.paths.env_file)
    problems = env_problems(env, owner=ctx.owner, may_be_empty=may_be_empty)
    if problems:
        raise RefusedError("файл окружения: " + "; ".join(problems))
    site_name(env.values.get("SITE_DOMAIN", ""))
    return env


class Container(NamedTuple):
    """Контейнер по `docker container inspect`: только поля снимка и проверки."""

    id: str
    name: str
    project: str
    started: str
    restarts: int
    health: str
    memory: int
    ports: dict[str, object]
    running: bool
    image: str


def parse_container(line: str) -> Container:
    raw = json.loads(line)
    state = raw["state"]
    return Container(
        raw["id"],
        raw["name"].lstrip("/"),
        (raw["labels"] or {}).get(PROJECT_LABEL, ""),
        state["StartedAt"],
        int(raw["restarts"]),
        # Без проверки здоровья — состояние: упавший контейнер виден и так.
        (state.get("Health") or {}).get("Status") or state["Status"],
        int(raw["memory"] or 0),
        raw["ports"] or {},
        bool(state["Running"]),
        str(raw["image"]),
    )


def containers(runner: Runner) -> list[Container]:
    """Все контейнеры машины, и остановленные: `docker ps`, затем `docker container inspect`."""
    listing = runner.run(PS_ALL)
    if listing.code:
        raise RefusedError(f"docker ps: код {listing.code} — запустить руками и прочесть ошибку")
    ids = listing.out.split()
    if not all(ID_RE.fullmatch(i) for i in ids):
        raise RefusedError("ответ docker ps не разобран — сверить версию docker с записями тестов")
    if not ids:
        return []
    found = runner.run((*INSPECT, *ids))
    errors = [line for line in found.err.splitlines() if line.strip()]
    # Контейнер, удалённый между двумя командами, — «пропал», а не сбой снимка.
    if found.code and not (errors and all(NO_SUCH_RE.search(e) for e in errors)):
        raise RefusedError(f"docker container inspect: код {found.code} — запустить руками")
    try:
        return [parse_container(line) for line in found.out.splitlines() if line.strip()]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise RefusedError(
            "ответ docker container inspect не разобран — сверить версию docker с записями тестов"
        ) from None


def health_urls(raw: str) -> list[str]:
    """Адреса проверки соседа: только http на петле и без учётных данных, иначе отказ — до любого
    запроса; кривая запись адреса — тот же отказ, а не сбой разбора."""
    urls = [url.strip() for url in raw.split(",") if url.strip()]
    for number, url in enumerate(urls, 1):
        try:
            parts = urlsplit(url)
            good = (
                parts.scheme == "http"
                and ipaddress.ip_address(parts.hostname or "").is_loopback
                # Любая часть учётных данных — `@` в адресе: и пустое имя (`:p@`, `@`, `:@`).
                and parts.username is None
                and parts.port != 0
            )
        except ValueError:  # запись адреса, порта или IP не разбирается
            good = False
        if not good:
            raise RefusedError(
                f"NEIGHBOR_HEALTH_URLS: адрес № {number} не на петле — нужен "
                "http://127.0.0.1:<порт>/<путь>"
            )
    return urls


class Snapshot(NamedTuple):
    """Снимок соседа: контейнеры не нашего проекта по sha256 имени — имён в снимке нет — и коды
    адресов проверки."""

    seen: dict[str, tuple[str, str, int, str]]
    codes: tuple[int, ...]


def neighbor_snapshot(ctx: Context, raw_urls: str) -> Snapshot:
    """Снимок соседа (A186): адреса судятся до любого запроса; свой стек не входит."""
    urls = health_urls(raw_urls)
    seen = {
        hashlib.sha256(c.name.encode()).hexdigest()[:16]: (c.id, c.started, c.restarts, c.health)
        for c in containers(ctx.runner)
        if c.project != PROJECT
    }
    return Snapshot(seen, tuple(ctx.probe(url) for url in urls))


class Comparison(NamedTuple):
    line: str
    red: bool


def compare(before: Snapshot, after: Snapshot) -> Comparison:
    """Снимки до и после — числами, без имён (A186): расхождение у общих и смена кодов — красное,
    пропавшие и новые — строкой."""
    common = before.seen.keys() & after.seen.keys()
    changed = [sum(before.seen[k][i] != after.seen[k][i] for k in common) for i in range(4)]
    restarted = sum(before.seen[k][:3] != after.seen[k][:3] for k in common)
    codes = sum(a != b for a, b in zip(before.codes, after.codes, strict=False))
    codes += abs(len(before.codes) - len(after.codes))
    gone, new = (
        len(before.seen.keys() - after.seen.keys()),
        len(after.seen.keys() - before.seen.keys()),
    )
    red = [f"{name} {n}" for name, n in zip(SNAPSHOT_FIELDS, changed, strict=True) if n]
    red += [f"коды адресов {codes}"] if codes else []
    line = (
        f"снимок соседа: общих {len(common)}, перезапусков {restarted}, "
        f"{f'кодов изменилось {codes}' if codes else 'коды прежние'}; пропало {gone}, новых {new}"
    )
    return Comparison(line + (" — красное: " + ", ".join(red) if red else ""), bool(red))


def cmd_last(ctx: Context, _args: argparse.Namespace) -> int:
    """Последний журнал хода и идёт ли выкат — функцией файлов; журнала не пишет, замка не
    берёт."""
    logs = [name for name in ctx.files.names(ctx.paths.deploy_dir) if name.endswith(".log")]
    if logs:
        lines = ctx.files.read(ctx.paths.deploy_dir / logs[-1])[0].splitlines()
        shown = lines[-LAST_LINES:]
        print(f"журнал {logs[-1]}: строк {len(lines)}, показано {len(shown)}", file=ctx.out)
        print(*shown, sep="\n", file=ctx.out)
    else:
        print("журналов хода нет", file=ctx.out)
    print(ctx.files.lock_state(ctx.paths.deploy_dir / "lock"), file=ctx.out)
    return 0


def server_block(files: Files, paths: Paths) -> dict[str, tuple[str, str]]:
    """Блок «сервер» образца клона: имя → пометка и значение образца (A182)."""
    try:
        text = files.read(paths.sample)[0]
    except FileNotFoundError:
        raise RefusedError("образца .env.example нет — нужен клон репозитория") from None
    block: dict[str, tuple[str, str]] = {}
    mark = None
    for line in text.splitlines():
        if found := MARK_RE.fullmatch(line):
            mark = found[1]
        elif mark and (pair := SAMPLE_RE.fullmatch(line)):
            block[pair[1]] = (mark, pair[2])
        elif mark and not line.startswith("#"):
            mark = None
    if not block:
        raise RefusedError("в образце нет блока «сервер» — сверить клон с репозиторием")
    return block


def marked(block: Mapping[str, tuple[str, str]], mark: str) -> list[str]:
    return [name for name, (have, _) in block.items() if have == mark]


def env_values(block: Mapping[str, tuple[str, str]], paths: Paths) -> dict[str, str]:
    """Значения файла сервера по пометкам: «создаёт скрипт» — случайные и адреса с паролем своей
    пары; «задаёт владелец» — заглушка; «пишет выкат» — пусто (A182)."""
    made: dict[str, str] = {}
    for name in marked(block, BY_SCRIPT):
        if name in PASSWORDS:
            made[name] = secrets.token_hex(24)
        elif name == SIGNING:
            made[name] = secrets.token_hex(32)
        elif name == KEY_PATH:
            made[name] = str(paths.master_key)
        elif name not in PAIRS:
            raise RefusedError(f"{name}: «{BY_SCRIPT}», а скрипт не знает, как его сделать")
    for name, password in PAIRS.items():
        mark, template = block.get(name, ("", ""))
        if mark != BY_SCRIPT or password not in made or PLACEHOLDER not in template:
            raise RefusedError(f"{name}: в образце нет адреса с заглушкой пароля {password}")
        made[name] = template.replace(PLACEHOLDER, made[password])
    fixed = {BY_OWNER: PLACEHOLDER, BY_DEPLOY: ""}
    return {name: made.get(name, fixed.get(mark, "")) for name, (mark, _) in block.items()}


def cmd_env_init(ctx: Context, _args: argparse.Namespace) -> int:
    """Файл окружения сервера, мастер-ключ и каталог входящих (A182). Второй запуск — отказ: база
    помнит пароли первого, новый секрет подписи гасит все пропуска."""
    with session(ctx, "env-init") as rep:
        paths = ctx.paths
        if ctx.files.exists(paths.env_file):
            raise RefusedError("файл окружения уже есть — значения не пересоздаются")
        if ctx.files.exists(paths.master_key):
            raise RefusedError(
                "мастер-ключ уже есть, файла окружения нет — значения не пересоздаются: ключами "
                "сервисов в базе владеет этот ключ; разобрать по памятке"
            )
        block = server_block(ctx.files, paths)
        values = env_values(block, paths)
        ctx.files.mkdir(paths.etc)
        ctx.files.mkdir(paths.incoming)
        ctx.files.write(paths.master_key, f"{secrets.token_hex(32)}\n".encode(), mode=0o400)
        ctx.files.chown(paths.master_key, ctx.key_owner)
        ctx.files.write(paths.env_file, "".join(f"{k}={v}\n" for k, v in values.items()).encode())
        rep.line(f"создано: {len(marked(block, BY_SCRIPT))}; мастер-ключ и каталог входящих есть")
        rep.line(f"{BY_OWNER} — put-secret: {', '.join(marked(block, BY_OWNER))}")
        rep.line(f"{BY_DEPLOY}: {', '.join(marked(block, BY_DEPLOY))}")
    return 0


def replaced(text: str, given: Mapping[str, str]) -> str:
    """Файл сервера, где у строк с этими именами — новые значения и прежний конец строки (`\r\n`
    остаётся); прочие строки — побайтно."""
    rows = text.splitlines(keepends=True)
    return "".join(
        f"{n}={given[n]}{line_end(row)}" if (n := row.partition("=")[0]) in given else row
        for row in rows
    )


def line_end(row: str) -> str:
    """Конец строки, как в файле: `\n`, `\r\n` — или ничего у последней строки без него."""
    return row[len(row.rstrip("\r\n")) :]


def cmd_put_secret(ctx: Context, args: argparse.Namespace) -> int:
    """Секреты владельца файлом (A182): только имена «задаёт владелец», замена своих строк файла
    сервера, права 600, входящий удаляется. Отказ — ни файл сервера, ни входящий не тронуты."""
    with session(ctx, "put-secret") as rep:
        source = Path(os.path.abspath(args.file))
        if source.parent != ctx.paths.incoming:
            raise RefusedError("входящий файл — только из каталога входящих")
        try:
            text, info = ctx.files.read(source)
        except FileNotFoundError:
            raise RefusedError("входящего файла нет — положить его в каталог входящих") from None
        except UnicodeDecodeError:
            raise RefusedError("входящий файл не в UTF-8 — сохранить в UTF-8 и снова") from None
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise RefusedError("права входящего файла шире 600 — chmod 600 и снова")
        given = parse_env(text, "входящий файл")
        owner = marked(server_block(ctx.files, ctx.paths), BY_OWNER)
        if foreign := [name for name in given if name not in owner]:
            raise RefusedError(f"{', '.join(foreign)} — не «{BY_OWNER}»: put-secret их не вносит")
        if not given:
            raise RefusedError("входящий файл пуст — нечего вносить")
        try:
            current = ctx.files.read(ctx.paths.env_file)[0]
        except FileNotFoundError:
            raise RefusedError("файла окружения нет — сначала env-init") from None
        except UnicodeDecodeError:
            raise RefusedError(NOT_UTF8) from None
        if missing := [name for name in given if name not in parse_env(current, "файл окружения")]:
            raise RefusedError(f"в файле окружения нет имён: {', '.join(missing)} — env-init")
        ctx.files.write(ctx.paths.env_file, replaced(current, given).encode())
        ctx.files.remove(source)
        rep.line(f"внесено: {len(given)} — {', '.join(given)}")
    return 0


#: `deploy.py check` (A185): памяти после наших пределов — не меньше 10 ГБ (8 соседу и 2 запаса),
#: места — 20 ГБ (срез 0); образы — по дайджесту (A181, третья строка).
GB, MEMORY_FLOOR, DISK_FLOOR = 1 << 30, 10, 20
IMAGES = ("BACKEND_IMAGE", "WEB_IMAGE")
#: Сервис образа: файл версии копии — образы живых api и web.
SERVICES = dict(zip(IMAGES, ("api", "web"), strict=True))
IMAGE_RE = re.compile(r"[a-z0-9][a-z0-9._/:-]*@sha256:[0-9a-f]{64}")
#: Метка репетиции — `docker tag` образа прогона `<путь>:<SHA>` (проба 1 6в-2а): только при
#: `--rehearsal` на машине джобы CI (расхождение 10).
REHEARSAL_RE = re.compile(r"[a-z0-9][a-z0-9._/:-]*:[0-9a-f]{40}")
PORT_RE, LIMIT_RE = re.compile(r"[0-9]{1,5}"), re.compile(r"([0-9]+)([kmg]?)b?")
#: Переменная compose: `${VAR}`, `${VAR:-умолчание}`, `${VAR-умолчание}`, `${VAR:?…}`, `$VAR`.
VARIABLE_RE = re.compile(r"\$\{(\w+)(?:(:?-)([^}]*)|[^}]*)\}|\$(\w+)")
KEY_RE = re.compile(r"([a-z_]+):\s*(.*)")
ROUTE_TYPES = frozenset({"unreachable", "prohibit", "blackhole", "throw"})
NETWORK_FORMAT = (
    '{"id":{{json .Id}},"name":{{json .Name}},"labels":{{json .Labels}},'
    '"ipam":{{json .IPAM.Config}}}'
)
VOLUME_FORMAT = '{"name":{{json .Name}},"project":{{json (.Label "com.docker.compose.project")}}}'
#: Строки портов и подсетей файлов compose соседа — разбор блока 12 разведки, строже (decisions):
#: значение `ports:` строкой; строки блока `ports:` и `ports: !override` — глубже его отступа и
#: пункты `-` на нём; `subnet`, `ip_range`, `gateway`; комментарии мимо; вывод — «путь: строка».
NEIGHBOR_AWK = (
    "FNR == 1 { p = 0 } /^[[:space:]]*#/ { next } "
    "/^[[:space:]]*ports:[[:space:]]*(!override[[:space:]]*)?(#.*)?$/ "
    "{ p = 1; match($0, /^[[:space:]]*/); ind = RLENGTH; next } "
    '/^[[:space:]]*ports:[[:space:]]*[^[:space:]#]/ { print FILENAME ": " $0; next } '
    "p && /^[[:space:]]*$/ { next } p { match($0, /^[[:space:]]*/); "
    "if (RLENGTH < ind || (RLENGTH == ind && $0 !~ /^[[:space:]]*-/)) p = 0; "
    'else { print FILENAME ": " $0; next } } '
    '/(subnet|ip_range|gateway):/ { print FILENAME ": " $0 }'
)
type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
#: Строка `deploy.py check` — тема, текст, отказ ли; сеть докера — имя, проект compose, подсети;
#: объявленное соседом — порты хоста, подсети и что «сверить»; пределы памяти — по сервису.
type Line = tuple[str, str, bool]
type Network = tuple[str, str, list[IPNetwork]]
type Declared = tuple[set[int], list[IPNetwork], dict[str, list[str]]]
type Limits = dict[str, int | None]
type Env = Mapping[str, str]


def verdict(topic: str, reasons: Sequence[str], fine: str = "ок") -> Line:
    """«Ок» или названное исключение; есть причины — отказ с ними."""
    return (topic, "отказ — " + "; ".join(reasons), True) if reasons else (topic, fine, False)


def image_fits(ref: str, rehearsal: bool) -> bool:
    """Строка образа «пишет выкат» — по дайджесту; метка — только на репетиции (расхождение 10)."""
    return bool(IMAGE_RE.fullmatch(ref) or (rehearsal and REHEARSAL_RE.fullmatch(ref)))


def file_verdicts(ctx: Context, env: EnvFile, rehearsal: bool) -> list[Line]:
    """Файл сервера (A185), образы (A181, третья строка; на репетиции и метки — расхождение 10),
    пары «пароль — адрес» (A189, вторая: после раскодирования `%XX`; адрес, что разборщики читают
    по-разному, судит старт, L32)."""
    values, pairs = env.values, []
    for url, password in PAIRS.items():
        try:
            given = unquote(urlsplit(values.get(url, "")).password or "")
        except ValueError:
            pairs.append(f"{url}: адрес не разобран")
            continue
        if given != values.get(password, ""):
            pairs.append(f"пароль в {url} не равен {password}")
    images = {name: values.get(name, "") for name in IMAGES}
    form = "не <путь>@sha256:<64 знака>" + (" и не метка <путь>:<SHA>" if rehearsal else "")
    bad = [f"{k}: {form}" for k in IMAGES if not image_fits(images[k], rehearsal)]
    first = ("образы", "образов ещё нет — первый выкат", False)
    problems = env_problems(env, owner=ctx.owner, may_be_empty=frozenset(IMAGES))
    lines = [verdict("файл окружения", problems)]
    lines.append(verdict("образы", bad) if any(images.values()) else first)
    return [*lines, verdict("пары «пароль — адрес»", pairs)]


def limit_bytes(raw: object) -> int | None:
    """Предел памяти compose, байт: число или с единицей `b`, `k`, `m`, `g` (`kb`, `mb`, `gb`)."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    found = LIMIT_RE.fullmatch(raw.strip().lower()) if isinstance(raw, str) else None
    return int(found[1]) << {"": 0, "k": 10, "m": 20, "g": 30}[found[2]] if found else None


def parsed(text: str) -> Any:
    with contextlib.suppress(ValueError):
        return json.loads(text)
    return None


def docker_json(runner: Runner, argv: Sequence[str], what: str) -> list[dict[str, Any]]:
    """JSON ответа: весь вывод — один объект или строка на объект; код не 0 или не объект —
    отказ словами."""
    done = runner.run(argv)
    if done.code:
        raise RefusedError(f"{what}: код {done.code} — запустить руками")
    whole = parsed(done.out)
    rows = [whole] if isinstance(whole, dict) else [parsed(r) for r in done.out.splitlines() if r]
    if not all(isinstance(row, dict) for row in rows):
        raise RefusedError(f"ответ {what} не разобран — сверить версию docker с записями тестов")
    return rows


def compose_head(ctx: Context) -> tuple[str, ...]:
    """`docker compose` нашего проекта на двух своих файлах — основном и боевом наложении."""
    files = [("--file", str(ctx.paths.service / f"docker-compose{k}.yml")) for k in ("", ".prod")]
    return ("docker", "compose", "--project-name", PROJECT, *(a for f in files for a in f))


def our_stack(ctx: Context) -> tuple[re.Pattern[str], set[str], Limits]:
    """Наш стек по `docker compose config` своих файлов: имена контейнеров, сетей и томов и
    пределы памяти сервисов (не читается — `None`)."""
    what, config = "docker compose config", ("config", "--no-interpolate", "--format", "json")
    rows = docker_json(ctx.runner, (*compose_head(ctx), *config), what)
    try:
        services: dict[str, Any] = dict(rows[0]["services"])
        kinds = [(k, v or {}) for kind in ("networks", "volumes") for k, v in rows[0][kind].items()]
        names = {item.get("name") or f"{PROJECT}_{key}" for key, item in kinds}
        memory = {name: limit_bytes(item.get("mem_limit")) for name, item in services.items()}
    except (IndexError, KeyError, TypeError, AttributeError):
        raise RefusedError(f"ответ {what} не разобран — сверить с записями тестов") from None
    return re.compile(f"{PROJECT}-({'|'.join(map(re.escape, services))})-[0-9]+"), names, memory


def docker_networks(runner: Runner) -> list[Network]:
    """Сети докера: `ls` по Id, затем `inspect` — имя, проект compose, подсети."""
    listing = runner.run(("docker", "network", "ls", "--quiet", "--no-trunc"))
    if listing.code:
        raise RefusedError(f"docker network ls: код {listing.code} — запустить руками")
    ids = listing.out.split()
    if not all(ID_RE.fullmatch(i) for i in ids):
        raise RefusedError("ответ docker network ls не разобран — сверить с записями тестов")
    found = ("docker", "network", "inspect", "--format", NETWORK_FORMAT, *ids)
    nets: list[Network] = []
    try:
        for row in docker_json(runner, found, "docker network inspect") if ids else []:
            subnets = [ipaddress.ip_network(entry["Subnet"]) for entry in row["ipam"] or ()]
            nets.append((row["name"], (row["labels"] or {}).get(PROJECT_LABEL, ""), subnets))
    except (KeyError, TypeError, AttributeError, ValueError):
        raise RefusedError("ответ docker network inspect не разобран — сверить версию") from None
    return nets


def host_ports(text: str) -> set[int] | None:
    """Порты хоста: число или диапазон `a-b`; пусто — нет; иначе `None` — «сверить»."""
    first, _, last = text.strip().strip("\"'").partition("-")
    if PORT_RE.fullmatch(first) and PORT_RE.fullmatch(last or first):
        return set(range(int(first), int(last or first) + 1))
    return None if first or last else set()


#: Знак в начале значения, что строчный разбор не читает: тег и якорь YAML (L211).
UNREAD_MARKS = {"!": "тег", "*": "якорь", "&": "якорь"}


def unread(value: str, bare: bool) -> str:
    """Почему порт соседа не прочитан — причина строки «сверить» (слово владельца
    2026-11-27T15:14:41Z, п. 2): переменная без умолчания, тег, якорь, список в несколько строк;
    иное — «запись не разобрана»."""
    if bare:
        return "переменная без умолчания"
    if mark := UNREAD_MARKS.get(value.lstrip("[ \"'")[:1]):
        return mark
    return "список в несколько строк" if value.startswith("[") else "запись не разобрана"


def port_or(text: str, why: str) -> set[int] | str:
    """Порты хоста записи или почему не прочитаны."""
    found = host_ports(text)
    return why if found is None else found


def line_facts(line: str) -> tuple[list[set[int] | str], list[str]]:
    """Строка файла compose соседа: порты хоста (не прочитаны — причина «сверить») и записи
    подсетей. Переменная — умолчание, без умолчания — «?» (значение — в файле окружения соседа);
    короткая запись `[адрес:]порт:порт[/протокол]` — справа; тег и якорь — «сверить», и в пункте
    списка, и в однострочном списке (L211); `ports: !reset []` — портов нет."""
    item = line.split(" #", 1)[0].strip().removeprefix("-").strip()
    bare = any(found[2] is None for found in VARIABLE_RE.finditer(item))
    item = VARIABLE_RE.sub(lambda found: "?" if found[2] is None else found[3], item)
    name, value = key.groups() if (key := KEY_RE.fullmatch(item)) else ("", item)
    if name in {"subnet", "ip_range", "gateway"}:
        return [], [value.strip("\"'")]
    why = unread(value, bare)
    if name == "published" or (name == "ports" and not value.endswith("]")):
        return [port_or(value, why)], []
    if name == "ports" and value.partition(" ")[0] == "!reset":
        return [set()], []
    found: list[set[int] | str] = []
    for spec in value.strip("[] ").split(",") if name == "ports" else [] if name else [item]:
        text = spec.strip().strip("\"'").strip()
        if mark := UNREAD_MARKS.get(text[:1]):  # псевдоним или тег на месте записи порта
            found.append(mark)
        elif text:
            part = text.partition("/")[0].rsplit(":", 2)
            found.append(port_or(part[-2] if len(part) > 1 else "", why))
    return found, []


def neighbor_files(ctx: Context) -> Declared:
    """Порты хоста и подсети файлов compose соседа на глубине 2 — разбор разведки, блок 12; свои
    корни мимо; что задано переменной без умолчания или не читается — «сверить»."""
    names = ("(", "-name", "docker-compose*.y*ml", "-o", "-name", "compose*.y*ml", ")")
    where = ("find", str(ctx.paths.neighbors), "-mindepth", "2", "-maxdepth", "2", *names)
    done = ctx.runner.run((*where, "-exec", "awk", NEIGHBOR_AWK, "{}", "+"))
    if done.code:
        raise RefusedError(f"файлы compose соседа: код {done.code} — запустить руками")
    ports, subnets, unknown = set[int](), list[IPNetwork](), dict[str, dict[str, None]]()
    for path, sep, line in (row.partition(": ") for row in done.out.splitlines()):
        if not sep:
            raise RefusedError("ответ разбора файлов compose соседа не разобран — запустить руками")
        own = any(Path(path).is_relative_to(root) for root in ctx.paths.roots)
        found, nets = ([], []) if own else line_facts(line)
        for each in found:
            if isinstance(each, str):
                unknown.setdefault("порт", {})[each] = None  # порядок записей
            else:
                ports.update(each)
        for net in nets:
            try:
                subnets.append(ipaddress.ip_network(net, strict=False))
            except ValueError:
                unknown.setdefault("подсеть", {})
    return ports, subnets, {topic: sorted(why) for topic, why in unknown.items()}


def listening(runner: Runner) -> set[int]:
    """Порты, что слушают на машине (`ss -ltnH`): адрес — четвёртое поле, ширина плавает."""
    return {int(port) for _host, port in ss_rows(runner)}


def host_routes(runner: Runner) -> list[IPNetwork]:
    """Маршруты хоста (`ip route show`): назначение — первое слово, после типа — второе."""
    done = runner.run(("ip", "route", "show"))
    if done.code:
        raise RefusedError(f"ip route: код {done.code} — запустить руками")
    rows = [row.split() for row in done.out.splitlines() if row.strip()]
    targets = [row[1] if row[0] in ROUTE_TYPES and len(row) > 1 else row[0] for row in rows]
    try:
        return [ipaddress.ip_network(t, strict=False) for t in targets if t != "default"]
    except ValueError:
        raise RefusedError("ответ ip route не разобран — запустить руками") from None


def bound_ports(container: Container) -> set[int]:
    """Порты хоста, что контейнер публикует (`HostConfig.PortBindings`), — и остановленный."""
    found = [b for v in container.ports.values() if isinstance(v, list) for b in v]
    hosts = [str(b.get("HostPort") or "") for b in found if isinstance(b, dict)]
    return {port for host in hosts for port in host_ports(host) or ()}


def port_verdicts(ctx: Context, raw: str, found: list[Container], declared: Declared) -> list[Line]:
    """`WEB_PORT` (A185, третья строка): живой — `ss` и привязки чужих контейнеров, свой web не
    помеха; объявленный — файлы compose соседа; переменная без умолчания — «сверить»."""
    if not PORT_RE.fullmatch(raw) or not 0 < int(raw) < 65536:
        return [verdict("порт", ["WEB_PORT: не число от 1 до 65535"])]
    port, live = int(raw), listening(ctx.runner)
    ours = {p for c in found if c.project == PROJECT and c.running for p in bound_ports(c)}
    foreign = {p for c in found if c.project != PROJECT for p in bound_ports(c)}
    reasons = ["WEB_PORT занят"] if port in foreign or port in live - ours else []
    reasons += ["WEB_PORT объявлен у соседа"] if port in declared[0] else []
    lines = [verdict("порт", reasons)]
    if why := ", ".join(declared[2].get("порт", [])):
        lines.append(("порт", f"у соседа порт не прочитан: {why} — сверить", False))
    return lines


def subnet_verdicts(ctx: Context, values: Env, nets: list[Network], seen: Declared) -> list[Line]:
    """`FRONT_SUBNET` и `WEB_ADDRESS` (A185, четвёртая строка): подсеть — против чужих сетей
    докера, файлов соседа и маршрутов хоста; своя сеть и её маршрут не помеха."""
    try:
        front = ipaddress.ip_network(values.get("FRONT_SUBNET", ""))
    except ValueError:
        front = None
    if not isinstance(front, ipaddress.IPv4Network):
        return [verdict("подсеть", ["FRONT_SUBNET: не подсеть IPv4 вида a.b.c.d/N"])]
    try:
        inside = ipaddress.ip_address(values.get("WEB_ADDRESS", "")) in front
        reasons = [] if inside else ["WEB_ADDRESS вне FRONT_SUBNET"]
    except ValueError:
        reasons = ["WEB_ADDRESS: не адрес IPv4"]
    ours = [sub for _, project, subs in nets if project == PROJECT for sub in subs]
    sources = {
        "сетью докера": [sub for _, project, subs in nets if project != PROJECT for sub in subs],
        "подсетью из файла compose соседа": seen[1],
        "маршрутом хоста": [route for route in host_routes(ctx.runner) if route not in ours],
    }
    for name, subs in sources.items():
        if any(isinstance(sub, ipaddress.IPv4Network) and front.overlaps(sub) for sub in subs):
            reasons.append(f"FRONT_SUBNET пересекается с {name}")
    lines = [verdict("подсеть", reasons)]
    if "подсеть" in seen[2]:
        lines.append(("подсеть", "у соседа подсеть задана переменной — сверить", False))
    return lines


def resources_verdict(ctx: Context, limits: Limits, found: list[Container]) -> Line:
    """Память и место (A185, пятая строка), числа — в ГБ: `MemAvailable` после наших пределов —
    на первом выкате всех, дальше разницы с запущенным своим стеком — не меньше 10; места в
    каталоге докера и в корне копий — не меньше 20."""
    if unread := sorted(name for name, size in limits.items() if size is None):
        why = f"предел памяти не разобран: {', '.join(unread)} — сверить наложение"
        return verdict("ресурсы", [why])
    meminfo = ctx.runner.run(("cat", "/proc/meminfo"))
    free = re.search(r"^MemAvailable:\s+([0-9]+) kB$", meminfo.out, re.MULTILINE)
    if meminfo.code or not free:
        raise RefusedError("память: MemAvailable не прочитан из /proc/meminfo — запустить руками")
    up = sum(c.memory for c in found if c.project == PROJECT and c.running)
    left = ((int(free[1]) << 10) - max(sum(s or 0 for s in limits.values()) - up, 0)) // GB
    root = ctx.runner.run(("docker", "info", "--format", "{{.DockerRootDir}}"))
    if root.code or not root.out.strip().startswith("/"):
        raise RefusedError("docker info: каталог докера не прочитан — запустить руками")
    docker, backups = (ctx.space(p) // GB for p in (Path(root.out.strip()), ctx.paths.backups))
    short = f"памяти после наших пределов {left} ГБ, нужно не меньше 10: 8 соседу и 2 запаса"
    reasons = [short] if left < MEMORY_FLOOR else []
    for name, size in (("в каталоге докера", docker), ("в корне копий", backups)):
        if size < DISK_FLOOR:
            reasons.append(f"места {name} {size} ГБ, нужно не меньше {DISK_FLOOR}")
    fine = f"ок — памяти после наших пределов {left} ГБ, места: каталог докера {docker} ГБ, "
    return verdict("ресурсы", reasons, fine + f"корень копий {backups} ГБ")


def machine_verdicts(ctx: Context, values: Env) -> list[Line]:
    """Имена (A185, вторая строка: наше имя под чужой меткой проекта или без неё — числом, без
    имён; стек с нашей приставкой под другим проектом — имена не наши), порт, подсеть и ресурсы
    — против живой машины и файлов compose соседа."""
    pattern, names, limits = our_stack(ctx)
    found, nets, declared = containers(ctx.runner), docker_networks(ctx.runner), neighbor_files(ctx)
    volumes = ("docker", "volume", "ls", "--filter", f"name={PROJECT}", "--format", VOLUME_FORMAT)
    rows = docker_json(ctx.runner, volumes, "docker volume ls")
    foreign = [c.name for c in found if c.project != PROJECT]
    foreign += [n for n, p, _ in nets if p != PROJECT]
    foreign += [str(row.get("name")) for row in rows if row.get("project") != PROJECT]
    taken = [name for name in foreign if name in names or pattern.fullmatch(name)]
    return [
        verdict("имена", [f"имя занято не нашим стеком: {len(taken)}"] if taken else []),
        *port_verdicts(ctx, values.get("WEB_PORT", ""), found, declared),
        *subnet_verdicts(ctx, values, nets, declared),
        resources_verdict(ctx, limits, found),
        journal_verdict(ctx),
    ]


def journal_verdict(ctx: Context) -> Line:
    """A543 (а): без сокета journald разовый старт на боевом наложении падает «journald is not
    enabled on this host» (проба В 6в-3) — причина видна в `check` до выката."""
    return verdict("журнал", [] if ctx.journal() else ["journald не принимает записи: сокета нет"])


def preflight(ctx: Context, rep: Report, rehearsal: bool = False) -> EnvFile:
    """Предполётная проверка в открытом ходе — одна для команд `check` и `up` (A185; A181, третья
    строка; A189, вторая строка; A187): строка на тему — «ок», отказ с причинами или названное
    исключение; машину и соседа только читает. Отказ хоть в одной строке — отказ хода. О
    репетиции знает только от `up --rehearsal`: команда `check` метку не пускает никогда."""
    env = read_env(ctx.files, ctx.paths.env_file)
    site_name(env.values.get("SITE_DOMAIN", ""))  # A184: до любой команды
    lines = file_verdicts(ctx, env, rehearsal)
    for topic, text, _bad in lines:
        rep.line(f"{topic}: {text}")
    urls = env.values.get("NEIGHBOR_HEALTH_URLS", "")
    before, more = neighbor_snapshot(ctx, urls), machine_verdicts(ctx, env.values)
    after = compare(before, neighbor_snapshot(ctx, urls))
    more.append(("снимок соседа", after.line.removeprefix("снимок соседа: "), after.red))
    for topic, text, _bad in more:
        rep.line(f"{topic}: {text}")
    lines += more
    rep.line(f"проверено строк: {len(lines)}, отказов: {sum(bad for *_, bad in lines)}")
    if refused := list(dict.fromkeys(topic for topic, _text, bad in lines if bad)):
        fix = "поправить и снова deploy.py check"
        raise RefusedError(f"отказ в строках: {', '.join(refused)} — {fix}")
    return env


def cmd_check(ctx: Context, _args: argparse.Namespace) -> int:
    """Предполётная проверка отдельной командой: пишет только свои журнал и замок. Код не 0 —
    отказ хоть в одной строке."""
    with session(ctx, "check") as rep:
        preflight(ctx, rep)
    return 0


#: `up` (A187): полный SHA, дайджест из итога публикации; путь образов — из адреса `origin` копии,
#: части — по грамматике ссылок docker, строчными (как в джобе публикации 6в-5).
SHA_RE, DIGEST_RE = re.compile(r"[0-9a-f]{40}"), re.compile(r"sha256:[0-9a-f]{64}")
PART_RE = re.compile(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*")


def rehearsal_on(args: argparse.Namespace) -> bool:
    """Режим репетиции (A400): флаг `--rehearsal` на машине джобы CI — `GITHUB_ACTIONS` ровно
    «true», как у живых помощников; одна переменная режим не включает (расхождение 10)."""
    return bool(args.rehearsal) and os.environ.get("GITHUB_ACTIONS") == "true"


def up_input(args: argparse.Namespace, rehearsal: bool) -> None:
    """Вход `up` (A187, первая строка): полный SHA и оба дайджеста — до любой команды; репетиция
    — только на машине джобы CI (A400) и без дайджестов: образы прогона — по метке SHA."""
    problems = [] if SHA_RE.fullmatch(args.sha) else ["SHA — не 40 знаков hex строчными"]
    if args.rehearsal and not rehearsal:
        problems.append("режим репетиции — только на машине джобы CI")
    for flag, given in (
        ("--backend-digest", args.backend_digest),
        ("--web-digest", args.web_digest),
    ):
        if args.rehearsal:
            if given is not None:
                why = "на репетиции не нужен — образы прогона по метке SHA; по реестру — 6в-5"
                problems.append(f"{flag} {why}")
        elif given is None:
            problems.append(f"нет {flag} — дайджест из итога публикации")
        elif not DIGEST_RE.fullmatch(given):
            problems.append(f"{flag} — не sha256:<64 знака hex>")
    if problems:
        raise RefusedError("вход: " + "; ".join(problems))


def git(ctx: Context, *argv: str) -> str:
    """`git` копии только читает; клон не от root — своя причина, а не «дерево не на SHA»."""
    done = ctx.runner.run(("git", "--no-optional-locks", "-C", str(ctx.paths.service), *argv))
    if done.code == 128 and "dubious ownership" in done.err:
        raise RefusedError("git: клон не от root («dubious ownership») — клон от root, по памятке")
    if done.code:
        raise RefusedError(f"git {argv[0]}: код {done.code} — запустить руками")
    return done.out


def tree_on(ctx: Context, sha: str) -> None:
    """Дерево копии (A187, вторая строка): `HEAD` — этот SHA, правок нет; дерево не трогает."""
    if git(ctx, "rev-parse", "HEAD").strip() != sha:
        raise RefusedError(
            f"дерево не на SHA — сначала {shlex.join(('git', 'checkout', '--detach', sha))}"
        )
    if changed := [row[3:] for row in git(ctx, "status", "--porcelain").splitlines()]:
        raise RefusedError(f"в дереве правки: {', '.join(changed)} — вернуть их и снова up")


def origin_problems(url: str) -> list[str]:
    """Что не так с адресом `origin` — словами, без адреса; пусто — годен. Учётные данные — по
    `@` в части хоста (L208); разбор, хост и порт — внутри `try` (L209)."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname, parts.port)
    except ValueError:  # текст ошибки разбора несёт значение
        return ["адрес не разобран"]
    if parts.scheme == "ssh" or ("://" not in url and ":" in url.partition("/")[0]):
        return ["адрес ssh"]
    problems = [] if parts.scheme == "https" else ["схема не https"]
    problems += ["учётные данные в адресе"] if "@" in parts.netloc else []
    problems += [] if host == ("github.com", None) else ["хост — не github.com или порт"]
    problems += ["запрос или якорь"] if "?" in url or "#" in url else []
    names = parts.path.split("/")[1:]
    if parts.path.endswith(("/", ".git")):
        problems.append("в конце .git или /")
    elif len(names) != 2 or not all(names):
        problems.append("путь — не /<владелец>/<имя>")
    elif not all(PART_RE.fullmatch(name.lower()) for name in names):
        problems.append("владелец или имя — не для пути образа")
    return problems


def image_paths(url: str) -> tuple[str, str]:
    """Пути образов backend и web — `ghcr.io/<владелец>/<имя>-…` строчными, только из адреса
    `origin` вида https://github.com/<владелец>/<имя> (A187, третья строка)."""
    if problems := origin_problems(url):
        raise RefusedError(
            f"адрес origin — не https://github.com/<владелец>/<имя>: {'; '.join(problems)}"
        )
    owner, name = urlsplit(url).path.lower().split("/")[1:]
    return f"ghcr.io/{owner}/{name}-backend", f"ghcr.io/{owner}/{name}-web"


#: Скачивание образа — свой предел (Non-functional 6в-1). Ответ реестра — по записям раннера
#: (прогон 46388132610): метка в первой строке ошибки → что это; иное — код, «запустить руками».
PULL_TIMEOUT = 600.0
PULL_ANSWERS = (
    ("denied", "нет в реестре или нет доступа — повтор после публикации"),
    ("manifest unknown", "метки SHA в реестре нет — повтор после публикации"),
    ("dial tcp", "реестр не ответил — повтор позже, после паузы"),
)


def pull_image(ctx: Context, role: str, path: str, sha: str, digest: str) -> str:
    """Образ `role` по метке SHA со сверкой дайджеста (A187, строка 4): дайджест — запись ровно
    `<путь>@<дайджест>` в RepoDigests. `docker pull` качает до сверки: на отказе скачанное остаётся
    на машине, в стек и файл сервера не попадает. Текста ответа реестра в отказе нет — в нём
    адрес. Возвращает ссылку по дайджесту."""
    try:
        done = ctx.runner.run(("docker", "pull", f"{path}:{sha}"), timeout=PULL_TIMEOUT)
    except TimedOutError:
        why = f"реестр не ответил за {PULL_TIMEOUT:g} с — повтор позже, после паузы"
        raise RefusedError(f"образ {role}: {why}") from None
    if done.code:
        first = (done.err.strip().splitlines() or [""])[0]
        other = f"docker pull — код {done.code}, ответ не разобран — запустить руками"
        raise RefusedError(
            f"образ {role}: {next((s for m, s in PULL_ANSWERS if m in first), other)}"
        )
    inspect = ("docker", "image", "inspect", "--format", "{{json .RepoDigests}}", f"{path}:{sha}")
    found = ctx.runner.run(inspect)
    digests = None if found.code else parsed(found.out)
    if not isinstance(digests, list):
        raise RefusedError(
            f"образ {role}: дайджест не прочитан — docker image inspect, код {found.code}"
        )
    if f"{path}@{digest}" not in digests:
        fix = "сверить итог джобы публикации"
        raise RefusedError(
            f"образ {role}: дайджест в реестре не тот, что в итоге публикации — {fix}"
        )
    return f"{path}@{digest}"


def rehearsal_image(ctx: Context, role: str, path: str, sha: str) -> str:
    """Образ `role` репетиции (расхождение 10): метка `docker tag` образа прогона `<путь>:<SHA>` на
    машине, без реестра — `RepoDigests` у неё на раннере пуст (проба 1 6в-2а). Возвращает метку."""
    label = f"{path}:{sha}"
    if ctx.runner.run(("docker", "image", "inspect", "--format", "{{.Id}}", label)).code:
        raise RefusedError(
            f"образ {role}: метки репетиции нет на машине — docker tag образа прогона"
        )
    return label


def stack_config(ctx: Context) -> tuple[str, dict[str, Any]]:
    """Конфиг наших файлов без файла сервера и подстановок — как шаг A89 оракула: текстом — для
    правил `--prod`, разобранным — образы db и redis."""
    flags = ("--env-file", os.devnull, "--profile", "*", "config", "--no-interpolate")
    done = ctx.runner.run((*compose_head(ctx), *flags, "--format", "json"))
    if done.code:
        raise RefusedError(f"docker compose config: код {done.code} — запустить руками")
    config = parsed(done.out)
    if not isinstance(config, dict) or not isinstance(config.get("services"), dict):
        raise RefusedError("ответ docker compose config не разобран — сверить с записями тестов")
    return done.out, config


def base_images(ctx: Context, config: Mapping[str, Any]) -> str:
    """db и redis — по дайджесту из файла compose, только если их нет на машине (A187, строка 4):
    предел скачиваний Docker Hub общий с соседом. Записей ответов Docker Hub нет — отказ называет
    код, а не причину; предел — «реестр не ответил»."""
    states = []
    for service in ("db", "redis"):
        ref = str((config["services"].get(service) or {}).get("image", ""))
        if not IMAGE_RE.fullmatch(ref):
            raise RefusedError(f"образ {service}: в файле compose не по дайджесту — сверить файл")
        if not ctx.runner.run(("docker", "image", "inspect", "--format", "{{.Id}}", ref)).code:
            states.append(f"{service} — был на машине")
            continue
        try:
            done = ctx.runner.run(("docker", "pull", ref), timeout=PULL_TIMEOUT)
        except TimedOutError:
            why = f"реестр не ответил за {PULL_TIMEOUT:g} с — повтор позже, после паузы"
            raise RefusedError(f"образ {service}: {why}") from None
        if done.code:
            why = f"нет на машине, docker pull — код {done.code} — запустить руками"
            raise RefusedError(f"образ {service}: {why}")
        states.append(f"{service} — скачан по дайджесту из файла compose")
    return ", ".join(states)


#: Разовые `up`: приставка имени, предел (упёрся — `docker rm -f`), файл сброса `depends_on`.
ONE_OFF, START_TIMEOUT, ONE_OFF_FILE = f"{PROJECT}-up-", 180.0, "deploy/one-off-start.yml"
RULES_MODULE = ("-m", "ai_geo_audit.ops.stack_rules", "--prod")


def one_off(
    ctx: Context,
    name: str,
    argv: Sequence[str],
    data: bytes | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float = START_TIMEOUT,
) -> Result:
    """Разовый контейнер `up` по имени `name` с нашей приставкой: не уложился в предел, не
    запустился или оборван (Ctrl-C) — `docker rm -f` по имени, затем то же: имя у повтора `up`
    свободно (приёмка третьей к срезу 3). Не снят — отказ со следом, без «не тронуты»; обрыв
    уходит как есть: следующий `up` упрётся в имя — известный предел (решение ведущей
    2026-12-01)."""
    try:
        return ctx.runner.run(argv, timeout=timeout, env=env, stdin=data)
    except RefusedError as exc:  # предел или не запустилась
        if left := left_behind(ctx, name):
            raise LeftoverError(f"{exc}; {left}", name) from None
        raise
    except BaseException:
        left_behind(ctx, name)
        raise


def left_behind(ctx: Context, name: str) -> str:
    """`docker rm -f` по имени: снят — пусто, иначе — что не снято и как снять. У `-f` имени,
    которого нет, — код 0 без вывода (проба 2026-12-01T11:08:47Z, docker 29.9.3): код не 0 или
    отказ самого снятия — контейнер мог остаться."""
    with contextlib.suppress(RefusedError):
        if ctx.runner.run(("docker", "rm", "-f", name)).code == 0:
            return ""
    return f"контейнер {name} не снят — docker rm -f {name}"


def prod_rules(ctx: Context, image: str, config: str) -> str:
    """Правила `--prod` внутри скачанного образа backend (A187, строка 5; как шаг A89 оракула):
    конфиг — на stdin контейнера без сети, из чужого каталога, образ — только с машины. Нарушение —
    отказ строками правил: значений в них нет."""
    name = ONE_OFF + "rules"
    inside = "/tmp"  # noqa: S108 — рабочий каталог внутри контейнера правил, на хосте файла нет
    flags = ("--rm", "-i", "--pull", "never", "--network", "none", "-w", inside, "--name", name)
    argv = ("docker", "run", *flags, "--entrypoint", "python", image, *RULES_MODULE)
    done = one_off(ctx, name, argv, config.encode())
    lines = done.out.strip().splitlines() or [""]
    if done.code == 0 and re.fullmatch(r"итог: .*, нарушений 0", lines[-1]):
        return lines[-1].removeprefix("итог: ")
    said = {1: "; ".join(lines[:-1]), 2: lines[0]}.get(done.code)
    raise RefusedError(f"правила --prod в образе: {said or f'код {done.code} — запустить руками'}")


#: Разовый старт — разбор конфига процесса без старта (6а-2); годный — одна строка stdout.
CONFIG_CHECK = ("python", "-m", "ai_geo_audit.ops.config_check")
GOOD_CONFIG = re.compile(r"Конфиг процесса «(\w+)» годен, режим prod: проверено имён: (\d+)")


def start_refusal(service: str, done: Result) -> str:
    """Отказ проверки из stderr — с её строки процесса и строк имён под ней, без шума compose
    (L184): имена и причины, значений в них нет; строки процесса нет — код."""
    lines = done.err.splitlines()
    head = next((i for i, line in enumerate(lines) if line.startswith(f"Процесс «{service}»")), -1)
    if head < 0:
        return f"код {done.code} — запустить руками"
    names = []
    for line in lines[head + 1 :]:
        if not line.startswith("  "):
            break
        names.append(line.strip())
    return f"{lines[head]} {'; '.join(names)}"


def first_start(ctx: Context, refs: Sequence[str]) -> str:
    """Разовый старт migrate и api с новыми образами и файлом сервера (A187, строка 5): разбор
    конфига процесса без старта разовым контейнером compose; образы — окружением процесса compose,
    файл сервера не тронут; годность — по stdout (L184); третий файл — сброс `depends_on`."""
    env, extra = images_env(refs), ("--file", str(ctx.paths.service / ONE_OFF_FILE))
    said = []
    for service in ("migrate", "api"):
        name = ONE_OFF + service
        run = ("run", "--rm", "-T", "--no-deps", "--name", name, service, *CONFIG_CHECK, service)
        done = one_off(ctx, name, (*compose_head(ctx), *extra, *run), env=env)
        good = GOOD_CONFIG.fullmatch(done.out.strip())
        if done.code or not good or good[1] != service:
            raise RefusedError(f"разовый старт {service}: {start_refusal(service, done)}")
        said.append(f"{service} — годен, проверено имён: {good[2]}")
    return "; ".join(said)


def project_networks(ctx: Context) -> set[str]:
    """Сети докера с меткой нашего проекта — по именам."""
    return {name for name, project, _subnets in docker_networks(ctx.runner) if project == PROJECT}


def start_and_tidy(ctx: Context, rep: Report, refs: Sequence[str]) -> None:
    """Разовый старт, затем снятие сетей проекта, что он завёл (до этого `up` их не было), — и на
    отказе, и на успехе: `compose run` флага сети не знает (decisions). Сначала разовые
    контейнеры, потом сети. Сеть не снялась или не сверена — отказ без «не тронуты»; не снят свой
    разовый — отказ называет его и порядок, а не «чужое» (приёмка третьей к `cff4610`)."""
    before = project_networks(ctx)
    failure: RefusedError | None = None
    try:
        rep.line(f"разовый старт: {first_start(ctx, refs)}")
    except RefusedError as exc:
        failure = exc
    try:
        new = sorted(project_networks(ctx) - before)
        left = [name for name in new if ctx.runner.run(("docker", "network", "rm", name)).code]
    except RefusedError as exc:
        raise LeftoverError(f"сети проекта не сверены после разового старта: {exc}") from None
    if left:
        then = f"; до того — {failure}" if failure else ""
        fix = "к ним подключено чужое, снять руками"
        if isinstance(failure, LeftoverError):  # не снят свой разовый — сеть держит он
            fix = f"не снят свой контейнер: docker rm -f {failure.container}, затем сеть"
        raise LeftoverError(f"сети проекта не снялись: {', '.join(left)} — {fix}{then}")
    if failure:
        raise failure
    rep.line(f"сети разового старта: {'сняты: ' + ', '.join(new) if new else 'новых нет'}")


def images_env(refs: Sequence[str]) -> dict[str, str]:
    """Образы новых команд compose — окружением процесса, до записи строк в файл сервера."""
    return {"BACKEND_IMAGE": refs[0], "WEB_IMAGE": refs[1]}


#: Копия перед подъёмом (A188): каталог `predeploy` корня копий; имя — время UTC до микросекунд и
#: 12 знаков SHA (L183); своё — по виду имени, пять последних; чужое не трогается.
PREDEPLOY, KEEP_COPIES = "predeploy", 5
COPY_RE = re.compile(r"\d{8}T\d{12}Z-[0-9a-f]{12}")
COPY_TIMEOUT, DB_TIMEOUT = 300.0, 180.0
COPY_REFUSALS = ("копия не снята", "копия не читается", "копия снята, не прочитана")
DATA_DIR = "/var/lib/postgresql/data"
#: Суперпользователь образа и база — из окружения контейнера db, через сокет (без `-h`), как
#: команда README «Роли базы». Чужой замок — отказ `pg_dump` через 10 с, а не ожидание до предела
#: копии (по разведке 01.12; проба 2026-12-01T08:53:33Z — код 1, «statement timeout»).
DUMP_SH = 'exec pg_dump -Fc --lock-wait-timeout=10s -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
#: Копия читается целиком: обрыв посреди данных ни подпись `PGDMP`, ни `pg_restore -l` не ловят
#: (проба 2026-12-01T08:52:58Z: обрезки от 60 % до «минус 1 байт» — у `-l` код 0, здесь код 1).
RESTORE_SH = "exec pg_restore -f /dev/null"
REVISION_SH = (
    'exec psql -X -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
    '-c "SELECT version_num FROM alembic_version"'
)


def db_volume(config: Mapping[str, Any]) -> str:
    """Том базы — из итогового конфига compose: том сервиса db на каталоге данных Postgres."""
    try:
        mounts = config["services"]["db"].get("volumes") or []
        source = next(m["source"] for m in mounts if m.get("target") == DATA_DIR)
        name = config["volumes"][source]["name"]
    except (KeyError, StopIteration, TypeError, AttributeError):
        raise RefusedError("том базы в конфиге compose не найден — сверить файл") from None
    if not isinstance(name, str) or not name:
        raise RefusedError("том базы в конфиге compose не найден — сверить файл")
    return name


def our_containers(ctx: Context) -> dict[str, Container]:
    """Контейнеры нашего проекта по сервису — и остановленные."""
    pattern = re.compile(f"{PROJECT}-([a-z]+)-[0-9]+")
    found: dict[str, Container] = {}
    for item in containers(ctx.runner):
        if item.project == PROJECT and (match := pattern.fullmatch(item.name)):
            found.setdefault(match[1], item)
    return found


def copy_name(sha: str) -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}-{sha[:12]}"


def revision(ctx: Context, env: Mapping[str, str]) -> tuple[str, str]:
    """Ревизия базы рядом с копией — `psql` через сокет db: (текст файла, слова строки хода).
    Не прочиталась — по коду или по пределу — копия остаётся: migrate заведёт таблицу сам."""
    try:
        done = ctx.runner.run(
            (*compose_head(ctx), "exec", "-T", "db", "sh", "-c", REVISION_SH), env=env
        )
    except TimedOutError:
        return "не прочитана\n", f"ревизия не прочитана — psql, предел {TIMEOUT:g} с"
    found = done.out.split()
    if done.code or not found:
        return "не прочитана\n", f"ревизия не прочитана — psql, код {done.code}"
    return "".join(f"{rev}\n" for rev in found), f"ревизия {', '.join(found)}"


def version_text(sha: str, live: Mapping[str, str]) -> str:
    """К какой версии кода копия (по разведке 2026-11-30): SHA выката, перед которым она снята, и
    образы живых api и web — с ними работала эта база; строки файла сервера после прерванного
    `up` могли уже смениться (решение ведущей 2026-12-01). Заголовок — о каждом из api и web: у
    кого образ, у кого контейнера нет (мелочь третьей 2026-12-01)."""
    says = "; ".join(
        f"образ — у контейнера {svc}" if live.get(name) else f"контейнера {svc} нет"
        for name, svc in SERVICES.items()
    )
    rows = [f"UP_SHA={sha}", *(f"{name}={live.get(name, '')}" for name in IMAGES)]
    return f"# копия перед выкатом UP_SHA; {says}\n" + "".join(f"{row}\n" for row in rows)


def take_copy(
    ctx: Context, sha: str, env: Mapping[str, str], live: Mapping[str, str]
) -> tuple[str, str]:
    """Копия `pg_dump -Fc` потоком во временный файл 600; код 0, начало `PGDMP` и чтение целиком
    (`pg_restore`) — переименование; рядом — ревизия и версия; затем старшие свои копии сверх
    пяти. Не снялась или не читается — каталог копии снят. Ответ — имя каталога и строка хода."""
    root = ctx.paths.backups / PREDEPLOY
    ctx.files.mkdir(ctx.paths.backups)
    ctx.files.mkdir(root)
    name = copy_name(sha)
    where = root / name
    if ctx.files.exists(where):
        raise RefusedError(f"каталог копии уже есть: {name} — повторить up")
    ctx.files.mkdir(where)
    temp = where / ".db.dump.tmp"
    try:
        dump = (*compose_head(ctx), "exec", "-T", "db", "sh", "-c", DUMP_SH)
        with ctx.files.stream(temp) as fd:
            done = ctx.runner.run(dump, timeout=COPY_TIMEOUT, env=env, stdout=fd)
        if done.code:
            raise RefusedError(f"копия не снята: pg_dump — код {done.code} — запустить руками")
        if ctx.files.head(temp, 5) != b"PGDMP":
            raise RefusedError("копия не снята: начало файла — не PGDMP")
        restore = (*compose_head(ctx), "exec", "-T", "db", "sh", "-c", RESTORE_SH)
        with ctx.files.reader(temp) as fd:
            try:
                got = ctx.runner.run(restore, timeout=COPY_TIMEOUT, env=env, stdin=fd)
            except RefusedError as exc:  # предел или не запустилась: прочесть не удалось
                raise RefusedError(f"копия снята, не прочитана: {exc}") from None
        if got.code:
            raise RefusedError(f"копия не читается: pg_restore — код {got.code} — запустить руками")
        ctx.files.rename(temp, where / "db.dump")
        kept, said = revision(ctx, env)
        ctx.files.write(where / "revision", kept.encode())
        ctx.files.write(where / "version", version_text(sha, live).encode())
    except BaseException as exc:
        with contextlib.suppress(OSError, RefusedError):
            ctx.files.remove_dir(where)
        if isinstance(exc, RefusedError) and not str(exc).startswith(COPY_REFUSALS):
            raise RefusedError(f"копия не снята: {exc}") from None
        raise
    # Новая — вне отбора: при часах назад её имя старше прежних. Копия — каталог с `db.dump`;
    # свой по имени без него — остаток оборванной копии: не считается и не снимается.
    mine = [n for n in ctx.files.names(root) if COPY_RE.fullmatch(n) and n != name]
    whole = sorted(n for n in mine if ctx.files.exists(root / n / "db.dump"))
    old = whole[: -(KEEP_COPIES - 1)]
    for stale in old:
        ctx.files.remove_dir(root / stale)
    broken = len(mine) - len(whole)
    rest = f"; каталогов без копии {broken} — разобрать руками" if broken else ""
    return name, f"{name}, {said}; старших копий снято {len(old)}{rest}"


def predeploy_copy(
    ctx: Context,
    rep: Report,
    sha: str,
    env: Mapping[str, str],
    config: Mapping[str, Any],
    done: list[str],
) -> str:
    """A188: тома нет — первый выкат; том есть, контейнера db нет — отказ до изменений; db не
    здоров — `compose start --wait` прежнего контейнера (без `up`: тот пересоздал бы db деревом
    нового SHA); затем копия. Ответ — имя каталога копии, у первого выката — пусто."""
    name = db_volume(config)
    volumes = ("docker", "volume", "ls", "--filter", f"name={name}", "--format", VOLUME_FORMAT)
    if not any(
        row.get("name") == name for row in docker_json(ctx.runner, volumes, "docker volume ls")
    ):
        rep.line("копия базы: базы нет — копии нет: первый выкат")
        return ""
    mine = our_containers(ctx)
    db = mine.get("db")
    if db is None:
        raise RefusedError(
            "том базы есть, контейнера db нет — поднять прежний db прежней версией и повторить up"
        )
    if not (db.running and db.health == "healthy"):
        if not db.running:  # запуск запущенного ничего не меняет
            done.append("запуск прежнего db для копии")
        start = ("start", "--wait", "--wait-timeout", f"{DB_TIMEOUT:g}", "db")
        try:
            started = ctx.runner.run((*compose_head(ctx), *start), timeout=DB_TIMEOUT + 30, env=env)
        except TimedOutError:
            started = Result(-1, "", "")
        if started.code:
            raise RefusedError(
                "копию снять нельзя: db не поднимается — docker compose logs db; ход — last"
            )
        rep.line(
            "db был остановлен — запущен прежний контейнер, здоров"
            if not db.running
            else "db ещё не был здоров — дождались здоровья прежнего контейнера"
        )
    live = {name: getattr(mine.get(svc), "image", "") for name, svc in SERVICES.items()}
    copy, said = take_copy(ctx, sha, env, live)
    rep.line(f"копия базы: {said}")
    return copy


#: db и redis — по дайджестам файла compose; скрипт ролей — команда README «Роли базы», как у
#: оракула (расхождение 9, L146): скрипт дерева на SHA — на входе `psql -f -`, а не путём привязки
#: в контейнере db: файл, привязанный одним файлом, запущенный контейнер после `git checkout`
#: видит прежним до перезапуска (проба 9, CI 46612673806).
#: Предел ролей — выше `lock_timeout` 120 с самого `roles.sql`: отказ по замку отвечает база
#: (решение ведущей 2026-12-01; план — 60 с).
BASE_TIMEOUT, ROLES_TIMEOUT = 180.0, 150.0
ROLES_SH = 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f -'
ROLES_SQL = "deploy/db/roles.sql"


def write_images(ctx: Context, refs: Sequence[str]) -> None:
    """Строки «пишет выкат» файла сервера — `<путь>@<дайджест>` backend и web; прочие строки —
    побайтно; запись — функцией файлов, 600. Имён или файла нет — отказ «env-init»; строку с
    отступом или иного вида замена не берёт — новый текст сверяется разбором до записи; файл не в
    UTF-8 — отказ до записи: чтение с заменой переписало бы прочие строки."""
    try:
        current = ctx.files.read(ctx.paths.env_file)[0]
    except FileNotFoundError:
        raise RefusedError("файла окружения нет — сначала env-init") from None
    except UnicodeDecodeError:
        raise RefusedError(f"{NOT_UTF8} и повторить up") from None
    if missing := [n for n in IMAGES if n not in parse_env(current, "файл окружения")]:
        raise RefusedError(f"в файле окружения нет имён: {', '.join(missing)} — env-init")
    lines = images_env(refs)
    new = replaced(current, lines)
    written = parse_env(new, "файл окружения")
    if odd := [name for name in IMAGES if written[name] != lines[name]]:
        why = "не заменились — отступ или иной вид строки: поправить руками и повторить up"
        raise RefusedError(f"строки {', '.join(odd)} в файле окружения {why}")
    ctx.files.write(ctx.paths.env_file, new.encode())


def roles_script(ctx: Context) -> bytes:
    """Скрипт ролей дерева на SHA — байтами, сразу после сверки дерева, до первой команды докера:
    на входе `psql` ровно байты файла, как у оракула (приёмка третьей к `4a85560`)."""
    try:
        return ctx.files.read_bytes(ctx.paths.service / ROLES_SQL)
    except FileNotFoundError:
        raise RefusedError(f"скрипта ролей нет в дереве: {ROLES_SQL}") from None


def raise_base(
    ctx: Context, rep: Report, env: Mapping[str, str], done: list[str], script: bytes
) -> None:
    """Строки образов → db и redis по дайджестам файла compose → скрипт ролей `script` на входе
    `psql`. Подъём db и redis — в списке сделанного до команды: отказ на нём может оставить след;
    строки и роли — после."""
    write_images(ctx, (env["BACKEND_IMAGE"], env["WEB_IMAGE"]))
    done.append("строки образов в файле сервера")
    rep.line("файл сервера: строки образов backend и web — по дайджесту")
    done.append("подъём db и redis")
    look = "docker compose ps и logs db redis"
    wait = ("up", "-d", "--no-build", "--wait", "--wait-timeout", f"{BASE_TIMEOUT:g}", "db")
    try:
        argv = (*compose_head(ctx), *wait, "redis")
        base = ctx.runner.run(argv, timeout=BASE_TIMEOUT + 30, env=env)
    except TimedOutError:
        raise RefusedError(f"db и redis не поднялись за {BASE_TIMEOUT:g} с — {look}") from None
    if base.code:
        raise RefusedError(f"db и redis не поднялись — код {base.code}: {look}")
    rep.line("db и redis: подняты, здоровы")
    fix = "запустить руками командой README «Роли базы»"
    roles = (*compose_head(ctx), "exec", "-T", "db", "sh", "-c", ROLES_SH)
    try:
        said = ctx.runner.run(roles, timeout=ROLES_TIMEOUT, env=env, stdin=script)
    except TimedOutError:
        raise RefusedError(f"скрипт ролей не уложился в {ROLES_TIMEOUT:g} с — {fix}") from None
    if said.code:
        raise RefusedError(f"скрипт ролей: код {said.code} — {fix}")
    done.append("скрипт ролей")
    rep.line("роли базы: сведены скриптом ролей")


#: Разовый migrate — тем же образом до пересоздания api, по имени с нашей приставкой; подъём —
#: `--wait` по проверкам здоровья compose. Пределы — план 6в-2а, срез 3. Журнал migrate на
#: сервере — journald с меткой наложения (`docker-compose.prod.yml`): после `run --rm` контейнера
#: нет, `docker compose logs migrate` его не покажет (приёмка третьей, решение ведущей 2026-12-01).
MIGRATE_NAME, MIGRATE_TIMEOUT, WAIT_TIMEOUT = ONE_OFF + "migrate", 300.0, 300.0
MIGRATE_LOG = "journalctl -t ai-geo-audit-migrate"


def raise_stack(
    ctx: Context, rep: Report, env: Mapping[str, str], done: list[str], copied: str
) -> None:
    """A190 (вторая строка): разовый migrate до пересоздания api — отказ называет migrate и код,
    подъёма нет: api прежний, копия на месте; на сигнале и пределе разовый контейнер снимается по
    имени. A194 (первая строка): `up -d --no-build --wait` без пересоздания того, что не менялось;
    migrate внутри — второй, пустой проход. В «сделано» — migrate после успеха (одна транзакция),
    подъём — до команды: её отказ может оставить след. Отказ migrate — по факту: есть ли прежний
    api и копия (`copied`; у первого выката нет ни того, ни другого)."""
    run = (*compose_head(ctx), "run", "--rm", "--name", MIGRATE_NAME, "migrate")
    try:
        ran = one_off(ctx, MIGRATE_NAME, run, env=env, timeout=MIGRATE_TIMEOUT)
    except TimedOutError:
        why = f"разовый migrate не уложился в {MIGRATE_TIMEOUT:g} с — контейнер снят"
        raise RefusedError(f"{why}; {MIGRATE_LOG}") from None
    except RefusedError as exc:  # не запустилась или не снята — шаг назван, как у копии
        raise RefusedError(f"разовый migrate: {exc}") from None
    left = left_behind(ctx, MIGRATE_NAME) if ran.code < 0 else ""  # сигнал: мог остаться
    if ran.code:
        copy = "копия на месте" if copied else "копии нет — первый выкат"
        why = f"разовый migrate: код {ran.code} — {api_kept(ctx)}, {copy}; {MIGRATE_LOG}"
        raise RefusedError(f"{why}; {left}" if left else why)
    done.append("разовый migrate")
    rep.line("разовый migrate: код 0")
    done.append("подъём стека")
    look = "docker compose ps и logs"
    wait = ("up", "-d", "--no-build", "--wait", "--wait-timeout", f"{WAIT_TIMEOUT:g}")
    try:
        raised = ctx.runner.run((*compose_head(ctx), *wait), timeout=WAIT_TIMEOUT + 30, env=env)
    except TimedOutError:
        why = f"стек не поднялся за {WAIT_TIMEOUT:g} с"
    except RefusedError as exc:  # не запустилась — шаг назван
        why = f"стек не поднялся: {exc}"
    else:
        why = f"стек не поднялся — код {raised.code}" if raised.code else ""
    if why:
        raise RefusedError(f"{why}: {api_state(ctx)} — {look}")
    rep.line("стек: поднят, здоров")


def api_kept(ctx: Context) -> str:
    """Прежний api после отказа migrate — по снимку: migrate падает до пересоздания api, а у
    первого выката api ещё нет."""
    try:
        api = our_containers(ctx).get("api")
    except RefusedError:
        return "состояние api не прочитано"
    return "api нет" if api is None else "api не пересоздан"


def api_state(ctx: Context) -> str:
    """Что с api после отказа подъёма — по снимку контейнеров, а не догадкой: при новом образе
    прежний api снят до прохода migrate, но упасть может и web при здоровом api (разведка 01.12)."""
    try:
        api = our_containers(ctx).get("api")
    except RefusedError:
        return "состояние api не прочитано"
    if api is None or not api.running:
        return "api не запущен"
    return f"api запущен, здоровье — {api.health}"


def checked_images(
    ctx: Context, rep: Report, args: argparse.Namespace, paths: Sequence[str], rehearsal: bool
) -> tuple[str, Snapshot, list[str], dict[str, Any]]:
    """Порядок A187 до копии: `deploy.py check` → снимок соседа → backend и web по метке SHA со
    сверкой дайджестов (на репетиции — метки прогона на машине) → db и redis, только если их нет
    → правила `--prod` в образе → разовый старт. Снимок соседа после — в конце `up` (A186):
    адреса, снимок до, ссылки и конфиг."""
    urls = preflight(ctx, rep, rehearsal).values.get("NEIGHBOR_HEALTH_URLS", "")
    before = neighbor_snapshot(ctx, urls)
    roles, digests = ("backend", "web"), (args.backend_digest, args.web_digest)
    if rehearsal:
        refs = [
            rehearsal_image(ctx, r, path, args.sha) for r, path in zip(roles, paths, strict=True)
        ]
        rep.line("образы backend и web: метки репетиции на машине, без реестра")
    else:
        refs = [
            pull_image(ctx, role, path, args.sha, digest)
            for role, path, digest in zip(roles, paths, digests, strict=True)
        ]
        rep.line("образы backend и web: скачаны по метке SHA, дайджесты сверены")
    raw, config = stack_config(ctx)
    rep.line(f"образы db и redis: {base_images(ctx, config)}")
    rep.line(f"правила --prod в образе: {prod_rules(ctx, refs[0], raw)}")
    start_and_tidy(ctx, rep, refs)
    return urls, before, refs, config


#: История выкатов (A420–A422; слово владельца 2026-12-02T09:17:54Z): файл в корне копий, строка —
#: каноническая запись JSON на исход `up` после первого изменения; читается первым шагом `up`.
DEPLOYED, REFUSED, BROKEN_OFF = "выкат", "отказ", "обрыв"
HISTORY_KEYS = {
    DEPLOYED: frozenset({"time", "outcome", "sha", "backend", "web", "copy", "revision"}),
    REFUSED: frozenset({"time", "outcome", "sha", "done", "why"}),
    BROKEN_OFF: frozenset({"time", "outcome", "sha", "done", "why"}),
}
STAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
#: Ревизия базы в строке «выкат» — что прочла сверка 4, вида имён `backend/migrations/versions`
#: (A541; решение ведущей 2026-12-03).
REVISION_RE = re.compile(r"\d{4}")
UNKNOWN_PREVIOUS = "прежний выкат — неизвестен: история не прочитана"


class HistoryError(RefusedError):
    """История выкатов не прочитана или не записана: своей строки «отказ» у отказа нет."""


def canonical(record: Mapping[str, Any]) -> str:
    """Строка истории — каноническая запись: одна запись — одни байты (решение ведущей
    2026-12-02)."""
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def not_read(what: str, number: int = 0) -> HistoryError:
    where = f", строка {number}" if number else ""
    return HistoryError(f"история выкатов не прочитана — {what}{where}; поправить руками")


def fields_fit(row: Mapping[str, Any], rehearsal: bool) -> bool:
    """Поля строки — ключи своего исхода и их вид (спека, In scope); образы — по дайджесту, метка —
    только на репетиции: пятое место границы расхождения 10."""
    outcome = row.get("outcome")
    if not isinstance(outcome, str) or frozenset(row) != HISTORY_KEYS.get(outcome, frozenset()):
        return False
    stamp, sha = row["time"], row["sha"]
    if not (isinstance(stamp, str) and STAMP_RE.fullmatch(stamp)):
        return False
    if not (isinstance(sha, str) and SHA_RE.fullmatch(sha)):
        return False
    if row["outcome"] != DEPLOYED:
        done = row["done"]
        texts = isinstance(done, list) and all(isinstance(item, str) for item in done)
        return texts and isinstance(row["why"], str)
    refs = all(
        isinstance(row[k], str) and image_fits(row[k], rehearsal) for k in ("backend", "web")
    )
    copy, revision = row["copy"], row["revision"]
    if not (isinstance(revision, str) and REVISION_RE.fullmatch(revision)):
        return False
    return refs and (copy is None or (isinstance(copy, str) and bool(COPY_RE.fullmatch(copy))))


def history_row(line: str, number: int, rehearsal: bool) -> dict[str, Any]:
    if not line:
        raise not_read("пустая строка", number)
    try:
        row = json.loads(line)
    except ValueError:
        raise not_read("не JSON", number) from None
    if not isinstance(row, dict) or not fields_fit(row, rehearsal):
        raise not_read("поля не того вида", number)
    if canonical(row) != f"{line}\n":
        raise not_read("не каноническая запись", number)
    return row


def read_history(ctx: Context, rehearsal: bool) -> list[dict[str, Any]]:
    """A422: история — строго: свой обычный файл, владелец root, 600, UTF-8, деление только по
    `\\n`, строка — каноническая запись своих полей; файла нет — выкатов не было. Строка с меткой
    читается только на репетиции."""
    try:
        text, info = ctx.files.read(ctx.paths.history)
    except FileNotFoundError:
        return []
    except UnicodeDecodeError:
        raise not_read("не UTF-8") from None
    except RefusedError as exc:  # не обычный файл или ссылка
        raise not_read(str(exc)) from None
    except OSError as exc:  # корень копий — не каталог и иное: вид, без пути
        raise not_read(type(exc).__name__) from None
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise not_read("права шире 600 — chmod 600")
    if info.st_uid != ctx.owner:
        raise not_read("владелец не root — chown root")
    *whole, rest = text.split("\n")
    if rest:
        raise not_read("нет перевода строки в конце", len(whole) + 1)
    return [history_row(line, number, rehearsal) for number, line in enumerate(whole, 1)]


def previous_line(rows: list[dict[str, Any]] | None) -> str:
    """Куда вернуть дерево (A187, строки 4–5): SHA последней строки «выкат»."""
    if rows is None:
        return UNKNOWN_PREVIOUS
    shas = [row["sha"] for row in rows if row["outcome"] == DEPLOYED]
    if not shas:
        return "прежнего выката нет"
    back = shlex.join(("git", "checkout", "--detach", shas[-1]))
    return f"прежний выкат — {shas[-1][:12]}; вернуть дерево — {back}"


def add_history(ctx: Context, record: Mapping[str, Any]) -> None:
    """Строка в конец истории: корень копий — 700 (первый выкат на чистой машине его заводит),
    запись — временным файлом и переименованием (L82), прежние строки — побайтно."""
    ctx.files.mkdir(ctx.paths.backups)
    try:
        before = ctx.files.read_bytes(ctx.paths.history)
    except FileNotFoundError:
        before = b""
    ctx.files.write(ctx.paths.history, before + canonical(record).encode())


def history_record(sha: str, outcome: str, **fields: Any) -> dict[str, Any]:
    return {"time": utc_stamp(), "outcome": outcome, "sha": sha, **fields}


def failure(exc: BaseException) -> str:
    """Вид сбоя записи: свой отказ — его словами, ошибка ОС — только вид (текст несёт путь)."""
    return str(exc) if isinstance(exc, RefusedError) else type(exc).__name__


def deploy_line(ctx: Context, record: Mapping[str, Any], rehearsal: bool) -> None:
    """A420: «выкат» — последним шагом удачного `up`; не записалась — отказ с готовой строкой для
    ручной дописи, код 1; «стек поднят» остаётся строкой выше. Строку, что `up` сам не прочтёт
    (метка вне репетиции), не пишет — и не предлагает дописать."""
    if not fields_fit(record, rehearsal):
        raise HistoryError("история не записана — поля не того вида")
    try:
        add_history(ctx, record)
    except (OSError, RefusedError) as exc:
        add = f"дописать руками в конец {ctx.paths.history} строку: {canonical(record)[:-1]}"
        raise HistoryError(f"история не записана — {failure(exc)}; {add}") from None


def stop_note(ctx: Context, rep: Report, record: Mapping[str, Any]) -> None:
    """A421: строка «отказ» или «обрыв»; не записалась — строкой к отказу, отказ — прежний."""
    try:
        add_history(ctx, record)
    except (OSError, RefusedError) as exc:
        rep.line(f"история не записана — {failure(exc)}")


def stop_lines(rep: Report, done: list[str], stop: str, previous: str) -> None:
    """Подсказка отказа и обрыва `up` — одним кодом: куда вернуть дерево — прежний выкат истории
    (A187, строки 4–5; A421), и что сделано, если изменения были."""
    rep.line(previous)
    if done:
        rep.line(f"{stop} после изменений: сделано — {'; '.join(done)}")


def cmd_up(ctx: Context, args: argparse.Namespace) -> int:
    """Выкат по полному SHA и дайджестам (A187): история — первым шагом (A422); вход, дерево и
    адрес `origin` — до первой команды докера; затем `deploy.py check`, образы, правила, разовый
    старт, копия базы (A188), строки образов в файле сервера, db и redis, скрипт ролей, разовый
    migrate (A190), подъём стека (A194), снимок выката соседа (A545) и сверка `verify` (A540);
    строка истории «выкат» с ревизией (A420, A541). Отказ и обрыв говорят, куда вернуть дерево,
    после изменений — что сделано и пишут строку истории (A421), отказ до изменений — что до
    изменений, — блок знает, где стоит, а сбой скрипта не знает (L205); след на машине — без «не
    тронуты»."""
    with session(ctx, "up") as rep:
        done: list[str] = []
        known: list[dict[str, Any]] | None = None
        rehearsal = rehearsal_on(args)
        try:
            known = read_history(ctx, rehearsal)
            up_input(args, rehearsal)
            tree_on(ctx, args.sha)
            script = roles_script(ctx)
            paths = image_paths(git(ctx, "remote", "get-url", "origin"))  # \n убирает urlsplit
            said = "репетиция без дайджестов" if rehearsal else "оба дайджеста"
            rep.line(f"вход сверен: SHA, {said}, дерево на SHA, адрес origin")
            urls, before, refs, config = checked_images(ctx, rep, args, paths, rehearsal)
            env = images_env(refs)
            copied = predeploy_copy(ctx, rep, args.sha, env, config, done)
            raise_base(ctx, rep, env, done, script)
            raise_stack(ctx, rep, env, done, copied)
            now = neighbor_snapshot(ctx, urls)
            after = compare(before, now)
            line = f"снимок соседа за up: {after.line.removeprefix('снимок соседа: ')}"
            if after.red:
                raise RefusedError(line)
            rep.line(line)
            write_neighbor(ctx, now)  # A545: до сверки
            server = read_env(ctx.files, ctx.paths.env_file)  # строки образов уже в файле
            red, revision = verify_lines(ctx, rep, server, rehearsal)  # замок — свой, взят
            if red:  # A540: после изменений — отказ, стек не снимается
                raise RefusedError(f"стек поднят, сверка красная: {', '.join(red)}")
            rep.line("стек поднят, сверка — ок")
            ours = {"backend": refs[0], "web": refs[1], "copy": copied or None}
            record = history_record(args.sha, DEPLOYED, revision=revision, **ours)  # A541
            deploy_line(ctx, record, rehearsal)
        except RefusedError as exc:
            if done and not isinstance(exc, HistoryError):
                why = {"done": list(done), "why": str(exc)}
                stop_note(ctx, rep, history_record(args.sha, REFUSED, **why))
            stop_lines(rep, done, "отказ", previous_line(known))
            if not done and not isinstance(exc, LeftoverError):
                rep.line("отказ до изменений: стек и файл сервера не тронуты")
            raise
        except KeyboardInterrupt:  # «итога» у сессии на обрыве нет ни у одной команды (с 6а)
            if done:  # до изменений обрыв подсказки не даёт
                why = {"done": list(done), "why": BROKEN_OFF}
                stop_note(ctx, rep, history_record(args.sha, BROKEN_OFF, **why))
                stop_lines(rep, done, "обрыв", previous_line(known))
            raise
    return 0


#: Наши контейнеры — отдельным форматом и только по их Id: окружение, Id образа, исход; снимок
#: всех контейнеров — по-прежнему без окружения (`INSPECT_FORMAT`, A183).
OURS_FORMAT = (
    '{"id":{{json .Id}},"env":{{json .Config.Env}},"image":{{json .Image}},'
    '"exit":{{json .State.ExitCode}},"status":{{json .State.Status}}}'
)
#: Режим боевого выката у api и migrate (A190): литералы файла compose, не значения сервера.
MODE_ENV, MODE_SERVICES = {"APP_ENV": "prod", "LOG_FORMAT": "json"}, ("api", "migrate")
#: `alembic heads` образа backend — разовый контейнер без сети, без файла сервера, только для
#: чтения, образ — только с машины (проба А 2026-12-03T12:46Z): строки «(head)» считает сверка, код
#: у двух голов — 0.
HEADS_NAME, HEAD_RE = f"{ONE_OFF}heads", re.compile(r"(\S+) \(head\)")
#: Значение целиком — одна переменная `${ИМЯ…}`: только у таких сырое значение файла сервера
#: сравнимо с окружением (решение ведущей 2026-12-04).
WHOLE_RE = re.compile(r"\$\{(\w+)[^}]*\}")
#: Петля на хосте для `WEB_PORT` (A193, первая строка).
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "[::1]"})
#: Разбор файла сервера compose отдал контейнеру не сырое значение (решение ведущей 2026-12-04,
#: местная проба Г 2026-12-04T08:40Z).
OTHERWISE = "compose читает иначе — `$`, кавычки, края или ` #`: поправь значение в файле"
UNEQUAL = "не совпадает с файлом сервера — нужен `up`"
#: Так docker пишет привязку «на всех адресах» без адреса.
ALL_HOSTS = "0.0.0.0"
#: Ключ снимка выката — 16 знаков sha256 имени, как у `neighbor_snapshot`.
SNAP_KEY_RE = re.compile(r"[0-9a-f]{16}")


class Ours(NamedTuple):
    """Наш контейнер для сверки по Id: окружение — только в памяти, не в журнал и не в вывод."""

    env: dict[str, str]
    image: str
    exit: int
    status: str


def ours_inspected(ctx: Context, found: Mapping[str, Container]) -> dict[str, Ours]:
    """Окружение, Id образа и исход наших контейнеров — по их Id, сервис → запись."""
    if not found:
        return {}
    ids = [item.id for item in found.values()]
    done = ctx.runner.run(("docker", "container", "inspect", "--format", OURS_FORMAT, *ids))
    if done.code:
        raise RefusedError(f"docker container inspect: код {done.code} — запустить руками")
    try:
        rows = [json.loads(line) for line in done.out.splitlines() if line.strip()]
        by_id = {
            str(row["id"]): Ours(
                {n: v for n, _, v in (str(item).partition("=") for item in row["env"] or [])},
                str(row["image"]),
                int(row["exit"]),
                str(row["status"]),
            )
            for row in rows
        }
        return {service: by_id[item.id] for service, item in found.items()}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise RefusedError(
            "ответ docker container inspect не разобран — сверить версию docker с записями тестов"
        ) from None


def stack_values(ctx: Context, images: Env) -> dict[str, Any]:
    """Сервисы итогового конфига с подстановками: файл сервера compose читает сам — `.env`
    каталога проекта, образы — окружением, как у `up`; ответ только в памяти, в ход — имена
    (A183)."""
    done = ctx.runner.run((*compose_head(ctx), "config", "--format", "json"), env=images)
    if done.code:
        raise RefusedError(f"docker compose config: код {done.code} — запустить руками")
    config = parsed(done.out)
    if not isinstance(config, dict) or not isinstance(config.get("services"), dict):
        raise RefusedError("ответ docker compose config не разобран — сверить с записями тестов")
    return dict(config["services"])


def environment(item: Mapping[str, Any]) -> dict[str, str]:
    """`environment` сервиса конфига — карта; форма списка «ИМЯ=значение» — тоже (L52)."""
    env = item.get("environment") or {}
    if isinstance(env, list):
        return {n: v for n, _, v in (str(row).partition("=") for row in env)}
    return {str(name): "" if value is None else str(value) for name, value in env.items()}


def unescaped(value: str) -> str:
    """Значение итогового конфига: ответ `config --format json` удваивает `$` (проба Г)."""
    return value.replace("$$", "$")


def file_names(raw: Mapping[str, Any]) -> dict[str, dict[str, tuple[tuple[str, ...], bool]]]:
    """Карта сверки 6 из конфига без подстановок (`stack_config`): сервис → переменная
    контейнера → имена файла сервера по `VARIABLE_RE` и «значение целиком — одно `${ИМЯ…}`»;
    литерал — имён нет (решение ведущей 2026-12-03)."""
    return {
        service: {
            var: (
                tuple(dict.fromkeys(m[0] or m[3] for m in VARIABLE_RE.findall(value))),
                bool(WHOLE_RE.fullmatch(value)),
            )
            for var, value in environment(item or {}).items()
        }
        for service, item in raw.items()
    }


def digest(value: str) -> str:
    """Отпечаток значения — только в процессе: не печатается и не пишется (A183)."""
    return hashlib.sha256(value.encode()).hexdigest()


def health_check(services: Mapping[str, Any], found: Mapping[str, Container]) -> Line:
    """Сверка 1 (A190): сервисы с проверкой здоровья без `disable` — из итогового конфига, не
    списком в коде; каждый запущен и `healthy`."""
    want = [
        name
        for name, item in sorted(services.items())
        if (check := (item or {}).get("healthcheck")) and not check.get("disable")
    ]
    reasons = [
        f"{name} — {found[name].health}" if name in found else f"{name} — нет контейнера"
        for name in want
        if name not in found or found[name].health != "healthy"
    ]
    return verdict("здоровье", reasons, f"ок — здоровы {len(want)} из {len(want)}")


def migrate_check(live: Mapping[str, Ours]) -> Line:
    """Сверка 2 (A190): контейнер migrate стека вышел с кодом 0."""
    if "migrate" not in live:
        return verdict("migrate", ["контейнера migrate нет"])
    item = live["migrate"]
    if item.status != "exited":
        return verdict("migrate", [f"не вышел — {item.status}"])
    return verdict("migrate", [f"вышел с кодом {item.exit}"] if item.exit else [])


def image_check(
    ctx: Context,
    services: Mapping[str, Any],
    live: Mapping[str, Ours],
    rehearsal: bool,
) -> Line:
    """Сверка 3 (A190; A544): Id образа каждого нашего контейнера — Id образа по ссылке
    итогового конфига; ссылка — по дайджесту, метка — только в репетиции."""
    reasons = []
    for service, item in sorted(live.items()):
        ref = str((services.get(service) or {}).get("image", ""))
        if not image_fits(ref, rehearsal):
            reasons.append(f"у {service} ссылка образа не по дайджесту")
            continue
        done = ctx.runner.run(("docker", "image", "inspect", "--format", "{{.Id}}", ref))
        if done.code or done.out.strip() != item.image:
            reasons.append(f"у {service} Id образа — не образ по ссылке конфига")
    return verdict("образы", reasons)


def revision_check(ctx: Context, services: Mapping[str, Any], images: Env) -> Line:
    """Сверка 4 (A190): `alembic_version` через сокет db против `alembic heads` образа backend —
    голова ровно одна; не прочитано, голов не одна или ответ пуст — красная."""
    text, said = revision(ctx, images)
    ref = str((services.get("migrate") or {}).get("image", ""))
    flags = ("--rm", "--pull", "never", "--network", "none", "--read-only", "--name", HEADS_NAME)
    done = one_off(ctx, HEADS_NAME, ("docker", "run", *flags, ref, "alembic", "heads"))
    heads = [] if done.code else HEAD_RE.findall(done.out)
    read = text != "не прочитана\n"
    reasons = [] if read else [said]
    if done.code:
        reasons.append(f"alembic heads: код {done.code}")
    elif len(heads) != 1:
        reasons.append(f"голов в образе {len(heads)} — нужна одна")
    elif read and text.split() != heads:
        reasons.append("ревизия базы не равна heads образа")
    return verdict("ревизия", reasons, f"ок — {heads[0]}" if not reasons else "ок")


def mode_check(live: Mapping[str, Ours]) -> Line:
    """Сверка 5 (A190): у api и migrate `APP_ENV=prod` и `LOG_FORMAT=json`."""
    reasons = [
        f"у {service} нет {name}={value}"
        for service in MODE_SERVICES
        for name, value in MODE_ENV.items()
        if (live[service].env.get(name) if service in live else None) != value
    ]
    return verdict("режим", reasons)


def env_check(
    services: Mapping[str, Any],
    names: Mapping[str, Mapping[str, tuple[tuple[str, ...], bool]]],
    live: Mapping[str, Ours],
    values: Env,
    owners: Sequence[str],
) -> tuple[Line, list[str]]:
    """Сверка 6 (A191): отпечаток значения итогового конфига против окружения контейнера, имя —
    файла сервера. У имён «задаёт владелец», что доходят до api целым `${ИМЯ…}`, — ещё сырое
    значение файла против окружения api: равно — строка «<ИМЯ> дошёл до api», нет — compose читает
    файл иначе (три исхода — решение ведущей 2026-12-04)."""
    reasons: list[str] = []
    reached: set[str] = set()
    for service, item in sorted(live.items()):
        mapped = names.get(service, {})
        for var, value in sorted(environment(services.get(service) or {}).items()):
            own, whole = mapped.get(var, ((), False))
            have = item.env.get(var)
            if have is None or digest(unescaped(value)) != digest(have):
                why = f"{', '.join(own)} {UNEQUAL}" if own else f"{var} не совпадает с конфигом"
                reasons.append(f"у {service} значение {why}")
            elif service == "api" and whole and own[0] in owners and own[0] in values:
                if digest(values[own[0]]) == digest(have):
                    reached.add(own[0])
                else:
                    reasons.append(f"у api значение {own[0]} в файле сервера {OTHERWISE}")
    lines = [f"{name} дошёл до api" for name in owners if name in reached]
    return verdict("окружение", reasons), lines


def ss_rows(runner: Runner) -> list[tuple[str, str]]:
    """Слушающие адреса машины (`ss -ltnH`): адрес и порт — четвёртое поле, ширина плавает."""
    done = runner.run(("ss", "-ltnH"))
    if done.code:
        raise RefusedError(f"ss: код {done.code} — запустить руками")
    rows = [row.split() for row in done.out.splitlines() if row.strip()]
    parts = (row[3].rpartition(":") if len(row) > 3 else ("", "", "") for row in rows)
    pairs = [(host, port) for host, _sep, port in parts]
    if not all(PORT_RE.fullmatch(port) for _host, port in pairs):
        raise RefusedError("ответ ss не разобран — сверить с записями тестов")
    return pairs


def port_check(ctx: Context, found: Mapping[str, Container], web_port: str) -> Line:
    """Сверка 7 (A193, первая строка): порт опубликован только у web — на `127.0.0.1` и
    `WEB_PORT`; на хосте `WEB_PORT` слушает только петля; не слушает никто — красная."""
    reasons = []
    for service, item in sorted(found.items()):
        binds = [
            bind
            for rows in item.ports.values()
            if isinstance(rows, list)
            for bind in rows
            if isinstance(bind, dict)
        ]
        if service != "web":
            reasons += [f"у {service} опубликован порт"] if binds else []
            continue
        reasons += [] if binds else ["у web порт не опубликован"]
        for bind in binds:
            host = str(bind.get("HostIp") or ALL_HOSTS)
            reasons += [] if host == "127.0.0.1" else [f"web опубликован на {host}"]
            reasons += [] if str(bind.get("HostPort")) == web_port else ["web — не на WEB_PORT"]
    hosts = [host for host, port in ss_rows(ctx.runner) if port == web_port]
    reasons += [] if hosts else ["WEB_PORT никто не слушает"]
    reasons += [f"WEB_PORT слушает {host}" for host in hosts if host not in LOOPBACK_HOSTS]
    return verdict("порты", reasons)


def tree_check(ctx: Context) -> Line:
    """Сверка 8 (A183, вторая строка): `git status --porcelain` в каталоге сервера — пусто."""
    changed = [row[3:] for row in git(ctx, "status", "--porcelain").splitlines()]
    reasons = [f"правки: {', '.join(changed)}"] if changed else []
    return verdict("дерево", reasons, "ок — правок нет")


class SnapshotError(RefusedError):
    """Снимок выката соседа не прочитан."""


def neighbor_record(snap: Snapshot) -> dict[str, Any]:
    """Запись снимка выката (A545): по sha256 имени — Id, `StartedAt`, `RestartCount`, здоровье;
    коды — по номеру адреса; имён, адресов и отпечатков значений нет."""
    return {"codes": list(snap.codes), "seen": {key: list(row) for key, row in snap.seen.items()}}


def write_neighbor(ctx: Context, snap: Snapshot) -> None:
    """Снимок выката — временным файлом 600 и `os.replace` (`Files.write`)."""
    ctx.files.write(ctx.paths.neighbor, canonical(neighbor_record(snap)).encode())


def snapshot_fits(raw: Any) -> bool:
    """Поля снимка выката — свои и своего вида."""
    if not isinstance(raw, dict) or set(raw) != {"codes", "seen"}:
        return False
    codes, seen = raw["codes"], raw["seen"]
    if not isinstance(codes, list) or not all(type(c) is int for c in codes):
        return False
    return isinstance(seen, dict) and all(
        SNAP_KEY_RE.fullmatch(key)
        and isinstance(row, list)
        and len(row) == len(SNAPSHOT_FIELDS)
        and isinstance(row[0], str)
        and isinstance(row[1], str)
        and type(row[2]) is int
        and isinstance(row[3], str)
        for key, row in seen.items()
    )


def read_neighbor(ctx: Context) -> Snapshot | None:
    """Снимок выката — строго, как история (A422): свой обычный файл, владелец — тот же, 600,
    UTF-8, каноническая запись своих полей; файла нет — `None`."""
    try:
        text, info = ctx.files.read(ctx.paths.neighbor)
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise SnapshotError("не UTF-8") from None
    except RefusedError as exc:  # не обычный файл или ссылка
        raise SnapshotError(str(exc)) from None
    except OSError as exc:
        raise SnapshotError(type(exc).__name__) from None
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise SnapshotError("права шире 600 — chmod 600")
    if info.st_uid != ctx.owner:
        raise SnapshotError("владелец не root — chown root")
    try:
        raw = json.loads(text)
    except ValueError:
        raise SnapshotError("не JSON") from None
    if not snapshot_fits(raw):
        raise SnapshotError("поля не того вида")
    if canonical(raw) != text:
        raise SnapshotError("не каноническая запись")
    seen = {key: (row[0], row[1], row[2], row[3]) for key, row in raw["seen"].items()}
    return Snapshot(seen, tuple(raw["codes"]))


def neighbor_check(ctx: Context, urls: str, start: Snapshot) -> tuple[Line, str]:
    """Сверка 9 (A186, первая строка; A545): сосед конца сверки против снимка выката; строка
    хода — подписанным текстом."""
    end = neighbor_snapshot(ctx, urls)
    try:
        saved = read_neighbor(ctx)
    except SnapshotError as exc:
        text = f"снимок выката не прочитан — {exc}"
        return ("сосед", text, True), text
    if saved is None:
        found = compare(start, end)
        text = f"снимка выката нет — сосед сверен за время verify; {found.line}"
    elif len(saved.codes) != len(end.codes):
        found = compare(Snapshot(saved.seen, start.codes), end)
        text = f"адресов соседа другое число — коды сверены за время verify; {found.line}"
    else:
        found = compare(saved, end)
        text = found.line.replace("снимок соседа:", "снимок соседа с выката:", 1)
    return ("сосед", text, found.red), text


def verify_lines(ctx: Context, rep: Report, env: EnvFile, rehearsal: bool) -> tuple[list[str], str]:
    """Девять сверок `verify` (6в-3) — строки в ход, без своей сессии: `cmd_verify` оборачивает
    её в `session`, `cmd_up` зовёт внутри своей и замок заново не берёт; только читает.
    Возвращает темы красных строк и ревизию базы, что прочла сверка 4 (A541; красная — пусто)."""
    urls = env.values.get("NEIGHBOR_HEALTH_URLS", "")
    start = neighbor_snapshot(ctx, urls)
    images = images_env([env.values.get(name, "") for name in IMAGES])
    services, raw = stack_values(ctx, images), stack_config(ctx)[1]["services"]
    found = our_containers(ctx)
    live = ours_inspected(ctx, found)
    owners = marked(server_block(ctx.files, ctx.paths), BY_OWNER)
    environ, reached = env_check(services, file_names(raw), live, env.values, owners)
    lines = [
        health_check(services, found),
        migrate_check(live),
        image_check(ctx, services, live, rehearsal),
        revision_check(ctx, services, images),
        mode_check(live),
        environ,
        port_check(ctx, found, env.values.get("WEB_PORT", "")),
        tree_check(ctx),
    ]
    for topic, text, _bad in lines:
        rep.line(f"{topic}: {text}")
        for line in reached if topic == "окружение" else ():
            rep.line(line)
    neighbor, shown = neighbor_check(ctx, urls, start)
    rep.line(shown)
    lines.append(neighbor)
    red = [topic for topic, _text, bad in lines if bad]
    rep.line(f"сверено строк: {len(lines)}, красных: {len(red)}")
    said = next((text for topic, text, bad in lines if topic == "ревизия" and not bad), "")
    return red, said.removeprefix("ок — ")


def cmd_verify(ctx: Context, args: argparse.Namespace) -> int:
    """`verify` (6в-3): девять сверок стека после выката; только читает; замок — тот же, что у
    `up`: во время чужого выката — отказ сразу. Репетиция — только на машине джобы CI, иначе
    отказ до первой команды (A544)."""
    with session(ctx, "verify") as rep:
        rehearsal = rehearsal_on(args)
        if args.rehearsal and not rehearsal:
            raise RefusedError("вход: режим репетиции — только на машине джобы CI")
        env = read_env(ctx.files, ctx.paths.env_file)
        red, _revision = verify_lines(ctx, rep, env, rehearsal)
        if red:
            raise RefusedError(f"сверка красная: {', '.join(red)} — нужен `up` или разбор")
    return 0


COMMANDS: dict[str, tuple[Callable[[Context, argparse.Namespace], int], str]] = {
    "check": (
        cmd_check,
        "предполётная проверка: файл сервера, имена, порт, подсеть, ресурсы, журнал",
    ),
    "last": (cmd_last, "последний журнал хода и идёт ли выкат"),
    "verify": (
        cmd_verify,
        "сверка выката: здоровье, migrate, образы, ревизия, режим, окружение, порты, дерево, сосед",
    ),
    "env-init": (cmd_env_init, "файл окружения сервера, мастер-ключ и каталог входящих"),
    "put-secret": (cmd_put_secret, "секреты владельца из входящего файла в файл сервера"),
    "up": (
        cmd_up,
        "выкат по полному SHA и дайджестам: копия базы, строки образов, db и redis, migrate, "
        "подъём стека и сверка",
    ),
}
#: Аргументы команд: имя (`--…` — флаг, без него — позиционный) и что это.
ARGUMENTS: dict[str, tuple[tuple[str, str], ...]] = {
    "put-secret": (("file", "входящий файл из каталога входящих"),),
    "verify": (("--rehearsal", "репетиция на машине джобы CI: метка образа прогона"),),
    "up": (
        ("sha", "полный SHA выката — 40 знаков hex"),
        ("--backend-digest", "дайджест образа backend из итога публикации"),
        ("--web-digest", "дайджест образа web из итога публикации"),
        ("--rehearsal", "репетиция на машине джобы CI: образы прогона по метке SHA, без реестра"),
    ),
}
#: Флаги без значения.
SWITCHES = frozenset({"--rehearsal"})


def main(argv: Sequence[str] | None = None, ctx: Context | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deploy.py", description="Выкат AI GEO Audit")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (_command, summary) in COMMANDS.items():
        sub = commands.add_parser(name, help=summary)
        for argument, about in ARGUMENTS.get(name, ()):
            if argument in SWITCHES:
                sub.add_argument(argument, help=about, action="store_true")
            else:
                sub.add_argument(argument, help=about)
    args = parser.parse_args(argv)
    try:
        return COMMANDS[args.command][0](ctx or Context(), args)
    except RefusedError as exc:
        if not exc.reported:
            with contextlib.suppress(OSError, ValueError):
                print(f"отказ: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # текст чужой ошибки может нести значение (A183): только её вид
        with contextlib.suppress(OSError, ValueError):
            print(f"сбой скрипта: {type(exc).__name__}; ход — last", file=sys.stderr)
        return 1


def entry(argv: Sequence[str] | None = None, ctx: Context | None = None) -> int:
    """Вход с терминала: обрыв связи (SIGHUP) шаг не роняет."""
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    return main(argv, ctx)


if __name__ == "__main__":
    sys.exit(entry())
