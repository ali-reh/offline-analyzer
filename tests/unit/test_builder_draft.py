"""Draft mode (Ali, 2026-11-06, with a ChatGPT screenshot: "i need such level of
experience"): a proposal, report or letter about something is written whole -- tailored
sections, real content -- with [brackets] for what was not said, never invented."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder import rules
from offline_analyzer.builder.ops import apply_ops
from offline_analyzer.services.assistant import Assistant, Intent
from tests.builder_support import ScriptedModel, builder

CONFERENCE: dict[str, Any] = {
    "doc_type": "proposal",
    "name": "Conference proposal",
    "header": {
        "title": "Lebanon and Israel: Prospects for Stability",
        "subtitle": "Conference proposal",
        "details": ["Organized by: [Organizing institution]", "Date: [Date]"],
    },
    "sections": [
        {
            "title": "Introduction",
            "kind": "text",
            "paragraphs": [
                "A neutral academic conference on the long dispute and the paths to stability, "
                "held over 3 days with 250 participants."
            ],
        },
        {
            "title": "Objectives",
            "kind": "list",
            "items": ["Map the main issues", "Bring experts together", "Propose next steps"],
        },
        {
            "title": "Themes",
            "kind": "list",
            "items": ["Session 1: History", "Session 2: Borders", "Session 3: Economy"],
        },
        {
            "title": "Participants",
            "kind": "text",
            "paragraphs": ["Academics, diplomats and civil society."],
        },
        {
            "title": "Logistics",
            "kind": "pairs",
            "pairs": [
                {"label": "Venue", "value": "[Venue]"},
                {"label": "Budget", "value": "$45,000"},
            ],
        },
        {
            "title": "Expected outcomes",
            "kind": "list",
            "items": ["A shared report", "A network of experts", "Recommendations for 2027"],
        },
    ],
}


def _made(tmp_path: Path, request: str, reply: dict[str, Any] = CONFERENCE) -> Any:
    model = ScriptedModel([reply])
    result = builder(model).make_document(request, tmp_path)
    return result, model


def test_a_proposal_about_something_is_drafted_whole(tmp_path: Path) -> None:
    result, model = _made(
        tmp_path, "make a proposal for a politics conference about lebanon and israel"
    )
    assert "Skill: drafting a complete document" in model.prompts[-1]
    assert [s.title for s in result.state.sections][:3] == ["Introduction", "Objectives", "Themes"]
    assert result.state.role == "document" and result.path.name.startswith("Lebanon and Israel")


def test_numbers_not_given_become_brackets(tmp_path: Path) -> None:
    result, _ = _made(
        tmp_path, "make a proposal for a politics conference about lebanon and israel"
    )
    words = " ".join(result.state.texts())
    for invented in ("250", "45,000", "2027"):
        assert invented not in words
    assert "[…]" in words
    assert "Session 1" in words and "3 days" in words  # one digit: a count or a number in a list


def test_numbers_given_stay(tmp_path: Path) -> None:
    result, _ = _made(
        tmp_path, "proposal for a 3 day conference with 250 participants, budget $45,000, in 2027"
    )
    words = " ".join(result.state.texts())
    assert "250" in words and "$45,000" in words and "2027" in words


def test_the_reply_lists_what_to_fill(tmp_path: Path) -> None:
    result, _ = _made(
        tmp_path, "make a proposal for a politics conference about lebanon and israel"
    )
    assert "[Organizing institution]" in result.reply and "[Date]" in result.reply


def test_a_bracket_is_filled_by_saying_it(tmp_path: Path) -> None:
    result, _ = _made(
        tmp_path, "make a proposal for a politics conference about lebanon and israel"
    )
    reading = rules.read("the date is 12 May 2026", result.state)
    after = apply_ops(result.state, reading.ops).state
    assert "Date: 12 May 2026" in after.header.details


def test_an_arabic_draft_is_right_to_left_and_in_arabic_script(tmp_path: Path) -> None:
    arabic = {
        "doc_type": "proposal",
        "name": "مقترح",
        "header": {"title": "مؤتمر حول لبنان", "details": ["[التاريخ]"]},
        "sections": [
            {"title": "الthemes / الجلسات", "kind": "list", "items": ["لبنان وישראל"]},  # noqa: RUF001 -- the mixed heading the model wrote
            {"title": "المقدمة", "kind": "text", "paragraphs": ["نص"]},
            {"title": "الأهداف", "kind": "list", "items": ["هدف"]},
            {"title": "المشاركون", "kind": "text", "paragraphs": ["نص"]},
        ],
    }
    result, model = _made(
        tmp_path, "arabic proposal for a politics conference about lebanese problems", arabic
    )
    state = result.state
    assert state.language == "ar" and state.typography.align == "right"
    assert "ARABIC" in model.prompts[-1]
    assert state.sections[0].title == "الجلسات"
    assert state.sections[0].items == ["لبنان وإسرائيل"]


@pytest.mark.parametrize(
    "request_text",
    ["a cv for Lina Haddad, data analyst", "an invoice from Cedar Web to Byblos Bakery"],
)
def test_documents_from_facts_are_still_filled_not_drafted(
    request_text: str, tmp_path: Path
) -> None:
    model = ScriptedModel([{"full_name": "Lina Haddad"}])
    builder(model).make_document(request_text, tmp_path)
    assert "Skill: filling a template" in model.prompts[-1]


@pytest.mark.parametrize(
    "request_text",
    [
        "arabic proposal for a politics conference about lebanese problems with israel",
        "a cover letter for the analyst job at Nexa",
        "proposal about solar energy for our village",
        "مقترح مشروع عن الطاقة الشمسية",
        "report on Q3 sales",
    ],
)
def test_a_document_named_without_a_verb_is_made(request_text: str) -> None:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assert assistant.plan(request_text).intent is Intent.MAKE_DOCUMENT


@pytest.mark.parametrize(
    "request_text",
    ["the proposal for Nexa", "what is a proposal?", "summarize the report", "hello"],
)
def test_not_every_document_word_is_a_request_to_make_one(request_text: str) -> None:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assert assistant.plan(request_text).intent is not Intent.MAKE_DOCUMENT


def test_a_request_that_points_back_carries_what_was_said() -> None:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    history = [
        {
            "role": "user",
            "content": "arabic proposal for a politics conference about lebanese problems",
        },
        {"role": "assistant", "content": "Here it is."},
    ]
    plan = assistant.plan("fill it now in arabic in my idea", history)  # type: ignore[arg-type]
    assert "politics conference about lebanese problems" in (plan.brief or "")
