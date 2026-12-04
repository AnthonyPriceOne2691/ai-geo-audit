"""Разбор robots.txt по RFC 9309 (A441, A442, A444, A445): группы и их слияние, имя целиком и из
ASCII, правила `Allow` и `Disallow`, `*` и `$`, концы строк, BOM, комментарии, `Crawl-delay` с
потолком, предел 512 КиБ; ответ для своего имени и для чужих — с названной группой.

Сверх примеров — без номера (разведка 2026-12-04, decisions): пустой `Disallow` рядом с
`Disallow: /`, U+2028 и U+0085 строку не рвут, `Crawl-delay` с запятой и двумя точками, предел — по
байтам до раскодирования; и границы и ветки разбора: файл ровно в предел, `Crawl-delay` ровно в
потолок, sitemap всего файла, текст до предела, адрес, который не разбирает httpx; «-» и «_» в имени
группы (приёмка третьей 2026-12-04); правило до первой `User-agent` не действует и у чужого имени,
`Sitemap` между строками `User-agent` группу не рвёт (порчи T3 2026-12-04)."""

from __future__ import annotations

import codecs
import logging

import pytest

from ai_geo_audit.crawl.robots import LIMIT, Answer, Applied, Robots, parse

OWN = "AIGeoAuditBot"
LOGGER = "ai_geo_audit.crawl.robots"
REFUSED = "Crawl-delay не применён: не десятичное число"
#: Знак кельвина (U+212A): в `lower()` — латинская `k`.
KELVIN = chr(0x212A)
#: Строку рвёт `str.splitlines()`, но не RFC 9309: разделитель строк и «следующая строка».
LINE_SEPARATORS = {"U+2028": chr(0x2028), "U+0085": chr(0x85)}
#: «ж» — два байта в UTF-8.
ZHE = chr(0x436)


def robots(*lines: str, ceiling: float = 10.0) -> Robots:
    """Разбор файла из строк через `\\n`, своё имя — `AIGeoAuditBot`."""
    return parse("\n".join(lines).encode(), crawler=OWN, ceiling=ceiling)


def own(*lines: str) -> Answer:
    """Ответ для своего имени."""
    return robots(*lines).for_crawler()


def verdicts(answer: Answer, paths: dict[str, bool]) -> dict[str, bool]:
    """Ответ «можно» по каждому пути — словарём, чтобы сравнить с ожиданием целиком."""
    return {path: answer.allows(path) for path in paths}


STAR_AND_OWN = ("User-agent: *", "Disallow: /", f"User-agent: {OWN}", "Disallow: /private")
TWO_LINES = ("User-agent: GPTBot", f"User-agent: {OWN}", "Disallow: /x")
A441 = {
    "own-beats-star": (STAR_AND_OWN, OWN, Applied.OWN, {"/": True, "/private": False}),
    "prefix-not-ours": (
        ("User-agent: *", "Disallow: /", "User-agent: AIGeoAudit", "Disallow: /private"),
        OWN,
        Applied.ANY,
        {"/": False},
    ),
    "same-name-merge": (
        (f"User-agent: {OWN}", "Disallow: /a", f"User-agent: {OWN}", "Disallow: /b"),
        OWN,
        Applied.OWN,
        {"/a": False, "/b": False},
    ),
    "case": (("User-agent: aigeoauditbot", "Disallow: /x"), OWN, Applied.OWN, {"/x": False}),
    "no-groups": (("User-agent: Other", "Disallow: /"), OWN, Applied.NONE, {"/": True}),
    "after-rules": (
        ("User-agent: A", "Disallow: /", f"User-agent: {OWN}"),
        OWN,
        Applied.OWN,
        {"/": True},
    ),
    "two-lines-gptbot": (TWO_LINES, "GPTBot", Applied.OWN, {"/x": False}),
    "two-lines-own": (TWO_LINES, OWN, Applied.OWN, {"/x": False}),
    "nameless-after-rules": (
        (f"User-agent: {OWN}", "Disallow: /a", "User-agent: 123", "Disallow: /"),
        OWN,
        Applied.OWN,
        {"/b": True, "/a": False},
    ),
    "nameless-among": (
        (f"User-agent: {OWN}", "User-agent: 123", "Disallow: /x"),
        OWN,
        Applied.OWN,
        {"/x": False},
    ),
}


@pytest.mark.parametrize(("lines", "agent", "group", "paths"), A441.values(), ids=A441.keys())
def test_a441_group_for_a_name(
    lines: tuple[str, ...], agent: str, group: Applied, paths: dict[str, bool]
) -> None:
    """A441: своя группа — имя целиком без учёта регистра, имя-префикс — не наше; одноимённые
    группы — одна; `User-agent` после правил — новая группа, подряд — та же; строка без годного
    имени после правил — ничья группа, среди строк подряд — имени не даёт; без групп — правил
    нет."""
    answer = robots(*lines).for_agent(agent)
    assert answer.group == group
    assert verdicts(answer, paths) == paths


A442 = {
    "longest-wins": (
        ("Disallow: /shop", "Allow: /shop/sale"),
        {"/shop/sale/1": True, "/shop/1": False},
    ),
    "tie-is-allow": (("Allow: /p", "Disallow: /p"), {"/p": True}),
    "end-anchor": (("Disallow: /*.pdf$",), {"/f.pdf": False, "/f.pdf?x=1": True}),
    "wildcard": (("Disallow: /a*b",), {"/axxb/c": False, "/ac": True}),
    "empty-disallow": (("Disallow:",), {"/": True, "/x": True}),
    "robots-always": (("Disallow: /",), {"/robots.txt": True}),
    "query": (("Disallow: /search?q=",), {"/search?q=x": False, "/search": True}),
    "from-path-start": (("Disallow: /private",), {"/a/private": True}),
    "chunk-before-end": (("Disallow: /*.pdf$",), {"/a.pdf.pdf": False}),
    "allow-not-matched": (("Allow: /public", "Disallow: /"), {"/x/public": False}),
    "star-in-length": (("Allow: /a", "Disallow: /*"), {"/abc": True}),
    "end-single-chunk": (("Disallow: /a$",), {"/a/a": True, "/a": False}),
    "star-first": (("Disallow: *.gif$",), {"/x/y.gif": False}),
}


@pytest.mark.parametrize(("rules", "paths"), A442.values(), ids=A442.keys())
def test_a442_rules_of_own_group(rules: tuple[str, ...], paths: dict[str, bool]) -> None:
    """A442: самое длинное совпадение, при равной длине — `Allow`; `*` — любые знаки, `$` в конце —
    конец адреса; образец — с начала пути, кусок перед `$` — в конце; пустой `Disallow` — можно
    всё; `/robots.txt` — всегда; запрос — часть пути."""
    assert verdicts(own(f"User-agent: {OWN}", *rules), paths) == paths


@pytest.mark.parametrize(
    ("prefix", "end"),
    [(b"", "\n"), (codecs.BOM_UTF8, "\r\n"), (b"", "\r")],
    ids=["lf", "bom-crlf", "cr"],
)
def test_a444_rules_read_with_every_line_end(prefix: bytes, end: str) -> None:
    """A444: файл с BOM и `\\r\\n`, с `\\r` — правила читаются во всех трёх видах конца строки."""
    body = prefix + end.join([f"User-agent: {OWN}", "Disallow: /x"]).encode()
    assert parse(body, crawler=OWN, ceiling=10.0).for_crawler().allows("/x") is False


def test_a444_comments_foreign_fields_and_lines_without_colon() -> None:
    """A444: комментарий и чужое поле `Foo: bar` не мешают; строка без `:` пропущена."""
    answer = own(
        "# about", f"User-agent: {OWN} # us", "Foo: bar", "no colon here", "Disallow: /x # x"
    )
    assert answer.allows("/x") is False


def test_a444_rule_before_first_user_agent_does_not_apply() -> None:
    """A444: `Disallow: /early` до первой строки `User-agent` — `/early` можно (§2.2.2)."""
    assert own("Disallow: /early", f"User-agent: {OWN}", "Disallow: /x").allows("/early") is True


def test_a444_sitemap_and_crawl_delay_keep_the_group() -> None:
    """A444: `Sitemap` группу не рвёт — `/x` нельзя (§2.2.4); `Crawl-delay` не рвёт — одна группа:
    у `A` `/x` нельзя, у своей `crawl_delay` 5."""
    sitemap = own(f"User-agent: {OWN}", "Sitemap: https://site.example/s.xml", "Disallow: /x")
    assert sitemap.allows("/x") is False
    delay = robots("User-agent: A", "Crawl-delay: 5", f"User-agent: {OWN}", "Disallow: /x")
    assert (delay.for_agent("A").allows("/x"), delay.for_crawler().crawl_delay) == (False, 5.0)


def test_a444_name_is_the_run_of_name_characters() -> None:
    """A444: `AIGeoAuditBot/2.1` — наше имя: серия разрешённых знаков до `/`; со знаком кельвина
    вместо `k` — не группа `FacebookBot`: знак вне ASCII до смены регистра — не имя (L132)."""
    assert own(f"User-agent: {OWN}/2.1", "Disallow: /x").allows("/x") is False
    kelvin = robots(f"User-agent: Faceboo{KELVIN}Bot", "Disallow: /").for_agent("FacebookBot")
    assert (kelvin.group, kelvin.allows("/")) == (Applied.NONE, True)


def refused_delay(value: str, caplog: pytest.LogCaptureFixture) -> None:
    """`Crawl-delay` не применён — ни значения, ни пометки; строка в журнале с самим значением."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    answer = own(f"User-agent: {OWN}", f"Crawl-delay: {value}")
    assert (answer.crawl_delay, answer.over_ceiling) == (None, False)
    [record] = [r for r in caplog.records if r.name == LOGGER]
    assert (record.getMessage(), vars(record)["crawl_delay"]) == (REFUSED, value)


A444_REFUSED = {
    "word": "soon",
    "negative": "-3",
    "nan": "nan",
    "inf": "inf",
    "exponent": "1e309",
    "underscore": "1_0",
    "arabic-five": chr(0x665),
}


@pytest.mark.parametrize("value", A444_REFUSED.values(), ids=A444_REFUSED.keys())
def test_a444_crawl_delay_only_ascii_decimal(value: str, caplog: pytest.LogCaptureFixture) -> None:
    """A444: `Crawl-delay` не десятичным числом из ASCII не применяется, строка в журнале."""
    refused_delay(value, caplog)


def test_a444_crawl_delay_decimal_and_over_ceiling() -> None:
    """A444: `0.5` — 0,5; 400 девяток — потолок 10 и пометка «больше потолка», бесконечности в
    значении нет."""
    half = own(f"User-agent: {OWN}", "Crawl-delay: 0.5")
    assert (half.crawl_delay, half.over_ceiling) == (0.5, False)
    nines = own(f"User-agent: {OWN}", "Crawl-delay: " + "9" * 400)
    assert (nines.crawl_delay, nines.over_ceiling) == (10.0, True)


def test_a444_rules_after_the_limit_do_not_apply() -> None:
    """A444: файл 600 КиБ, своя группа с `Disallow: /late` — после 512 КиБ: `/late` можно,
    отметка «обрезан»."""
    filler = "#" + "f" * 1022 + "\n"
    body = (filler * 513 + f"User-agent: {OWN}\nDisallow: /late\n" + filler * 87).encode()
    result = parse(body, crawler=OWN, ceiling=10.0)
    assert (result.for_crawler().allows("/late"), result.truncated) == (True, True)


def test_a444_line_cut_by_the_limit_is_not_read() -> None:
    """A444: в своей группе `Disallow: /`, а `Allow: /private` предел режет на `Allow: /p` —
    разрезанная строка не читается: `/pub` нельзя."""
    head = f"User-agent: {OWN}\nDisallow: /\n"
    cut_at = LIMIT - len("Allow: /p")
    body = (head + "#" * (cut_at - len(head) - 1) + "\nAllow: /private\n").encode()
    result = parse(body, crawler=OWN, ceiling=10.0)
    assert (result.for_crawler().allows("/pub"), result.truncated) == (False, True)


A445 = ("User-agent: GPTBot", "Disallow: /", "User-agent: *", "Disallow: /admin", "Crawl-delay: 5")


@pytest.mark.parametrize("agent", ["GPTBot", "gptbot"])
def test_a445_named_bot_gets_its_own_group(agent: str) -> None:
    """A445: `GPTBot` и `gptbot` — группа «своя», `/` нельзя."""
    answer = robots(*A445).for_agent(agent)
    assert (answer.group, answer.allows("/")) == ("своя", False)


@pytest.mark.parametrize("agent", ["ClaudeBot", "Google-Extended"])
def test_a445_other_bots_get_the_star_group(agent: str) -> None:
    """A445: `ClaudeBot` и `Google-Extended` — «группа *»: `/` можно, `/admin` нельзя,
    `crawl_delay` 5."""
    answer = robots(*A445).for_agent(agent)
    seen = (answer.group, answer.allows("/"), answer.allows("/admin"), answer.crawl_delay)
    assert seen == ("группа *", True, False, 5.0)


def test_a445_no_star_group_means_no_rules() -> None:
    """A445: файл без `*` — `for_agent("ClaudeBot")`: «правил нет», можно всё."""
    answer = robots("User-agent: GPTBot", "Disallow: /").for_agent("ClaudeBot")
    assert (answer.group, answer.allows("/")) == ("правил нет", True)


#: Имя группы с «-» и с «_» и его начало до этого знака.
JOINED_NAMES = {"hyphen": ("Google-Extended", "Google"), "underscore": ("Other_Bot", "Other")}


@pytest.mark.parametrize(("name", "head"), JOINED_NAMES.values(), ids=JOINED_NAMES.keys())
def test_hyphen_and_underscore_belong_to_the_group_name(name: str, head: str) -> None:
    """Без номера: «-» и «_» — знаки имени (RFC 9309, §2.2.1): группа `Google-Extended` — «своя» у
    `Google-Extended`, а у `Google` — «группа *»; так же `Other_Bot` и `Other`."""
    parsed = robots(f"User-agent: {name}", "Disallow: /", "User-agent: *", "Disallow: /admin")
    full, cut = parsed.for_agent(name), parsed.for_agent(head)
    assert (full.group, full.allows("/")) == ("своя", False)
    assert (cut.group, cut.allows("/"), cut.allows("/admin")) == ("группа *", True, False)


@pytest.mark.parametrize(
    "lines",
    [
        (f"User-agent: {OWN}", "Disallow:", "Disallow: /"),
        (f"User-agent: {OWN}", "Disallow:", f"User-agent: {OWN}", "Disallow: /"),
    ],
    ids=["one-group", "merged-groups"],
)
def test_empty_disallow_next_to_disallow_all_closes_the_path(lines: tuple[str, ...]) -> None:
    """Без номера (разведка 2026-12-04): пустой `Disallow` — не правило, не `Allow` длины 1 —
    рядом с `Disallow: /` в одной группе и в слитых группах своего имени `/x` нельзя."""
    assert own(*lines).allows("/x") is False


@pytest.mark.parametrize("char", LINE_SEPARATORS.values(), ids=LINE_SEPARATORS.keys())
def test_unicode_line_separators_do_not_split_lines(char: str) -> None:
    """Без номера (разведка 2026-12-04): U+2028 и U+0085 внутри комментария и внутри образца строку
    не рвут — строки режутся только по CR, LF и CRLF."""
    answer = own(f"User-agent: {OWN}", f"# note{char}Disallow: /c", f"Disallow: /a{char}b")
    paths = {"/c": True, "/a": True, f"/a{char}b": False}
    assert verdicts(answer, paths) == paths


@pytest.mark.parametrize("value", ["1,5", "1.2.3"], ids=["comma", "two-dots"])
def test_crawl_delay_with_comma_or_two_dots_is_refused(
    value: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Без номера (разведка 2026-12-04): `Crawl-delay` с запятой или двумя точками не применяется,
    строка в журнале."""
    refused_delay(value, caplog)


def test_limit_is_counted_in_bytes_before_decoding() -> None:
    """Без номера (разведка 2026-12-04): файл 600 КиБ из двухбайтных знаков — `Disallow: /late`
    после 512 КиБ байт не действует, хотя знаков до неё меньше 512 Ки; предел режет знак пополам —
    замена, а не исключение."""
    head = f"User-agent: {OWN}\n"
    line = "#" + ZHE * 1000 + "\n"
    text = head + line * 262 + "Disallow: /late\n" + line * 45
    body = text.encode()
    assert len(body) > 600 * 1024
    assert text.index("Disallow: /late") < LIMIT < body.index(b"Disallow: /late")
    with pytest.raises(UnicodeDecodeError):
        body[:LIMIT].decode()
    result = parse(body, crawler=OWN, ceiling=10.0)
    assert (result.for_crawler().allows("/late"), result.truncated) == (True, True)


def test_file_of_exactly_the_limit_is_read_whole() -> None:
    """Без номера: файл ровно 512 КиБ — не обрезан, последняя строка читается."""
    head, tail = f"User-agent: {OWN}\n", "Disallow: /last"
    body = (head + "#" * (LIMIT - len(head) - len(tail) - 1) + "\n" + tail).encode()
    assert len(body) == LIMIT
    result = parse(body, crawler=OWN, ceiling=10.0)
    assert (result.for_crawler().allows("/last"), result.truncated) == (False, False)


def test_crawl_delay_largest_of_merged_groups_at_the_ceiling_is_not_over() -> None:
    """Без номера: у слитых групп — наибольший `Crawl-delay`; ровно потолок — без пометки «больше
    потолка»; без `Crawl-delay` — ни значения, ни пометки."""
    merged = own(f"User-agent: {OWN}", "Crawl-delay: 3", f"User-agent: {OWN}", "Crawl-delay: 10")
    assert (merged.crawl_delay, merged.over_ceiling) == (10.0, False)
    plain = own(f"User-agent: {OWN}", "Disallow: /x")
    assert (plain.crawl_delay, plain.over_ceiling) == (None, False)


def test_sitemaps_of_the_whole_file_and_text_up_to_the_limit() -> None:
    """Без номера: sitemap — список всего файла, вне групп, пустой пропущен; текст — без BOM, битые
    байты — заменой."""
    body = codecs.BOM_UTF8 + b"Sitemap: https://site.example/a.xml\nUser-agent: *\n"
    body += b"Sitemap: https://site.example/b.xml\nDisallow: /\xff\nSitemap:"
    result = parse(body, crawler=OWN, ceiling=10.0)
    assert result.sitemaps == ("https://site.example/a.xml", "https://site.example/b.xml")
    assert result.text == (
        "Sitemap: https://site.example/a.xml\nUser-agent: *\nSitemap: https://site.example/b.xml\n"
        f"Disallow: /{chr(0xFFFD)}\nSitemap:"
    )


def test_address_httpx_cannot_parse_is_not_allowed() -> None:
    """Без номера: адрес, который httpx не разбирает, — нельзя: его и не запросить."""
    assert own("User-agent: *", "Allow: /").allows("http://[::1") is False


def test_rule_before_the_first_group_applies_to_no_name() -> None:
    """Без номера: правило до первой строки `User-agent` не действует и у чужого имени — в группе
    `*` только её правила (RFC 9309, §2.2.2)."""
    star = robots("Disallow: /early", "User-agent: *", "Disallow: /x").for_agent("Other")
    assert (star.group, star.allows("/early"), star.allows("/x")) == ("группа *", True, False)


def test_sitemap_between_user_agent_lines_keeps_one_group() -> None:
    """Без номера: `Sitemap` между строками `User-agent` группу не рвёт (RFC 9309, §2.2.4): у `A`
    и у своего имени — одни правила."""
    parsed = robots(
        "User-agent: A", "Sitemap: https://site.example/s.xml", f"User-agent: {OWN}", "Disallow: /x"
    )
    assert (parsed.for_agent("A").allows("/x"), parsed.for_crawler().allows("/x")) == (False, False)
