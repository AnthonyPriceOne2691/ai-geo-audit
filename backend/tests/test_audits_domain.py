"""Домен и страницы аудита (A341–A343): `normalize_domain`, `display`, `page_path` и страницы
через `check_params` — без базы и сети. Знаки вне ASCII — кодами (L128); тексты отказов —
литералами спеки, сверка целиком (L124, L159)."""

from __future__ import annotations

import ast
import stringprep
import sys
import unicodedata
from pathlib import Path

import pytest

from ai_geo_audit.audits import address
from ai_geo_audit.audits.address import PageRefusal, page_path
from ai_geo_audit.audits.domain import AuditRefusedError, display, normalize_domain
from ai_geo_audit.audits.params import check_params

#: `приклад` и домен П.
WORD = "\u043f\u0440\u0438\u043a\u043b\u0430\u0434"
P = WORD + ".example"
CANON = "xn--80aikifvh.example"
#: Пароль из слов: в отказе и в выходе его нет; в адрес — подстановкой f-строки (L61, L189).
PASS_WORDS = "audit-page-pass-words"
STRANGE = "в домене знак, который стандарты читают по-разному — "
ACE = STRANGE + "введите домен в виде xn--… (punycode)"
WITHOUT = STRANGE + "наберите домен без него"
PATH = "путь, запрос и фрагмент отброшены"


def case_id(value: object) -> str:
    """Имя случая в ASCII: суррогат в имени не записать в кэш pytest."""
    return ascii(value)[:60]


def refusal(raw: object) -> str:
    with pytest.raises(AuditRefusedError) as caught:
        normalize_domain(raw)
    return str(caught.value)


# A341: ввод, канон, вид, пометки.
A341 = [
    ("Example.COM", "example.com", "example.com", ()),
    (
        "https://www.example.com/path?q=1#top",
        "example.com",
        "example.com",
        ("схема отброшена", PATH, "www отброшен"),
    ),
    (
        "https://example.com:443/",
        "example.com",
        "example.com",
        ("схема отброшена", "порт отброшен"),
    ),
    ("example.com.", "example.com", "example.com", ("точка в конце отброшена",)),
    ("  example.com  ", "example.com", "example.com", ()),
    (P, CANON, P, ()),
    ("XN--80AIKIFVH.EXAMPLE", CANON, P, ()),
    ("blog.example.com", "blog.example.com", "blog.example.com", ()),
    (
        "https://www.example.com.:443/a?b#c",
        "example.com",
        "example.com",
        ("схема отброшена", "порт отброшен", PATH, "www отброшен", "точка в конце отброшена"),
    ),
    ("www.www.example.com", "example.com", "example.com", ("www отброшен",)),
    ("\uff57" * 3 + ".example.com", "example.com", "example.com", ("www отброшен",)),
    ("www.example", "www.example", "www.example", ()),
    ("http://example.com", "example.com", "example.com", ("схема отброшена",)),
    ("example\u3002com", "example.com", "example.com", ()),
    ("\u0391\u03a3-1.example", "xn---1-b9b6e.example", "\u03b1\u03c3-1.example", ()),
    ("xn--strae-oqa.example", "xn--strae-oqa.example", "xn--strae-oqa.example", ()),
    ("xn--11b2ezcw70k.example", "xn--11b2ezcw70k.example", "xn--11b2ezcw70k.example", ()),
]


@pytest.mark.parametrize(("raw", "canon", "view", "notes"), A341)
def test_a341_domain_to_canon_view_and_notes(
    raw: str, canon: str, view: str, notes: tuple[str, ...]
) -> None:
    """A341: канон, вид и пометки по порядку; у каждого канон → вид → канон — тот же канон."""
    domain = normalize_domain(raw)
    assert (domain.canon, domain.view, domain.notes) == (canon, view, notes)
    assert display(domain.canon) == view
    assert normalize_domain(display(domain.canon)).canon == canon


@pytest.mark.parametrize("raw", ["example.com/a", "example.com?q=1", "example.com#top"])
def test_a341_path_query_or_fragment_alone_gives_the_note(raw: str) -> None:
    """A341, сверх строк примера (живые мутанты mutmut у `rest`): путь, запрос или фрагмент по
    отдельности — та же пометка; строки плана давали их только вместе."""
    assert normalize_domain(raw).notes == (PATH,)


def test_a341_ace_with_a_deviation_keeps_the_ace_view() -> None:
    """A341: раскрытые метки — `stra\u00dfe` и деванагари с U+200D после вирамы: вид — ACE."""
    assert address.unfold("xn--strae-oqa") == "stra\u00dfe"
    assert address.unfold("xn--11b2ezcw70k") == "\u0915\u094d\u200d\u0937"


def test_a341_ace_whose_unicode_form_maps_to_another_ace_keeps_the_ace() -> None:
    """A341, сверх строк примера (порча второй D25): `xn--cher-zra77610b` раскрывается в
    `\uff42\u00fccher` без отклонения и класса, но `nameprep` сводит U+FF42 к `b` и даёт другой
    ACE — домен принят, канон и вид — ACE, как дан."""
    raw = "xn--cher-zra77610b.example"
    assert address.unfold("xn--cher-zra77610b") == "\uff42\u00fccher"
    assert address.to_ascii("\uff42\u00fccher") == "xn--bcher-kva"
    assert (normalize_domain(raw), display(raw)) == ((raw, raw, ()), raw)


def test_a341_view_of_an_ace_with_a_sign_of_the_class_stays_ace() -> None:
    """A341, сверх строк примера (живой мутант mutmut у `label_view`): раскрытая метка
    несёт U+2066 из класса, а `nameprep` с punycode дают тот же ACE — вид ACE держит только
    класс."""
    label = "xn--example-vl7c"
    text = address.unfold(label)
    assert ("\u2066" in text, address.to_ascii(text)) == (True, label)
    assert display(label + ".example") == label + ".example"


#: Батут порч: mutmut 3.8.1 вписывает эту строку в модуль под раскладкой `mutants/` — она не импорт
#: поставки (CI 46902411213: «Left contains one more item» — чистый прогон mutmut падал до порч).
TRAMPOLINE = "mutmut.mutation.trampoline"


def test_a341_modules_import_only_the_standard_library() -> None:
    """A341, строка импортов: модули поставки берут только стандартную библиотеку и модули
    `audits` этой поставки. Под `mutants/` строка батута mutmut не в счёт, иной импорт — в счёт."""
    found = set()
    for name in ("domain", "address", "params"):
        path = Path(address.__file__).with_name(f"{name}.py")
        generated = "mutants" in path.parts
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and not (generated and node.module == TRAMPOLINE)
            ):
                found.add(node.module)
    assert sorted(n for n in found if n.split(".")[0] not in sys.stdlib_module_names) == [
        "ai_geo_audit.audits",
        "ai_geo_audit.audits.address",
        "ai_geo_audit.audits.domain",
    ]


# A342: ввод → текст отказа целиком.
A342 = [
    ("", "укажите домен"),
    ("   ", "укажите домен"),
    (5, "укажите домен"),
    (None, "укажите домен"),
    ("a" * 2049, "адрес длиннее 2048 знаков — укажите домен"),
    ("ftp://example.com", "только адрес сайта: http или https — укажите домен"),
    ("https://example.com:8080", "порт сайта — только 80 или 443 — укажите домен без порта"),
    ("example.com:8080", "порт сайта — только 80 или 443 — укажите домен без порта"),
    ("192.0.2.10", "аудит — по домену, а не по адресу IP — укажите домен"),
    ("[2001:db8::1]", "аудит — по домену, а не по адресу IP — укажите домен"),
    ("127.1", "зона домена — не из одних цифр — укажите домен"),
    ("127.0.0.0x1", "зона домена — не из одних цифр — укажите домен"),
    ("intranet", "в домене одна метка — укажите домен с зоной"),
    ("-bad-.example", "метка домена — латиница, цифры и дефис не по краям — поправьте домен"),
    ("a" * 64 + ".example", "метка длиннее 63 знаков — поправьте домен"),
    ("\u0430" * 58 + ".example", "метка длиннее 63 знаков — поправьте домен"),
    ("\uff45" * 64 + ".example", "метка длиннее 63 знаков — поправьте домен"),
    (".".join(["a" * 63] * 3 + ["a" * 62]), "домен длиннее 253 байт — поправьте домен"),
    ("stra\u00dfe.example", ACE),
    ("stra\u1e9ee.example", ACE),
    ("\u03c2.example", ACE),
    ("exa mple.example", "метка домена — латиница, цифры и дефис не по краям — поправьте домен"),
    ("xn--zz.example", "домен не разобран — проверьте адрес"),
    ("exa\tmple.example", "в адресе управляющий знак — введите адрес одной строкой"),
    ("exa\nmple.example", "в адресе управляющий знак — введите адрес одной строкой"),
    ("exa\rmple.example", "в адресе управляющий знак — введите адрес одной строкой"),
    ("exa\x00mple.example", "в адресе управляющий знак — введите адрес одной строкой"),
    ("exa\x7fmple.example", "в адресе управляющий знак — введите адрес одной строкой"),
    ("\x01 https://example.com/", "в адресе управляющий знак — введите адрес одной строкой"),
    ("example.com\n", "в адресе управляющий знак — введите адрес одной строкой"),
    ("https://example.com:abc/", "домен не разобран — проверьте адрес"),
    ("https://example.com:99999/", "домен не разобран — проверьте адрес"),
    ("https://[::1/", "домен не разобран — проверьте адрес"),
    ("exa\u00admple.example", WITHOUT),
    ("exa\u200bmple.example", WITHOUT),
    ("exa\u200cmple.example", ACE),
    ("exa\u200dmple.example", ACE),
    ("exa\u2060mple.example", WITHOUT),
    ("exa\ufeffmple.example", WITHOUT),
    ("exa\u034fmple.example", WITHOUT),
    ("exa\u2066mple.example", WITHOUT),
    ("exa\u200emple.example", WITHOUT),
    ("exa\u202emple.example", WITHOUT),
    ("exa\u2028mple.example", WITHOUT),
    ("exa\u2029mple.example", WITHOUT),
    ("exa\u180fmple.example", WITHOUT),
    ("exa\U000e0100mple.example", WITHOUT),
    ("exa\u3164mple.example", WITHOUT),
    ("exa\u17b4mple.example", WITHOUT),
    (
        "exa\ud800mple.example",
        "домен не разобран: знак, который имена доменов не допускают — наберите домен без него",
    ),
    (
        "\u05e9\u05dc\u05d5\u05ddabc.example",
        "домен не разобран: в метке письмо справа налево смешано с другим — проверьте адрес",
    ),
    (WORD + "..example", "домен не разобран: пустая метка — проверьте адрес"),
    ("example..com", "домен не разобран: пустая метка — проверьте адрес"),
    (".example", "домен не разобран: пустая метка — проверьте адрес"),
    ("xn--example-vl7c.example", WITHOUT),
    ("xn--ab-g1t.example", WITHOUT),
    ("xn--example-nl7c.example", WITHOUT),
    ("example.com\u2028", WITHOUT),
    ("example.com\u2029", WITHOUT),
    ("example.com\x85", WITHOUT),
    ("exa\u0378mple.example", WITHOUT),
    ("exa\uffffmple.example", WITHOUT),
    ("localhost", "внутреннее имя не годится для аудита — укажите домен сайта в интернете"),
    ("app.localhost", "внутреннее имя не годится для аудита — укажите домен сайта в интернете"),
    ("printer.local", "внутреннее имя не годится для аудита — укажите домен сайта в интернете"),
    ("corp.internal", "внутреннее имя не годится для аудита — укажите домен сайта в интернете"),
    ("home.arpa", "внутреннее имя не годится для аудита — укажите домен сайта в интернете"),
]


@pytest.mark.parametrize(("raw", "text"), A342, ids=case_id)
def test_a342_domain_refusals_in_words(raw: object, text: str) -> None:
    """A342: отказ — текстом целиком; невидимые знаки, классы и зоны — строкой на каждый."""
    assert refusal(raw) == text


@pytest.mark.parametrize(
    "raw",
    [
        f"https://user:{PASS_WORDS}@example.com",
        f"https://:{PASS_WORDS}@example.com",
        "https://@example.com",
        "https://:@example.com",
        "https://example.com\\@evil.example",
    ],
)
def test_a342_credentials_in_any_form_are_refused_without_the_password(raw: str) -> None:
    """A342: имя или пароль в любой форме — один отказ; пароля из слов в тексте нет."""
    text = refusal(raw)
    assert (text, PASS_WORDS in text) == (
        "адрес с именем и паролем не принимается — укажите домен без них",
        False,
    )


@pytest.mark.parametrize(
    ("raw", "canon"),
    [
        ("a" * 63 + ".example", "a" * 63 + ".example"),
        ("\u0430" * 57 + ".example", "xn--80a" + "a" * 56 + ".example"),
        ("\uff45" * 63 + ".example", "e" * 63 + ".example"),
        (".".join(["a" * 63] * 3 + ["a" * 61]), ".".join(["a" * 63] * 3 + ["a" * 61])),
        ("example.com:80", "example.com"),
        ("\u05e9\u05dc\u05d5\u05dd.example", "xn--9dbne9b.example"),
    ],
)
def test_a342_neighbours_of_the_refusals_pass(raw: str, canon: str) -> None:
    """A342: соседние годные (L53) — метки 63, домен 253 байта, порт 80, иврит без латиницы."""
    assert normalize_domain(raw).canon == canon


def test_a342_zone_number_is_judged_by_the_last_label() -> None:
    """A342, сверх строк примера (живые мутанты mutmut `labels[+1]`, `labels[-2]`): зона — последняя
    метка — `blog.example.123` и `example.0x1f` — отказ; число в первой метке — годно."""
    zone = "зона домена — не из одних цифр — укажите домен"
    assert (refusal("blog.example.123"), refusal("example.0x1f")) == (zone, zone)
    assert normalize_domain("123.example").canon == "123.example"


def test_a342_input_of_2048_passes_and_of_2049_is_refused() -> None:
    """A342, граница ввода с обеих сторон (порча второй D30): 2048 знаков — домен в пробелах —
    годен (длина — у ввода до обрезки), на знак длиннее — отказ."""
    raw = " " * 2037 + "example.com"
    assert (len(raw), normalize_domain(raw).canon) == (2048, "example.com")
    assert refusal(" " + raw) == "адрес длиннее 2048 знаков — укажите домен"


@pytest.mark.parametrize("point", [0x3164, 0xFFA0])
def test_a342_ace_with_a_hangul_filler_is_refused(point: int) -> None:
    """A342, сверх строки примера (порча verify d11): раскрытая метка `xn--` несёт сам филлер
    хангыля (U+3164, U+FFA0) — тот же отказ, что у Unicode-вида; у Unicode-вида NFKC сводит их к
    U+1160, и без этого случая порча «филлер убран из класса» выживает."""
    label = "exa" + chr(point) + "mple"
    ace = "xn--" + label.encode("punycode").decode("ascii")
    assert (address.unfold(ace), refusal(ace + ".example")) == (label, WITHOUT)


def invisible_class() -> list[str]:
    """Класс невидимых без `Cn` — своим перебором стандартной библиотеки. Перебор — плоскости 0 и 1
    и U+E0000–U+E0FFF: вне них знаков `Cf`, `Zl`, `Zp` и селекторов нет (Unicode 15.0.0)."""
    extra = {0x0085, 0x180F, 0x115F, 0x1160, 0x3164, 0xFFA0, 0x17B4, 0x17B5}
    return [
        chr(point)
        for point in [*range(0x20000), *range(0xE0000, 0xE1000)]
        if not 0xD800 <= point <= 0xDFFF
        and (
            stringprep.in_table_b1(chr(point))
            or unicodedata.category(chr(point)) in ("Cf", "Zl", "Zp")
            or point in extra
            or 0xFE00 <= point <= 0xFE0F
            or 0xE0100 <= point <= 0xE01EF
        )
    ]


def test_a342_every_invisible_of_the_class_is_refused() -> None:
    """A342: каждый знак класса без `Cn` — 441 — внутри `example`: «без него»; U+200C и U+200D —
    просьба о виде ACE."""
    found = {}
    for char in invisible_class():
        found[f"U+{ord(char):04X}"] = refusal("exa" + char + "mple.example")
    expected = {key: ACE if key in ("U+200C", "U+200D") else WITHOUT for key in found}
    assert (len(found), found) == (441, expected)


def test_a342_border_of_the_class_at_the_variation_selectors() -> None:
    """A342, сверх строк примера (живой мутант mutmut у `invisible`): граница класса —
    селекторы вида U+FE00–U+FE0F. U+FE0F — отказ «без него»; U+FE10 вне класса — домен принят.
    Тест судит границу селекторов, а не желание принимать знак: приём — предел IDNA 2003
    (decisions)."""
    assert refusal("exa\ufe0fmple.example") == WITHOUT
    assert normalize_domain("exa\ufe10mple.example").canon == "xn--example-e673b.example"


# A343: страницы П.
def params(**fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "domain": P,
        "language": "uk",
        "country": "UA",
        "mode": "economy",
        "priority_pages": [f"https://{P}/"],
    }
    return base | fields


def page_refusal(pages: object) -> str:
    with pytest.raises(AuditRefusedError) as caught:
        check_params(params(priority_pages=pages))
    return str(caught.value)


def test_a343_pages_are_path_with_query_folded_in_order() -> None:
    """A343: схема, `www`, порт и фрагмент в тождество не входят, повторы `/a` свёрнуты; без пути и
    с `/` — одна страница."""
    pages = [
        f"https://{P}/a#top",
        f"http://WWW.{P}/b?x=1",
        f"http://www.{P}/a",
        f"https://{P}:443/a",
        f"https://{P}/c",
        f"https://{P}/d",
        f"https://{P}/e",
    ]
    assert check_params(params(priority_pages=pages)).priority_pages == [
        "/a",
        "/b?x=1",
        "/c",
        "/d",
        "/e",
    ]
    bare = [f"https://{P}", f"https://{P}/"]
    assert check_params(params(priority_pages=bare)).priority_pages == ["/"]


def test_a343_ten_pages_and_a_2048_path_pass() -> None:
    """A343: 10 разных и путь с запросом 2048 знаков — проходят (длина — на каноне)."""
    ten = [f"https://{P}/{n}" for n in range(10)]
    assert len(check_params(params(priority_pages=ten)).priority_pages) == 10
    path = "/" + "a" * 2040 + "?b=1234"
    assert check_params(params(priority_pages=[f"https://{P}{path}"])).priority_pages == [path]


@pytest.mark.parametrize(
    ("pages", "text"),
    [
        ([], "укажите хотя бы одну приоритетную страницу"),
        (
            [f"https://{P}/{n}" for n in range(11)],
            "приоритетных страниц — не больше 10 — оставьте десять",
        ),
        (f"https://{P}/a", "страницы — списком строк: введите каждую страницу отдельно"),
        (None, "страницы — списком строк: введите каждую страницу отдельно"),
        ([f"https://blog.{P}/c"], "страница 1 не на домене аудита — укажите страницу этого сайта"),
        (
            ["https://example.com/d"],
            "страница 1 не на домене аудита — укажите страницу этого сайта",
        ),
        ([f"https://{P}:8443/a"], "страница 1: порт — только 80 или 443 — уберите порт"),
        ([f"ftp://{P}/e"], "страница 1: только http или https — укажите полный адрес страницы"),
        (["/relative"], "страница 1: только http или https — укажите полный адрес страницы"),
        # 2049 — путь с запросом, как в строке примера: длина — вместе с запросом.
        (
            [f"https://{P}/" + "a" * 2041 + "?b=1234"],
            "страница 1 длиннее 2048 знаков — сократите адрес",
        ),
        (
            [f"https://\u043f\u0440\u0438\t{WORD[3:]}.example/a"],
            "страница 1: управляющий знак — введите адрес одной строкой",
        ),
        ([f"https://{P}/a\x00"], "страница 1: управляющий знак — введите адрес одной строкой"),
        ([f"https://{P}/a\x7f"], "страница 1: управляющий знак — введите адрес одной строкой"),
        ([f"https://{P}/a\n"], "страница 1: управляющий знак — введите адрес одной строкой"),
        ([f"https://{P}/a\ud800"], "страница 1: управляющий знак — введите адрес одной строкой"),
        ([5], "страница 1 — не адрес: введите адрес строкой"),
        ([f"https://{P}:abc/a"], "страница 1 не разобрана — проверьте адрес"),
        (["https://[::1/a"], "страница 1 не разобрана — проверьте адрес"),
        ([f"https://{WORD}..example/a"], "страница 1 не разобрана — проверьте адрес"),
        (
            [f"https://\u043f\u0440\u0438\u200b{WORD[3:]}.example/a"],
            "страница 1: знак, который стандарты читают по-разному — наберите адрес без него",
        ),
    ],
    ids=case_id,
)
def test_a343_page_refusals_in_words(pages: object, text: str) -> None:
    """A343: отказ страницам — текстом целиком, с номером позиции; текста исключений нет."""
    assert page_refusal(pages) == text


def test_a343_missing_pages_key_is_refused() -> None:
    """A343: ключа страниц нет — «укажите хотя бы одну приоритетную страницу»."""
    raw = params()
    del raw["priority_pages"]
    with pytest.raises(AuditRefusedError) as caught:
        check_params(raw)
    assert str(caught.value) == "укажите хотя бы одну приоритетную страницу"


@pytest.mark.parametrize(
    "page", [f"https://user:{PASS_WORDS}@{P}/a", f"https://:{PASS_WORDS}@{P}/a"]
)
def test_a343_page_credentials_are_refused_without_the_password(page: str) -> None:
    """A343: имя и пароль в странице — отказ; пароля нет ни в тексте, ни в выходе `page_path`."""
    text = page_refusal([page])
    assert (text, PASS_WORDS in text, page_path(page, CANON)) == (
        "страница 1: адрес с именем и паролем не принимается — уберите их",
        False,
        PageRefusal.CREDENTIALS,
    )


def test_a343_deviation_in_the_page_host_asks_for_the_ace() -> None:
    """A343: при домене `xn--strae-oqa.example` страница с `\u00df` в хосте — просьба о виде ACE."""
    raw = params(domain="xn--strae-oqa.example", priority_pages=["https://stra\u00dfe.example/a"])
    with pytest.raises(AuditRefusedError) as caught:
        check_params(raw)
    assert str(caught.value) == (
        "страница 1: знак, который стандарты читают по-разному — введите адрес в виде xn--… "
        "(punycode)"
    )


@pytest.mark.parametrize(
    ("pages", "paths"),
    [
        ([f"https://{P}/a", f"https://{P}/a/"], ["/a", "/a/"]),
        ([f"https://{P}/a ", f"https://{P}/a"], ["/a"]),
        (
            [
                f"https://{P}/\u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0430",
                f"https://{P}/%d1%81%d1%82%d1%80%d0%b0%d0%bd%d0%b8%d1%86%d0%b0",
            ],
            ["/%D1%81%D1%82%D1%80%D0%B0%D0%BD%D0%B8%D1%86%D0%B0"],
        ),
        ([f"https://{P}/a%2Fb", f"https://{P}/a/b"], ["/a%2Fb", "/a/b"]),
        ([f"https://www.www.{P}/c"], ["/c"]),
        ([f"https://{P}/aX", f"https://{P}/b\u00a0"], ["/aX", "/b%C2%A0"]),
    ],
)
def test_a343_page_identity_and_percent_form(pages: list[str], paths: list[str]) -> None:
    """A343: `/a` и `/a/` — две страницы; пробел в конце срезан; процентная форма сведена без
    раскрытия `%2F`; оба `www.` сняты. Сверх строк (живые мутанты mutmut у обрезки
    `page_path`): режется только пробел — `X` и U+00A0 в конце пути остаются."""
    assert check_params(params(priority_pages=pages)).priority_pages == paths


def test_a343_page_path_directly_returns_members_without_text() -> None:
    """A343: `page_path` напрямую с каноном П — путь или причина членом перечисления. Сверх строк
    (живой мутант mutmut у `parse`): хост с портом режется по последнему «:» — страница IPv6 с
    зоной «..» и портом «не разобрана», а не чужая."""
    found = [
        page_path(f"https://www.{P}/c", CANON),
        page_path("https://example.com/d", CANON),
        page_path(f"https://{WORD}..example/a", CANON),
        page_path(f"https://{P}/a\n", CANON),
        page_path("https://stra\u00dfe.example/a", "xn--strae-oqa.example"),
        page_path(f"https://\u043f\u0440\u0438\u200b{WORD[3:]}.example/a", CANON),
        page_path("https://[fe80::1%25a..b]:443/x", CANON),
    ]
    assert found == [
        "/c",
        PageRefusal.FOREIGN,
        PageRefusal.UNPARSED,
        PageRefusal.CONTROL,
        PageRefusal.DEVIATION,
        PageRefusal.INVISIBLE,
        PageRefusal.UNPARSED,
    ]
