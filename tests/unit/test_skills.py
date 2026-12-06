"""Document skills: folders of instructions, one kind of document each, picked by the
request's words or on the chat card, and given to the model one at a time."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.authoring.spec import DocumentSpec
from offline_analyzer.services.document_maker import DocumentMaker, format_of
from offline_analyzer.services.skills import ENGINE_KINDS, Skills, read_skill

QUOTATION_REPLY = {
    "kind": "invoice",
    "theme": "ocean",
    "organization": "Greenway Bike Repair",
    "author": "Rami Sleiman, Owner",
    "date": "9 May 2025",
    "title": "Quotation Q-7",
    "subtitle": "Servicing 20 bikes",
    "blocks": [{"type": "paragraph", "text": "Twenty bikes, serviced in two weeks."}],
}


class _Model:
    name = "scripted"

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages: Sequence[dict[str, str]], **options: Any) -> str:
        self.calls.append({"prompt": messages[-1]["content"], **options})
        return self.replies.pop(0) if self.replies else "{}"

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def _write(folder: Path, name: str, text: str) -> Path:
    (folder / name).mkdir(parents=True, exist_ok=True)
    path = folder / name / "SKILL.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_apps_skills_load_with_an_example_of_their_own_kind() -> None:
    skills = Skills.builtin()
    assert {s.kind for s in skills} == set(ENGINE_KINDS)
    # Every kind the engine draws has a base skill of its own name.
    assert {s.kind for s in skills.base(deck=False)} == set(ENGINE_KINDS) - {"deck"}
    for skill in skills:
        assert skill.triggers and skill.rules, skill.name
        spec = DocumentSpec.model_validate(json.loads(skill.example))
        assert spec.kind == skill.kind, skill.name


@pytest.mark.parametrize(
    "text",
    [
        "no front matter at all",
        "---\nname: x\n---\nbody",  # no description
        "---\nname: x\ndescription: y\nkind: spreadsheet\n---\nbody",  # no such layout
        "---\nname: [unclosed\n---\nbody",  # not YAML
    ],
)
def test_a_skill_that_cannot_be_used_is_skipped(tmp_path: Path, text: str) -> None:
    assert read_skill(_write(tmp_path, "bad", text)) is None


def test_the_persons_skills_add_kinds_and_replace_the_apps(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "lesson-plan",
        "---\nname: lesson-plan\ndescription: A lesson plan. Use for a lesson plan.\n"
        "kind: report\ntriggers: [lesson plan]\n---\n- Aims, then activities.\n",
    )
    _write(
        tmp_path,
        "memo",
        "---\nname: memo\ndescription: Our house memo.\nkind: memo\ntriggers: [memo]\n---\n"
        "- Always three lines.\n",
    )
    skills = Skills.builtin(tmp_path)
    lesson = skills.get("lesson-plan")
    assert lesson is not None and lesson.kind == "report" and lesson.example == ""
    memo = skills.get("memo")
    assert memo is not None and memo.rules == "- Always three lines."
    assert skills.pick("Write a lesson plan on fractions", deck=False) is lesson


@pytest.mark.parametrize(
    ("brief", "deck", "picked"),
    [
        ("Minutes of the board meeting, 10 March. Notes: - the deck of 16 Feb", False, "minutes"),
        ("Draft a one-page memo to Maya. Notes: - as in the March board report", False, "memo"),
        ("Grant proposal to the Fund, 4-5 pages", False, "proposal"),
        ("Write a cover letter for the designer job", False, "cover-letter"),
        ("A quotation for servicing 20 bikes", False, "quotation"),
        ("بدي ورقة معلومات PDF من صفحة وحدة بالعربي", False, "one_pager"),
        ("Board deck, 18 March, ~10 slides", True, "deck"),
        ("Write something nice about our year", False, None),
    ],
)
def test_the_request_names_its_skill(brief: str, deck: bool, picked: str | None) -> None:
    found = Skills.builtin().pick(brief, deck=deck)
    assert (found.name if found else None) == picked


def test_a_skill_chosen_on_the_card_fixes_the_kind_and_its_rules_alone_go_in() -> None:
    model = _Model(json.dumps(QUOTATION_REPLY))
    maker = DocumentMaker(model, polish=False)  # type: ignore[arg-type]
    made = maker.make("Servicing the school's 20 bikes, $25 each", skill="quotation")
    assert made.skill == "quotation" and made.spec.kind == "invoice"
    call = model.calls[0]
    assert 'never "Invoice"' in call["prompt"] and "GBR-Q-112" in call["prompt"]
    assert call["json_schema"]["properties"]["kind"]["enum"] == ["invoice"]


def test_a_request_naming_no_kind_lists_the_kinds_for_the_model() -> None:
    reply = {**QUOTATION_REPLY, "kind": "report"}
    model = _Model(json.dumps(reply))
    made = DocumentMaker(model, polish=False).make("Write something about our year")  # type: ignore[arg-type]
    assert made.skill == "" and made.spec.kind == "report"
    prompt = model.calls[0]["prompt"]
    assert "- minutes (10-20 blocks): The minutes of a meeting" in prompt
    assert len(model.calls[0]["json_schema"]["properties"]["kind"]["enum"]) > 1


def test_a_deck_skill_is_not_used_for_a_word_document() -> None:
    model = _Model(json.dumps({**QUOTATION_REPLY, "kind": "memo"}))
    made = DocumentMaker(model, polish=False).make(  # type: ignore[arg-type]
        "A memo to the team about the move", format="docx", skill="deck"
    )
    assert made.skill == "memo" and made.spec.slides == []


def test_the_table_a_skill_needs_is_asked_for() -> None:
    table = {"table": {"columns": ["Item", "Amount"], "rows": [["Service", "$500"]]}}
    model = _Model(json.dumps(QUOTATION_REPLY), json.dumps(table))
    DocumentMaker(model).make("A quotation: servicing 20 bikes, $500")  # type: ignore[arg-type]
    assert "the items quoted" in model.calls[1]["prompt"]


def test_a_deck_mentioned_in_the_notes_does_not_make_a_document_slides() -> None:
    assert format_of("Minutes of the board meeting.\nNotes:\n- Maya's Three Hubs deck") == "docx"
    assert format_of("A 10-slide deck about Q3.\nNotes:\n- revenue up") == "pptx"
