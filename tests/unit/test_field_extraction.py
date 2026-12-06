"""Finding field values in a project's sources (TF9), with a scripted model.

The model only reports evidence; these tests pin what the code then decides: that a
value no source holds is never kept, that a found value always has a real quote,
and that two different values make a field uncertain however the model put it.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import pytest

from offline_analyzer.core.models import (
    FieldKind,
    FieldLocation,
    FieldPart,
    FieldStatus,
    MarkerStyle,
    TemplateField,
)
from offline_analyzer.services.field_extraction import (
    FieldExtractor,
    SourceText,
    prompt_for,
    schema_for,
)


class Scripted:
    """Answers each call with the next reply, and keeps what each call asked."""

    name = "scripted"

    def __init__(self, *replies: Any) -> None:
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages: Sequence[Any], **options: Any) -> str:
        self.calls.append({"prompt": messages[-1]["content"], **options})
        return self.replies[min(len(self.calls), len(self.replies)) - 1]

    def complete(self, prompt: str, **options: Any) -> str:  # pragma: no cover - unused
        raise AssertionError("extraction uses chat")

    def count_tokens(self, text: str) -> int:
        return len(text.split())


def _field(key: str = "city", kind: FieldKind = FieldKind.TEXT, **extra: Any) -> TemplateField:
    marker = FieldLocation(
        part=FieldPart.BODY, style=MarkerStyle.PLACEHOLDER, marker=f"{{{{{key}}}}}"
    )
    return TemplateField(key=key, label=key, kind=kind, locations=[marker], **extra)


CV = SourceText("s1", "old_cv.pdf", 2, "Maya Rahal, Beirut. Expected graduation 2025.")
NOTES = SourceText("s2", "notes.txt", 1, "I now graduate in 2026. Phone: none yet.")


def _seen(
    value: str, source: str = "s1", page: int = 2, quote: str | None = None
) -> dict[str, Any]:
    return {"value": value, "source": source, "page": page, "quote": quote or value}


def _extract(
    model: Scripted,
    fields: Sequence[TemplateField],
    pages: Sequence[SourceText],
    budget: int = 1000,
):
    return FieldExtractor(model, budget_tokens=budget, max_tokens=500, think=True).extract(
        fields, pages
    )


def test_a_value_the_sources_give_once_is_found_with_its_source_page_and_quote() -> None:
    model = Scripted({"city": {"occurrences": [_seen("Beirut", quote="Maya Rahal, Beirut")]}})

    city = _extract(model, [_field()], [CV]).values["city"]

    assert (city.status, city.value, city.source_id, city.page) == (
        FieldStatus.FOUND,
        "Beirut",
        "s1",
        2,
    )
    assert city.quote == "Maya Rahal, Beirut"
    assert model.calls[0]["think"] is True and model.calls[0]["json_schema"]["required"] == ["city"]


def test_a_value_no_source_holds_is_dropped_and_the_field_is_missing() -> None:
    model = Scripted({"city": {"occurrences": [_seen("Tripoli")]}})

    report = _extract(model, [_field()], [CV])

    assert report.values["city"].status is FieldStatus.MISSING
    assert report.values["city"].value is None
    assert report.dropped == ["city: 'Tripoli' is in no source"]


def test_a_quote_the_page_does_not_hold_is_replaced_by_the_value_itself() -> None:
    model = Scripted(
        {"city": {"occurrences": [_seen("Beirut", quote="She lives in lovely Beirut")]}}
    )

    city = _extract(model, [_field()], [CV]).values["city"]

    assert city.status is FieldStatus.FOUND and city.quote == "Beirut"


def test_a_wrong_citation_is_corrected_to_the_page_that_holds_the_value() -> None:
    model = Scripted({"year": {"occurrences": [_seen("2026", source="s1", page=2)]}})

    year = _extract(model, [_field("year")], [CV, NOTES]).values["year"]

    assert (year.source_id, year.page) == ("s2", 1)


def test_two_different_values_make_the_field_uncertain_and_keep_both() -> None:
    model = Scripted({"year": {"occurrences": [_seen("2025"), _seen("2026", source="s2", page=1)]}})

    year = _extract(model, [_field("year")], [CV, NOTES]).values["year"]

    assert year.status is FieldStatus.UNCERTAIN and year.candidates == ["2025", "2026"]
    assert year.value is None


def test_one_value_written_two_ways_is_one_value_kept_at_its_barest() -> None:
    pages = [
        SourceText("a", "ad.txt", 1, "Apply to: Ms. Dana Aziz, Hiring Manager"),
        SourceText("b", "me.txt", 1, "Write to Dana Aziz"),
    ]
    model = Scripted(
        {"recipient": {"occurrences": [_seen("Ms. Dana Aziz", "a", 1), _seen("Dana Aziz", "b", 1)]}}
    )

    recipient = _extract(model, [_field("recipient")], pages).values["recipient"]

    assert recipient.status is FieldStatus.FOUND and recipient.value == "Dana Aziz"


def test_long_sources_are_read_in_batches_and_disagreement_across_them_still_counts() -> None:
    first = SourceText("s1", "a.txt", 1, "Total agreed 11,900 USD " + "word " * 40)
    last = SourceText("s2", "b.txt", 1, "Grand total 12,400 USD " + "word " * 40)
    model = Scripted(
        {"total": {"occurrences": [_seen("11,900 USD", "s1", 1)]}},
        {"total": {"occurrences": [_seen("12,400 USD", "s2", 1)]}},
    )

    total = _extract(model, [_field("total")], [first, last], budget=60).values["total"]

    assert len(model.calls) == 2  # one page each: both together are over the budget
    assert (
        "Grand total" not in model.calls[0]["prompt"] and "Grand total" in model.calls[1]["prompt"]
    )
    assert total.status is FieldStatus.UNCERTAIN and total.candidates == [
        "11,900 USD",
        "12,400 USD",
    ]


def test_a_page_longer_than_the_budget_is_cut_between_paragraphs() -> None:
    page = SourceText("s1", "long.txt", 3, "\n".join(f"line {n} " + "word " * 10 for n in range(6)))
    model = Scripted({"city": {"occurrences": []}})

    _extract(model, [_field()], [page], budget=30)

    assert len(model.calls) >= 3
    assert all('page="3"' in call["prompt"] for call in model.calls)


def test_list_items_and_table_rows_are_pooled_across_batches_without_repeats() -> None:
    skills = _field("skills", FieldKind.LIST)
    jobs = _field("jobs", FieldKind.TABLE_ROW, columns=["title", "years"])
    pages = [
        SourceText(
            "s1", "cv.pdf", 1, "Skills: Python, SQL. Junior Developer 2023-2024 " + "x " * 30
        ),
        SourceText("s2", "notes.txt", 1, "Skills: SQL, Docker. Intern 2022 " + "x " * 30),
    ]
    row = {
        "cells": {"title": "Junior Developer", "years": "2023-2024"},
        "source": "s1",
        "page": 1,
        "quote": "Junior Developer",
    }
    model = Scripted(
        {
            "skills": {"items": [_seen("Python", "s1", 1), _seen("SQL", "s1", 1)]},
            "jobs": {"rows": [row]},
        },
        {
            "skills": {"items": [_seen("sql", "s2", 1), _seen("Docker", "s2", 1)]},
            "jobs": {
                "rows": [
                    {
                        "cells": {"title": "Intern", "years": "2022"},
                        "source": "s2",
                        "page": 1,
                        "quote": "Intern",
                    },
                    row,
                ]
            },
        },
    )

    values = _extract(model, [skills, jobs], pages, budget=45).values

    assert values["skills"].value == ["Python", "SQL", "Docker"]
    assert values["jobs"].value == [
        {"title": "Junior Developer", "years": "2023-2024"},
        {"title": "Intern", "years": "2022"},
    ]
    assert values["jobs"].status is FieldStatus.FOUND


def test_a_row_cell_the_sources_disagree_on_makes_the_rows_uncertain() -> None:
    jobs = _field("education", FieldKind.TABLE_ROW, columns=["degree", "year"])
    row = {
        "cells": {"degree": "BSc", "year": "2025 or 2026"},
        "source": "s1",
        "page": 2,
        "quote": "2025",
    }
    pages = [SourceText("s1", "cv.pdf", 2, "BSc, graduation 2025"), NOTES]

    education = _extract(Scripted({"education": {"rows": [row]}}), [jobs], pages).values[
        "education"
    ]

    assert education.status is FieldStatus.UNCERTAIN and education.candidates == ["2025 or 2026"]


def test_a_row_with_a_cell_no_source_holds_is_dropped() -> None:
    jobs = _field("jobs", FieldKind.TABLE_ROW, columns=["title"])
    row = {"cells": {"title": "Astronaut"}, "source": "s1", "page": 2, "quote": "Astronaut"}

    report = _extract(Scripted({"jobs": {"rows": [row]}}), [jobs], [CV])

    assert report.values["jobs"].status is FieldStatus.MISSING
    assert report.dropped == ["jobs: a row with 'Astronaut' is in no source"]


def test_a_line_signed_by_hand_is_never_asked_for() -> None:
    signature = _field("signature", leave_blank=True)
    model = Scripted({"city": {"occurrences": []}})

    report = _extract(model, [_field(), signature], [CV])

    assert "signature" not in report.values
    assert "signature" not in model.calls[0]["prompt"]


def test_a_reply_that_is_not_json_is_asked_again_once_then_counted() -> None:
    model = Scripted("not json", "still not")

    report = _extract(model, [_field()], [CV])

    assert len(model.calls) == 2 and report.invalid_calls == 1
    assert report.values["city"].status is FieldStatus.MISSING


def test_with_no_sources_nothing_is_asked_and_everything_is_missing() -> None:
    model = Scripted("{}")

    report = _extract(model, [_field()], [])

    assert model.calls == [] and report.values["city"].status is FieldStatus.MISSING


def test_the_prompt_asks_for_bare_values_and_tags_each_source() -> None:
    prompt = prompt_for([_field(), _field("jobs", FieldKind.TABLE_ROW, columns=["title"])], [CV])

    assert '"Nadia Karam", not "Nadia Karam, Managing Director"' in prompt
    assert '- city (text): shown as "{{city}}"' in prompt
    assert "- jobs (table rows; columns: title)" in prompt
    assert '<source id="s1" file="old_cv.pdf" page="2">' in prompt


def test_the_schema_asks_for_evidence_for_every_field() -> None:
    fields = [
        _field(),
        _field("skills", FieldKind.LIST),
        _field("jobs", FieldKind.TABLE_ROW, columns=["a", "b"]),
    ]
    schema: Any = schema_for(fields)

    assert schema["required"] == ["city", "skills", "jobs"]
    seen = schema["properties"]["city"]["properties"]["occurrences"]["items"]
    assert seen["required"] == ["value", "source", "page", "quote"]
    rows = schema["properties"]["jobs"]["properties"]["rows"]["items"]["properties"]["cells"]
    assert rows["required"] == ["a", "b"]
    assert "items" in schema["properties"]["skills"]["properties"]


@pytest.mark.parametrize("text", ["Beirut", "  beirut. "])
def test_a_value_in_any_case_or_spacing_is_still_grounded(text: str) -> None:
    model = Scripted({"city": {"occurrences": [_seen(text)]}})

    assert _extract(model, [_field()], [CV]).values["city"].status is FieldStatus.FOUND


def test_pieces_of_one_listed_mention_are_joined_back_into_one_value() -> None:
    line = SourceText("s1", "cv.pdf", 2, "SKILLS Python, SQL, Git and Docker")
    quote = "Python, SQL, Git and Docker"
    model = Scripted(
        {
            "skills": {
                "occurrences": [
                    _seen(v, "s1", 2, quote) for v in ("SQL", "Python", "Git", "Docker")
                ]
            }
        }
    )

    skills = _extract(model, [_field("skills")], [line]).values["skills"]

    assert (skills.status, skills.value) == (FieldStatus.FOUND, "Python, SQL, Git, Docker")


def test_two_values_in_one_quote_that_are_not_a_list_still_disagree() -> None:
    line = SourceText("s1", "notes.txt", 1, "graduation was 2025, but now it is 2026")
    quote = "graduation was 2025, but now it is 2026"
    model = Scripted(
        {"year": {"occurrences": [_seen("2025", "s1", 1, quote), _seen("2026", "s1", 1, quote)]}}
    )

    year = _extract(model, [_field("year")], [line]).values["year"]

    assert year.status is FieldStatus.UNCERTAIN and year.candidates == ["2025", "2026"]


def test_rows_that_differ_in_one_column_are_one_row_the_sources_disagree_on() -> None:
    education = _field("education", FieldKind.TABLE_ROW, columns=["degree", "year"])
    pages = [SourceText("s1", "cv.pdf", 2, "BSc in Computer Science, graduation 2025"), NOTES]
    rows = [
        {
            "cells": {"degree": "BSc in Computer Science", "year": "2025"},
            "source": "s1",
            "page": 2,
            "quote": "2025",
        },
        {
            "cells": {"degree": "BSc in Computer Science", "year": "2026"},
            "source": "s2",
            "page": 1,
            "quote": "2026",
        },
    ]

    value = _extract(Scripted({"education": {"rows": rows}}), [education], pages).values[
        "education"
    ]

    assert value.value == [{"degree": "BSc in Computer Science", "year": "2025 or 2026"}]
    assert value.status is FieldStatus.UNCERTAIN and value.candidates == ["2025 or 2026"]
