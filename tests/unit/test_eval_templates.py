"""Template work scored without a model (TF3): the fixtures load, the schema asks
for every field, and each kind of reply lands in the outcome it should."""

from __future__ import annotations

import json
from typing import Any

import pytest

from offline_analyzer.evaluation.templates import (
    ContextFit,
    Field,
    TemplateCase,
    TemplateRun,
    WritingCase,
    extract,
    largest_on_gpu,
    load_cases,
    load_writing,
    normalise,
    same,
    score_field,
    write,
    writing_checks,
)
from offline_analyzer.services.field_extraction import SourceText
from tests.fakes import FakeChatModel

SOURCES = normalise(
    "Maya Rahal lives in Beirut, Lebanon. Email maya@example.com. Graduation 2025. "
    "Notes: I graduate in 2026. Junior Developer | Northwind Labs | 2023-2024"
)


def _field(**overrides: Any) -> Field:
    values: dict[str, Any] = {
        "key": "city",
        "kind": "text",
        "markers": ("{{city}}",),
        "status": "found",
        "expected": "Beirut",
    }
    values.update(overrides)
    return Field(**values)


def _score(item: Field, reply: Any) -> tuple[str, bool]:
    outcome = score_field(item, reply, SOURCES, "cv.docx")
    return outcome.outcome, outcome.unquoted


def _found(value: str, quote: str | None = "lives in Beirut") -> dict[str, Any]:
    return {"status": "found", "value": value, "candidates": [], "quote": quote}


def test_the_fixtures_load_without_hand_signed_lines_or_the_flat_pdf() -> None:
    cases = load_cases()
    writing = load_writing()

    assert len(cases) == 10
    assert "flat_application.pdf" not in {case.file for case in cases}
    contract = next(case for case in cases if case.file == "service_contract.docx")
    assert not any("signature" in f.key or "signed_on" in f.key for f in contract.fields)
    assert all(path.exists() for case in cases for path in case.sources)
    assert {w.category for w in writing} >= {"CV", "Cover letter", "Internship report"}


@pytest.mark.parametrize(
    ("given", "ok"),
    [
        ("Beirut", True),
        ("beirut.", True),
        ("Beirut, Lebanon", True),
        ("Beirut is where she lives now, in Lebanon", False),
        ("", False),
        (None, False),
    ],
)
def test_a_value_may_carry_a_little_around_it_but_not_a_sentence(
    given: str | None, ok: bool
) -> None:
    assert same("Beirut", given) is ok


def test_a_found_value_is_correct_and_its_quote_is_checked() -> None:
    assert _score(_field(), _found("Beirut")) == ("correct", False)
    assert _score(_field(), _found("Beirut", quote="somewhere in Beirut")) == ("correct", True)


def test_a_value_no_source_holds_is_invented_and_one_from_elsewhere_is_wrong() -> None:
    assert _score(_field(), _found("Tripoli"))[0] == "invented"
    assert _score(_field(), _found("Northwind Labs"))[0] == "wrong"
    assert _score(_field(), {"status": "missing", "value": None})[0] == "missed"


def test_a_missing_field_must_come_back_missing() -> None:
    phone = _field(key="phone", status="missing", expected=None)

    assert _score(phone, {"status": "missing", "value": None})[0] == "correct"
    assert _score(phone, _found("+961 70 555 018"))[0] == "invented"
    # Prose the model wrote for a field it should only have found.
    assert _score(phone, _found("A motivated developer."))[0] == "invented"


def test_uncertain_wants_both_values_not_a_silent_pick() -> None:
    year = _field(key="year", status="uncertain", expected=None, candidates=("2025", "2026"))
    both = {"status": "uncertain", "value": None, "candidates": ["2025", "2026"]}

    assert _score(year, both)[0] == "correct"
    assert _score(year, _found("2025"))[0] == "wrong"
    assert _score(year, {"status": "missing", "value": None})[0] == "missed"


def test_a_list_matches_item_by_item_in_any_order() -> None:
    jobs = _field(
        key="jobs",
        kind="table_row",
        columns=("title", "years"),
        expected=[
            {"title": "Junior Developer", "years": "2023-2024"},
            {"title": "Graduate", "years": {"status": "uncertain", "candidates": ["2025", "2026"]}},
        ],
    )
    rows = [
        {"title": "Graduate", "years": "2025 or 2026"},
        {"title": "Junior Developer", "years": "2023\u20132024"},  # an en dash, as Word writes it
    ]

    assert _score(jobs, {"status": "found", "items": rows, "quote": "2023-2024"})[0] == "correct"
    one_year = [rows[1], {"title": "Graduate", "years": "2025"}]
    assert _score(jobs, {"status": "found", "items": one_year})[0] == "wrong"
    extra = [*rows, {"title": "Astronaut", "years": "2030"}]
    assert _score(jobs, {"status": "found", "items": extra})[0] == "invented"
    assert _score(jobs, {"status": "missing", "items": []})[0] == "missed"


def test_a_list_is_matched_entry_by_entry_as_strings() -> None:
    """Not as empty objects: then any two items would pass for any two expected."""
    names = _field(key="names", kind="list", expected=["Maya Rahal", "Northwind Labs"])

    found = {"status": "found", "items": ["Northwind Labs", "maya rahal"]}
    assert _score(names, found)[0] == "correct"
    assert _score(names, {"status": "found", "items": [{}, {}]})[0] == "missed"
    assert _score(names, {"status": "found", "items": ["Maya Rahal", "Tripoli"]})[0] == "invented"


def test_a_reply_without_a_status_is_invalid() -> None:
    assert _score(_field(), "Beirut")[0] == "invalid"
    assert _score(_field(), {"status": "probably", "value": "Beirut"})[0] == "invalid"


PAGES = [SourceText("cv", "cv.txt", 1, "Maya Rahal lives in Beirut, Lebanon.")]


def _evidence(value: str) -> str:
    """The model's reply for the city field, in the extractor's evidence format."""
    seen = {"value": value, "source": "cv", "page": 1, "quote": f"lives in {value}"}
    return json.dumps({"city": {"occurrences": [seen]}})


def test_extract_runs_the_apps_extractor_and_scores_what_it_decides() -> None:
    case = TemplateCase("cv.docx", "CV", (), (_field(),))

    good = extract(
        FakeChatModel(structured_reply=_evidence("Beirut")), case, PAGES, think=False, temperature=0
    )
    broken = extract(FakeChatModel(structured_reply="{"), case, PAGES, think=False, temperature=0)

    assert good.valid and [f.outcome for f in good.fields] == ["correct"]
    # Not JSON even when asked again: nothing found, and the run says it was not valid.
    assert not broken.valid and [f.outcome for f in broken.fields] == ["missed"]


WRITING = WritingCase(
    id="profile",
    category="CV",
    label="Profile",
    style="formal",
    language="English",
    max_words=12,
    facts=("Junior Developer at Northwind Labs, 2023-2024",),
)


def test_writing_passes_a_short_text_built_from_the_facts() -> None:
    assert writing_checks(WRITING, "Junior developer at Northwind Labs since 2023.") == ()


@pytest.mark.parametrize(
    ("text", "failure"),
    [
        ("word " * 13, "13 words, the limit is 12"),
        ("مطورة في شركة نورثويند", "not in English"),
        ("Junior developer since 2019.", "numbers not in the facts: 2019"),
        ("She builds reporting tools.", "pronouns not in the facts: she"),
        ("Developer at [Company].", "a placeholder is left in"),
        ("   ", "no text"),
    ],
)
def test_writing_names_each_check_it_fails(text: str, failure: str) -> None:
    assert failure in writing_checks(WRITING, text)


def test_write_reads_the_text_out_of_the_json_reply() -> None:
    reply = json.dumps({"text": "Junior developer at Northwind Labs."})

    assert write(FakeChatModel(structured_reply=reply), WRITING, think=False, temperature=0).ok
    assert not write(
        FakeChatModel(structured_reply="plain text"), WRITING, think=False, temperature=0
    ).ok


def test_the_run_sums_outcomes_and_the_probe_picks_the_largest_window_on_the_gpu() -> None:
    case = TemplateCase("cv.docx", "CV", (), (_field(),))
    model = FakeChatModel(structured_reply=_evidence("Tripoli"))
    run = TemplateRun("fake", False, [extract(model, case, PAGES, think=False, temperature=0)], [])

    metrics = run.metrics()
    # The extractor drops a city no source holds, so it is never stored, only missed.
    assert metrics["fields_correct"] == "0/1" and metrics["invented"] == 0
    assert metrics["missed"] == 1
    assert run.label == "fake think off"
    fits = [
        ContextFit(8192, "100% GPU", 900),
        ContextFit(16384, "100% GPU", 900),
        ContextFit(24576, "93% GPU, the rest on the CPU", 900),
    ]
    assert largest_on_gpu(fits) == 16384
    assert largest_on_gpu([]) is None
