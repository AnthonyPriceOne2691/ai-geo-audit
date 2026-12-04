"""Скрипт выката, режим репетиции `deploy.py up --rehearsal` (Ч1.6в-2б, срез 2; срез 4 плана
6в-2а): A400 — репетиция только на машине джобы CI; расхождение 10 — метка `docker tag` образа
прогона вместо дайджеста только при `--rehearsal` и `GITHUB_ACTIONS=true`: обе стороны границы в
четырёх местах — вход `up`, образы backend и web, строки образов файла сервера в `check` внутри
`up`, команда `check` — и в пятом, строке истории «выкат» (A420, A422). Машина — подставной
исполнитель с записями проб (`deploy_records`); без Docker и без сети."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import deploy_records as rec
import pytest
from deploy_fakes import server_values, tool, write_env
from test_deploy_history import PREVIOUS, UNKNOWN, deployed, history, lines, seed
from test_deploy_raise import FIRST, stack_ctx
from test_deploy_up import END, GOOD, NO_DIGEST, PATH, PINNED, TAGGED, UNTOUCHED, rows, up

#: Репетиция — флаг без дайджестов: образы прогона под метками `<путь>:<SHA>` (проба 1 6в-2а).
REHEARSAL = (rec.SHA, "--rehearsal")
OFF_CI = "режим репетиции — только на машине джобы CI"
NOT_NEEDED = "{} на репетиции не нужен — образы прогона по метке SHA; по реестру — 6в-5"
INPUT = "вход сверен: SHA, репетиция без дайджестов, дерево на SHA, адрес origin"
BY_LABEL = "образы backend и web: метки репетиции на машине, без реестра"
NO_LABEL = "образ {}: метки репетиции нет на машине — docker tag образа прогона"
NOT_IMAGE = "не <путь>@sha256:<64 знака>"
NOT_IMAGE_OR_LABEL = f"{NOT_IMAGE} и не метка <путь>:<SHA>"
LABELS = {"BACKEND_IMAGE": TAGGED["backend"], "WEB_IMAGE": TAGGED["web"]}
#: Строка «выкат» прошлой репетиции — с метками, как строки «пишет выкат» репетиции.
REHEARSED = {"backend": TAGGED["backend"], "web": TAGGED["web"]}


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Машина джобы CI (`GITHUB_ACTIONS=true`) с нашим стеком: образы прогона — под метками SHA на
    машине, `RepoDigests` пуст, как у метки `docker tag` на раннере (decisions 6в-2а
    2026-11-30T14:38Z); удачного ответа реестра с дайджестами нет."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    made = stack_ctx(tmp_path, monkeypatch)
    for label in TAGGED.values():
        made.runner.images[label] = (0, rec.repo_digests())
    return made


def pulled(ctx: Any) -> list[str]:
    """Ссылки `docker pull` хода."""
    return [argv[-1] for argv, _env in ctx.runner.calls if argv[:2] == ("docker", "pull")]


def check_rows(ctx: Any) -> tuple[int, list[str]]:
    """Код `deploy.py check` и строки вывода без времени."""
    ctx.out = io.StringIO()
    code = tool.main(["check"], ctx)
    return code, [row.partition(" ")[2] for row in ctx.out.getvalue().splitlines()]


@pytest.mark.parametrize("ci", [None, "false", "1", "TRUE"], ids=["нет", "false", "1", "TRUE"])
def test_a400_rehearsal_off_the_ci_machine_is_refused_before_any_command(
    ctx: Any, monkeypatch: pytest.MonkeyPatch, ci: str | None
) -> None:
    """A400: `up --rehearsal`, а `GITHUB_ACTIONS` не ровно «true», — отказ до первой команды: «режим
    репетиции — только на машине джобы CI»; файл сервера и история не тронуты; история прочитана
    первой — отказ называет прежний выкат."""
    if ci is None:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    else:
        monkeypatch.setenv("GITHUB_ACTIONS", ci)
    before = (ctx.paths.env_file.read_bytes(), seed(ctx, deployed()))
    code, log = up(ctx, *REHEARSAL)
    assert code == 1
    assert rows(log)[-3:] == [PREVIOUS, UNTOUCHED, f"итог: отказ — вход: {OFF_CI}"]
    assert ctx.runner.calls == []
    assert (ctx.paths.env_file.read_bytes(), history(ctx).read_bytes()) == before


@pytest.mark.parametrize("flag", ["--backend-digest", "--web-digest"])
def test_a400_digest_flag_with_rehearsal_is_refused_before_any_command(ctx: Any, flag: str) -> None:
    """Расхождение 10: у образов прогона дайджеста нет — дайджест при `--rehearsal` — отказ входа
    до первой команды; репетиция по реестру, по дайджестам, — путь 6в-5."""
    code, log = up(ctx, *REHEARSAL, flag, "sha256:" + "be" * 32)
    assert code == 1
    assert rows(log)[-1] == f"итог: отказ — вход: {NOT_NEEDED.format(flag)}"
    assert ctx.runner.calls == []


def test_a401_first_rehearsal_takes_the_run_images_by_label_without_a_registry(ctx: Any) -> None:
    """A401, первый `up --rehearsal` на чистой машине; расхождение 10: образы backend и web —
    метки SHA на машине, без `docker pull`; в строках «пишет выкат» файла сервера и в строке
    истории «выкат» — метки; «базы нет — копии нет: первый выкат»."""
    ctx.runner.become(rec.server_machine())
    ctx.runner.volumes = []
    code, log = up(ctx, *REHEARSAL)
    assert code == 0
    found = rows(log)
    assert {INPUT, BY_LABEL, FIRST, END} <= set(found)
    assert not set(pulled(ctx)) & set(TAGGED.values())
    argvs = [argv for argv, _env in ctx.runner.calls]
    for label in TAGGED.values():
        assert ("docker", "image", "inspect", "--format", "{{.Id}}", label) in argvs
    text = ctx.paths.env_file.read_text(encoding="utf-8")
    assert all(f"\n{name}={label}\n" in text for name, label in LABELS.items())
    row = lines(ctx)[-1]
    assert (row["outcome"], row["copy"]) == ("выкат", None)
    assert {key: row[key] for key in REHEARSED} == REHEARSED


def test_a194_second_rehearsal_check_takes_the_labels_left_by_the_first(ctx: Any) -> None:
    """A194, первая строка — второй `up --rehearsal` того же SHA; расхождение 10: строки образов
    файла сервера — метки первого, `check` внутри `up --rehearsal` их пускает; строка истории
    первого — с метками — читается."""
    write_env(ctx, server_values(**LABELS))
    seed(ctx, deployed(rec.SHA) | REHEARSED)
    code, log = up(ctx, *REHEARSAL)
    assert code == 0
    assert "образы: ок" in rows(log)
    assert [row["outcome"] for row in lines(ctx)] == ["выкат", "выкат"]


def test_a181_rehearsal_takes_a_digest_as_well_as_a_label(ctx: Any) -> None:
    """Расхождение 10, A181 (decisions 2026-12-02T11:25Z): на репетиции дайджест пускается наравне
    с меткой — строка образа файла сервера по дайджесту и строка истории «выкат» по дайджесту, `up
    --rehearsal` — код 0 (находка третьей 2026-12-02)."""
    write_env(ctx, server_values(**(LABELS | {"BACKEND_IMAGE": PINNED["backend"]})))
    seed(ctx, deployed())
    code, log = up(ctx, *REHEARSAL)
    assert code == 0
    assert "образы: ок" in rows(log)


@pytest.mark.parametrize("role", ["backend", "web"])
def test_rehearsal_label_not_on_the_machine_is_refused_before_changes(ctx: Any, role: str) -> None:
    """Расхождение 10: метки SHA образа прогона на машине нет — отказ до изменений; реестр не
    зовётся."""
    del ctx.runner.images[TAGGED[role]]
    code, log = up(ctx, *REHEARSAL)
    assert code == 1
    assert rows(log)[-2:] == [UNTOUCHED, f"итог: отказ — {NO_LABEL.format(role)}"]
    assert not set(pulled(ctx)) & set(TAGGED.values())


@pytest.mark.parametrize(
    "value",
    [
        f"{PATH}-backend:latest",
        f"{PATH}-backend:{rec.SHA[:-1]}",
        f"{PATH}-backend:{rec.SHA.upper()}",
        f"{PATH}-backend:{rec.SHA}0",
    ],
    ids=["latest", "39-знаков", "заглавные", "41-знак"],
)
def test_rehearsal_check_inside_up_refuses_other_image_forms(ctx: Any, value: str) -> None:
    """Расхождение 10: на репетиции строка образа файла сервера — `<путь>@sha256:<64 знака>` или
    метка `<путь>:<SHA>`, иное — отказ `check` внутри `up` с именем переменной; лишний знак после
    SHA — тоже (против порчи «`match` вместо `fullmatch`»)."""
    write_env(ctx, server_values(**(LABELS | {"BACKEND_IMAGE": value})))
    code, log = up(ctx, *REHEARSAL)
    assert code == 1
    assert f"образы: отказ — BACKEND_IMAGE: {NOT_IMAGE_OR_LABEL}" in rows(log)


def test_a187_without_rehearsal_the_ci_machine_still_needs_both_digests(ctx: Any) -> None:
    """Расхождение 10, вторая сторона, вход: `GITHUB_ACTIONS=true` без `--rehearsal` — оба
    дайджеста нужны, как в 6в-1; одна переменная режим не включает."""
    code, log = up(ctx, rec.SHA)
    assert code == 1
    want = "; ".join(NO_DIGEST.format(flag) for flag in ("--backend-digest", "--web-digest"))
    assert rows(log)[-1] == f"итог: отказ — вход: {want}"
    assert ctx.runner.calls == []


def test_a187_without_rehearsal_a_run_label_is_refused_at_the_registry(ctx: Any) -> None:
    """Расхождение 10, вторая сторона, образы: `GITHUB_ACTIONS=true` без `--rehearsal` — образ из
    реестра со сверкой дайджеста; у метки прогона `RepoDigests` пуст — отказ сверки."""
    code, log = up(ctx, *GOOD)
    assert code == 1
    assert TAGGED["backend"] in pulled(ctx)
    why = "дайджест в реестре не тот, что в итоге публикации — сверить итог джобы публикации"
    assert rows(log)[-1] == f"итог: отказ — образ backend: {why}"


def test_a181_without_rehearsal_labels_in_the_server_file_are_refused_inside_up(ctx: Any) -> None:
    """Расхождение 10, вторая сторона, `check` внутри `up`: `GITHUB_ACTIONS=true` без `--rehearsal`
    — метки в строках образов файла сервера — отказ до скачивания образов."""
    write_env(ctx, server_values(**LABELS))
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert f"образы: отказ — BACKEND_IMAGE: {NOT_IMAGE}; WEB_IMAGE: {NOT_IMAGE}" in found
    assert found[-1] == "итог: отказ — отказ в строках: образы — поправить и снова deploy.py check"
    assert pulled(ctx) == []


def test_a181_check_command_never_takes_a_label(ctx: Any) -> None:
    """Расхождение 10, вторая сторона: команда `check` метку не пускает никогда — и при
    `GITHUB_ACTIONS=true`."""
    write_env(ctx, server_values(**LABELS))
    code, found = check_rows(ctx)
    assert code == 1
    assert f"образы: отказ — BACKEND_IMAGE: {NOT_IMAGE}; WEB_IMAGE: {NOT_IMAGE}" in found


def test_a422_rehearsal_line_outside_rehearsal_is_a_refusal_first(ctx: Any) -> None:
    """A422, пятое место расхождения 10: строка «выкат» с метками вне репетиции не читается —
    «поля не того вида», отказ первым шагом `up`, до сверки входа и команд машины."""
    seed(ctx, deployed() | REHEARSED)
    code, log = up(ctx, *GOOD)
    assert code == 1
    reason = "история выкатов не прочитана — поля не того вида, строка 1; поправить руками"
    assert rows(log)[-3:] == [UNKNOWN, UNTOUCHED, f"итог: отказ — {reason}"]
    assert ctx.runner.calls == []


def test_a420_label_outside_rehearsal_is_not_written(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A420, пятое место расхождения 10: строку «выкат», что сам не прочтёт, `up` не пишет — метку
    вне репетиции мимо сверки реестра ловит сверка образов в конце `up` (6в-3, A544): «стек
    поднят, сверка красная: образы», код 1, в истории — только «отказ», без строк образов."""

    def by_label(_ctx: Any, _role: str, path: str, sha: str, _digest: str) -> str:
        return f"{path}:{sha}"

    monkeypatch.setattr(tool, "pull_image", by_label)
    code, log = up(ctx, *GOOD)
    assert code == 1
    found = rows(log)
    assert END not in found
    assert found[-1] == "итог: отказ — стек поднят, сверка красная: образы"
    assert "дописать руками" not in log
    assert [row["outcome"] for row in lines(ctx)] == ["отказ"]
