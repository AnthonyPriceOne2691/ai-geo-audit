"""Параметры аудита (A344–A346): запросы, конкуренты, язык и страна, режим, лимит и пара против
списка пар аргументом — `check_params` и `check_locale` без базы. Знаки вне ASCII — кодами (L128);
тексты отказов — литералами спеки, сверка целиком (L124, L159)."""

from __future__ import annotations

import pytest

from ai_geo_audit.audits.domain import AuditRefusedError
from ai_geo_audit.audits.params import Params, check_locale, check_params

#: Домен П, пары — тем видом, что отдаёт `current`: списками `[страна, язык]`.
P = "\u043f\u0440\u0438\u043a\u043b\u0430\u0434.example"
PAIRS = [["UA", "uk"], ["UA", "en"], ["PL", "uk"], ["PL", "pl"]]
#: «Бренд » и буквы А–Д; «бренд а»; «окна».
BRAND = "\u0411\u0440\u0435\u043d\u0434 "
A, B, V, G, D = "\u0410", "\u0411", "\u0412", "\u0413", "\u0414"
BRAND_A_LOWER = "\u0431\u0440\u0435\u043d\u0434 \u0430"
WINDOWS = "\u043e\u043a\u043d\u0430"
QUERY_CONTROL = "запрос 1: управляющий знак — введите запрос одной строкой"
RIVAL_CONTROL = "конкурент 1: управляющий знак — введите название одной строкой"
LANGUAGE = "язык — две латинские буквы ISO 639-1 — выберите язык из списка"
COUNTRY = "страна — две латинские буквы ISO 3166-1 — выберите страну из списка"
MODE = "режим — срочный или экономный — выберите режим"
LIMIT = "лимит страниц — 500, 2000 или 10 000 — выберите один из трёх"


def case_id(value: object) -> str:
    """Имя случая в ASCII: суррогат в имени не записать в кэш pytest."""
    return ascii(value)[:60]


def params(**fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "domain": P,
        "language": "uk",
        "country": "UA",
        "mode": "economy",
        "priority_pages": [f"https://{P}/"],
    }
    return base | fields


def without(key: str) -> dict[str, object]:
    raw = params()
    raw.pop(key, None)
    return raw


def refusal(raw: dict[str, object]) -> str:
    with pytest.raises(AuditRefusedError) as caught:
        check_params(raw)
    return str(caught.value)


def locale_refusal(params_: Params, locales: list[list[str]]) -> str:
    with pytest.raises(AuditRefusedError) as caught:
        check_locale(params_, locales)
    return str(caught.value)


def test_a344_queries_folded_in_order_and_trimmed() -> None:
    """A344: пять разных и повтор первого — пять по порядку; повтор после обрезки свёрнут, пишется
    обрезанный; 500 знаков и 100 разных — проходят; без ключа — запросов нет."""
    five = ["q1", "q2", "q3", "q4", "q5", "q1"]
    assert check_params(params(queries=five)).queries == ["q1", "q2", "q3", "q4", "q5"]
    assert check_params(params(queries=[WINDOWS, WINDOWS + " "])).queries == [WINDOWS]
    assert check_params(params(queries=["a" * 500])).queries == ["a" * 500]
    hundred = [f"q{n}" for n in range(100)]
    assert check_params(params(queries=hundred)).queries == hundred
    assert check_params(without("queries")).queries == []


def test_a344_list_edges_keep_letters_and_spaces_outside_ascii() -> None:
    """A344, сверх строк примера (живые мутанты mutmut у обрезки списков): режется только
    пробел — `X` по краю остаётся, U+3000 по краю — тоже: такой запрос с тем же без него не
    свёрнут (спека, «Чего защита не ловит»)."""
    queries = ["X-ray", WINDOWS + "\u3000", WINDOWS]
    assert check_params(params(queries=queries)).queries == queries


@pytest.mark.parametrize(
    ("queries", "text"),
    [
        (["q1", "   "], "запрос 2 пустой — уберите его или впишите текст"),
        (["a", "a", "  "], "запрос 3 пустой — уберите его или впишите текст"),
        (["a" * 501], "запрос 1 длиннее 500 знаков — сократите запрос"),
        ([f"q{n}" for n in range(101)], "запросов — не больше 100 — уберите лишние"),
        (["a\nb"], QUERY_CONTROL),
        (["ab\n"], QUERY_CONTROL),
        (["a\x00b"], QUERY_CONTROL),
        (["a\x7fb"], QUERY_CONTROL),
        (["a\ud800b"], QUERY_CONTROL),
        (["a\u2028b"], QUERY_CONTROL),
        (["a\u2029b"], QUERY_CONTROL),
        (["a\x85b"], QUERY_CONTROL),
        ([5], "запрос 1 — не текст: введите запрос строкой"),
        (WINDOWS, "запросы — списком строк: введите каждый запрос отдельно"),
        (None, "запросы — списком строк: введите каждый запрос отдельно"),
    ],
    ids=case_id,
)
def test_a344_query_refusals_in_words(queries: object, text: str) -> None:
    """A344: номер — во вводе, до свёртки; управляющие знаки — C0, C1, DEL, U+2028, U+2029
    (сверх строки), суррогат."""
    assert refusal(params(queries=queries)) == text


def test_a345_competitors_folded_by_casefold_first_spelling_kept() -> None:
    """A345: «Бренд А» и «бренд а» — одно, остаётся первое написание; 200 знаков и 200 с U+00DF
    первым (после `casefold` — 201) — проходят: длина — до свёртки; без ключа — конкурентов нет."""
    rivals = [BRAND + A, BRAND_A_LOWER, BRAND + B, BRAND + V, BRAND + G, BRAND + D]
    expected = [BRAND + A, BRAND + B, BRAND + V, BRAND + G, BRAND + D]
    assert check_params(params(competitors=rivals)).competitors == expected
    assert check_params(params(competitors=["a" * 200])).competitors == ["a" * 200]
    sharp = "\u00df" + "a" * 199
    assert check_params(params(competitors=[sharp])).competitors == [sharp]
    assert check_params(without("competitors")).competitors == []


@pytest.mark.parametrize(
    ("competitors", "text"),
    [
        ([f"r{n}" for n in range(6)], "конкурентов — не больше 5 — уберите лишних"),
        (["   "], "конкурент 1 пустой — уберите его или впишите название"),
        (["a" * 201], "конкурент 1 длиннее 200 знаков — сократите название"),
        (["a\tb"], RIVAL_CONTROL),
        (["a\x00b"], RIVAL_CONTROL),
        (["a\x7fb"], RIVAL_CONTROL),
        (["a\ud800b"], RIVAL_CONTROL),
        ([5], "конкурент 1 — не текст: введите название строкой"),
        (BRAND + A, "конкуренты — списком строк: введите каждого конкурента отдельно"),
        (None, "конкуренты — списком строк: введите каждого конкурента отдельно"),
    ],
    ids=case_id,
)
def test_a345_competitor_refusals_in_words(competitors: object, text: str) -> None:
    """A345: отказ — текстом целиком, с номером позиции во вводе."""
    assert refusal(params(competitors=competitors)) == text


def test_a346_language_and_country_case_then_pair_from_the_list() -> None:
    """A346: язык `UK` и страна `ua` — `uk` и `UA`; `PL`–`pl` проходит; пары — списками."""
    checked = check_params(params(language="UK", country="ua"))
    assert (checked.language, checked.country) == ("uk", "UA")
    assert check_locale(checked, PAIRS) is checked
    polish = check_params(params(language="pl", country="PL"))
    assert check_locale(polish, PAIRS) is polish


def test_a346_pair_outside_the_list_is_refused() -> None:
    """A346: язык `pl` при стране `UA`; страна `DE`; пустой список пар аргументом."""
    assert locale_refusal(check_params(params(language="pl")), PAIRS) == (
        "язык не из списка для этой страны — выберите язык из списка"
    )
    assert locale_refusal(check_params(params(country="DE")), PAIRS) == (
        "страна не из списка настроек — выберите страну из списка"
    )
    assert locale_refusal(check_params(params()), []) == (
        "список стран и языков пуст — его задаёт Админ в настройках"
    )


def test_a346_params_carry_the_domain_canon_and_its_notes() -> None:
    """A346, сверх строк примера (живые мутанты mutmut у `check_params`): в параметрах — канон
    домена и его пометки, как у `normalize_domain`."""
    checked = check_params(params(domain="https://www." + P + "/"))
    assert (checked.domain, checked.notes) == (
        "xn--80aikifvh.example",
        ("схема отброшена", "www отброшен"),
    )


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        (params(language="u\u212a"), LANGUAGE),
        (params(language=None), LANGUAGE),
        (params(language=5), LANGUAGE),
        (without("language"), LANGUAGE),
        (params(country="\u00df"), COUNTRY),
        (params(country="U\u0410"), COUNTRY),
        (params(country=None), COUNTRY),
        (without("country"), COUNTRY),
        (params(language=None, country=None), LANGUAGE),  # язык раньше страны (порча второй Q07)
        (params(mode="fast"), MODE),
        (without("mode"), MODE),
        (params(mode=None), MODE),
        (params(page_limit=1500), LIMIT),
        (params(page_limit=2000.0), LIMIT),
        (params(page_limit=True), LIMIT),
        (params(page_limit="2000"), LIMIT),
        (params(page_limit=None), LIMIT),
        (params(domain="", sc_magic=True), "такого поля нет — уберите его"),
        (params(domain="", mode="fast"), "укажите домен"),
        (without("domain"), "укажите домен"),
    ],
    ids=case_id,
)
def test_a346_parameter_refusals_in_order_of_fields(raw: dict[str, object], text: str) -> None:
    """A346: формат языка и страны — до смены регистра; режим обязателен; лимит — `type(x) is
    int`; поле вне списка — первым, затем поля по порядку."""
    assert refusal(raw) == text


def test_a346_limit_and_mode_as_given_default_limit_2000() -> None:
    """A346: лимит 500 и 10 000 — как даны, без лимита — 2000; режим — как дан."""
    assert check_params(params(page_limit=500)).page_limit == 500
    assert check_params(params(page_limit=10000, mode="urgent"))[6:8] == ("urgent", 10000)
    assert check_params(params()).page_limit == 2000
