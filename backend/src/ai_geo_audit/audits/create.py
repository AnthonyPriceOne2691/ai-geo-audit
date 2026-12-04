"""Создание аудита (Ч3.1): своя транзакция под замком `AUDIT_START`, исход значением.

Порядок спеки: в начатой транзакции — отказ до замка, её не трогаем; ввод — функциями Ч3.1а до
запроса к базе; первыми запросами — предел ожидания и замок; под замком — пары из настройки,
активная редакция, версия набора `FOR SHARE` с `populate_existing`, сверка пары «версия —
редакция» `codes_of`, поиск «такого же» столбцами, вставка «в очереди» и явная фиксация. Код 55P03
на замке и на любом запросе работы — отказ «другая запись»; сбой до фиксации — «аудит не создан»,
на фиксации — `rollback()` и «мог быть создан». Тексты исключений базы, драйвера и кодека в отказы
и сбои не идут (L57). Уровень — READ COMMITTED, умолчание базы: под REPEATABLE READ снимок взял бы
первый запрос до ожидания замка, и поиск не увидел бы аудит первого (L246).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, NamedTuple, cast

from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from ai_geo_audit.audits.domain import AuditRefusedError, display
from ai_geo_audit.audits.models import ACTIVE, WORDS, Audit, AuditStatus
from ai_geo_audit.audits.params import Params, check_locale, check_params
from ai_geo_audit.reference.models import ReferenceRevision
from ai_geo_audit.reference.store import NOT_LOADED, NotLoadedError, active_revision
from ai_geo_audit.sets import service
from ai_geo_audit.sets.models import CheckSet, CheckSetVersion, VersionStatus
from ai_geo_audit.settings import values
from ai_geo_audit.storage import locks

#: Предел ожидания замка и строки версии, с — константа без настройки: правка — через ревью.
LOCK_WAIT_SECONDS = 10
_LOCK_NOT_AVAILABLE: Final = "55P03"
NOT_FRESH: Final = "создание аудита — с новой транзакции: закройте начатую и повторите"
BUSY: Final = "аудиты сейчас пишет другая запись: ждали {} с — повторите позже"
NO_SET: Final = "версия набора не выбрана — выберите набор"
BAD_LOCALES: Final = (
    "список стран и языков в настройках не годится — его поправит Админ в настройках"
)
NOT_ACTIVE: Final = (
    "набор «{}», версия {} уже не активна — перечитайте наборы и выберите набор снова"
)
OTHER_REVISION: Final = "опубликуйте версию набора под редакцию {} или возьмите встроенный"
OFF_CATALOG: Final = (
    "код метрики или проверки выдачи вне каталога сервиса — опубликуйте версию набора без него"
    " или возьмите встроенный"
)
CREATED: Final = "создан: № {}, {}"
SAME: Final = "такой же аудит уже идёт: № {}, {}, {}"
WRITE_FAILED: Final = "сбой записи: {} — аудит не создан, повторите"
COMMIT_FAILED: Final = (
    "сбой на фиксации: {} — аудит мог быть создан; перечитайте аудиты перед повтором"
)
#: Своя строка создания по причине: начало строк `codes_of` — шаблоны из main, до места числа.
REASONS: Final = (
    ((service.NOT_IN_REVISION,), OTHER_REVISION),
    ((service.NO_METRIC, service.NO_ANSWER), OFF_CATALOG),
)


class AuditWriteError(RuntimeError):
    """Сбой до фиксации: транзакция откатилась, аудит не создан."""


class AuditCommitError(RuntimeError):
    """Сбой на фиксации: аудит мог быть создан — перечитать аудиты перед повтором."""


class Created(NamedTuple):
    """Исход создания: номер аудита, его статус, слова исхода, записан ли."""

    number: int
    status: AuditStatus
    words: str
    written: bool


async def create_audit(
    session: AsyncSession, raw: Mapping[str, object], *, set_version_id: object
) -> Created:
    """Аудит «в очереди» по вводу человека и версии набора — порядок спеки. Создан — фиксация;
    «такой же» — исход без записи и откат; отказ — `AuditRefusedError` и откат; сбой —
    `AuditWriteError` или `AuditCommitError`. После любого исхода, кроме отказа в начатой
    транзакции, сессия не в транзакции и замка `AUDIT_START` у неё нет."""
    if session.in_transaction():
        raise AuditRefusedError(NOT_FRESH)
    params = check_params(raw)
    if type(set_version_id) is not int:
        raise AuditRefusedError(NO_SET)
    try:
        outcome = await _work(session, params, set_version_id)
    except AuditRefusedError:
        await session.rollback()
        raise
    except Exception as failure:
        await session.rollback()
        raise _failure(failure) from None
    if not outcome.written:
        await session.rollback()
        return outcome
    try:
        await session.commit()
    except Exception as failure:
        await session.rollback()
        raise AuditCommitError(COMMIT_FAILED.format(type(failure).__name__)) from None
    return outcome


async def _work(session: AsyncSession, params: Params, version_id: int) -> Created:
    """Шаги под замком по порядку спеки: версия и пара читаются раньше поиска такого же."""
    await _lock(session)
    params = await _locale(session, params)
    revision = await _revision(session)
    version = await _version(session, version_id)
    await _pair(session, version.id, revision)
    same = await _same(session, params)
    if same is not None:
        return same
    number, status = await insert_audit(session, params, version_id, revision.id)
    return Created(number, status, CREATED.format(number, WORDS[status]), written=True)


async def _lock(session: AsyncSession) -> None:
    """Первые запросы транзакции: предел ожидания на сервере и замок `AUDIT_START`."""
    setting = text("SELECT set_config('lock_timeout', :value, true)")
    await session.execute(setting, {"value": f"{LOCK_WAIT_SECONDS}s"})
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": locks.AUDIT_START})


async def _locale(session: AsyncSession, params: Params) -> Params:
    """Пара страны и языка против списка из настройки под замком; негодный список — отказ."""
    try:
        found = await values.current(session, "audit_locales")
    except values.SettingInvalid:
        raise AuditRefusedError(BAD_LOCALES) from None
    # значение проверил реестр настроек: список пар «страна, язык»
    return check_locale(params, cast("list[list[str]]", found.value))


async def _revision(session: AsyncSession) -> ReferenceRevision:
    try:
        return await active_revision(session)
    except NotLoadedError:
        raise AuditRefusedError(NOT_LOADED) from None


async def _version(session: AsyncSession, version_id: int) -> CheckSetVersion:
    """Версия набора — только активная: строка `FOR SHARE` (публикация и архив ждут фиксацию
    создания), статус — из базы, а не из карты сессии (`populate_existing`). Объект держит
    вызывающий: `codes_of` берёт его же из карты сессии."""
    query = (
        select(CheckSetVersion, CheckSet.name)
        .join(CheckSet, CheckSet.id == CheckSetVersion.set_id)
        .where(CheckSetVersion.id == version_id)
        .with_for_update(read=True, of=CheckSetVersion)
        .execution_options(populate_existing=True)
    )
    found = (await session.execute(query)).first()
    if found is None:
        raise AuditRefusedError(service.NO_VERSION.format(version_id))
    version, name = found
    if version.status == VersionStatus.DRAFT:
        raise AuditRefusedError(service.DRAFT.format(name, version.number))
    if version.status != VersionStatus.ACTIVE:
        raise AuditRefusedError(NOT_ACTIVE.format(name, version.number))
    return version


async def _pair(session: AsyncSession, version_id: int, revision: ReferenceRevision) -> None:
    """Коды версии — в активной редакции и в каталогах кода: строки `codes_of` как есть и своя
    строка создания на каждую причину."""
    try:
        await service.codes_of(session, version_id, revision.id)
    except service.SetRefusedError as refusal:
        lines = str(refusal).split("\n")
        found = [
            reason.format(revision.number)
            for templates, reason in REASONS
            if any(line.startswith(tuple(t.split("{}")[0] for t in templates)) for line in lines)
        ]
        raise AuditRefusedError("\n".join([*lines, *found])) from None


async def _same(session: AsyncSession, params: Params) -> Created | None:
    """Незаконченный аудит той же тройки — столбцами из базы, без карты сессии."""
    query = select(Audit.id, Audit.status, Audit.domain).where(
        Audit.domain == params.domain,
        Audit.language == params.language,
        Audit.country == params.country,
        Audit.status.in_(ACTIVE),
    )
    found = (await session.execute(query)).first()
    if found is None:
        return None
    number, status, domain = found
    return Created(number, status, SAME.format(number, WORDS[status], display(domain)), False)


async def insert_audit(
    session: AsyncSession, params: Params, version_id: int, revision_id: int
) -> tuple[int, AuditStatus]:
    """Вставка аудита «в очереди» — номер и статус из базы; точка подмены сбоя записи (A363).
    Колонки — поля `Params` под теми же именами, кроме пометок домена."""
    columns = params._asdict()
    del columns["notes"]
    new = insert(Audit).values(
        **columns, check_set_version_id=version_id, reference_revision_id=revision_id
    )
    number, status = (await session.execute(new.returning(Audit.id, Audit.status))).one()
    return number, status


def _failure(failure: Exception) -> AuditRefusedError | AuditWriteError:
    """55P03 на замке или на строке версии — отказ «другая запись»; иное — «аудит не создан»."""
    sqlstate = getattr(failure.orig, "sqlstate", None) if isinstance(failure, DBAPIError) else None
    if sqlstate == _LOCK_NOT_AVAILABLE:
        return AuditRefusedError(BUSY.format(LOCK_WAIT_SECONDS))
    return AuditWriteError(WRITE_FAILED.format(type(failure).__name__))
