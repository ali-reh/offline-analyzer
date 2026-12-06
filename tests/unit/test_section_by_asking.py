"""A section added by asking to a document the model wrote (Ali, 2026-11-09: "add
religions" got "What information about religions should be added?"; "add it to the doc"
tried three charts; the answer pasted in by hand came with Chinese in it and Markdown in
one paragraph; "add a new section" made a section called "It to the doc -- add a new")."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.builder import store
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.ops import Op
from offline_analyzer.builder.service import DocumentBuilder, _asked_only
from offline_analyzer.builder.state import DocState
from offline_analyzer.services.assistant import Assistant, Intent
from tests.builder_support import ScriptedModel

DOC = "التوزيع السكاني في لبنان.docx"
ANSWER = (
    "I couldn't find the answer to that in your documents.\n\nFrom general knowledge: The "
    "population of Lebanon is religiously diverse:\n1. **Muslims** -- about 60-65%\n"
    "2. **Christians** -- about 30-35%\n" + "More detail. " * 20
)


def _report(tmp_path: Path, model: ScriptedModel | None) -> tuple[DocumentBuilder, Path]:
    state = DocState.model_validate(
        {
            "doc_type": "report",
            "name": "Population",
            "role": "document",
            "language": "ar",
            "header": {"title": "التوزيع السكاني في لبنان"},
            "sections": [
                {"id": "intro", "title": "مقدمة", "kind": "text", "paragraphs": ["نص المقدمة."]},
                {"id": "end", "title": "خاتمة", "kind": "text", "paragraphs": ["نص الخاتمة."]},
            ],
        }
    )
    builder = DocumentBuilder(model, counter=EstimatedPages())  # type: ignore[arg-type]
    path = tmp_path / "report.docx"
    builder._saved(path, store.Record(state), "")
    return builder, path


def _drafting(section: dict[str, object]) -> ScriptedModel:
    return ScriptedModel(lambda prompt: {"section": section} if "ONE new section" in prompt else {})


def test_add_religions_drafts_the_section_before_the_conclusion(tmp_path: Path) -> None:
    model = _drafting(
        {
            "title": "**التركيب الديني**",
            "kind": "text",
            "paragraphs": ["لبنان بلد متنوع.\n\n- **المسلمون**: 60%\n- أما基督徒: 30%"],
        }
    )
    builder, path = _report(tmp_path, model)
    result = builder.edit(path, "add religions")
    assert result.changed and "التركيب الديني" in result.reply
    sections = builder.state(path).sections
    assert [s.title for s in sections] == ["مقدمة", "التركيب الديني", "خاتمة"]
    text = " ".join(sections[1].paragraphs)
    assert "**" not in text and "基督徒" not in text
    assert sections[1].paragraphs[1].startswith("• ")  # "- item" drawn as a bullet
    assert any("Arabic" in p or "ARABIC" in p for p in model.prompts)  # asked in Arabic


def test_text_with_a_table_becomes_the_text_then_the_table(tmp_path: Path) -> None:
    model = _drafting(
        {
            "title": "التوزيع الديني",
            "kind": "list",
            "items": ["تقديرات تقريبية."],
            "table": {
                "columns": ["الطائفة", "النسبة"],
                "rows": [["السنة", "30%"], ["الشيعة", "30%"]],
            },
        }
    )
    builder, path = _report(tmp_path, model)
    builder.edit(path, "add religions")
    kinds = [(s.title, s.kind) for s in builder.state(path).sections]
    assert kinds[1:3] == [("التوزيع الديني", "list"), ("التوزيع الديني", "table")]


def test_the_same_section_asked_twice_is_one_section(tmp_path: Path) -> None:
    model = _drafting({"title": "التركيب الديني", "kind": "text", "paragraphs": ["فقرة."]})
    builder, path = _report(tmp_path, model)
    builder.edit(path, "add religions")
    builder.edit(path, "Add this as a new section (about: religion)\nMuslims 60%, Christians 35%.")
    sections = builder.state(path).sections
    assert [s.title for s in sections].count("التركيب الديني") == 1
    assert len(sections[1].paragraphs) == 2


def test_the_answer_to_add_is_given_to_the_model(tmp_path: Path) -> None:
    model = _drafting({"title": "الأديان", "kind": "text", "paragraphs": ["فقرة."]})
    builder, path = _report(tmp_path, model)
    builder.edit(path, "Add this as a new section (about: religion)\nMuslims about 60-65%.")
    assert any("Muslims about 60-65%" in p for p in model.prompts)


def test_charts_are_never_added_unasked() -> None:
    ops = [Op(op="add_chart", kind="bar"), Op(op="add_section", title="x", text="y")]
    kept, dropped = _asked_only(ops, "add it to the doc")
    assert [o.op for o in kept] == ["add_section"] and len(dropped) == 1


def test_no_empty_section_and_no_title_made_of_the_request(tmp_path: Path) -> None:
    builder, path = _report(tmp_path, None)
    result = builder.edit(path, "add a new section called It to the doc -- add a new")
    assert not result.changed
    assert [s.title for s in builder.state(path).sections] == ["مقدمة", "خاتمة"]


# --- the chat's reading ----------------------------------------------------------------------


def _assistant() -> Assistant:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assistant.set_editor(lambda name, message: True)
    return assistant


def test_the_answer_to_the_documents_question_goes_to_it() -> None:
    history = [
        {"role": "user", "content": "add religions"},
        {"role": "assistant", "content": "Changing التوزيع السكاني في لبنان: add religions"},
        {
            "role": "assistant",
            "content": "What information about religions should be added? Please specify.",
        },
    ]
    plan = _assistant().plan("lebanese's population distribution in relgion", history, current=DOC)  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT
    assert plan.brief == "add religions: lebanese's population distribution in relgion"


def test_add_it_to_the_doc_puts_the_last_answer_in() -> None:
    history = [
        {"role": "user", "content": "lebanese's population distribution in religion"},
        {"role": "assistant", "content": ANSWER},
    ]
    plan = _assistant().plan("add it to the doc", history, current=DOC)  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT
    assert plan.brief.startswith("Add this as a new section (about: lebanese's population")
    assert "The population of Lebanon is religiously diverse" in plan.brief
    assert "couldn't find" not in plan.brief and "From general knowledge" not in plan.brief


# --- "make graphs and table for it" (2026-11-09, 12:11) --------------------------------------


def test_a_table_and_graphs_for_the_section_just_added(tmp_path: Path) -> None:
    def reply(prompt: str) -> object:
        if "ONE new section" in prompt:
            return {
                "section": {
                    "title": "الأديان",
                    "kind": "text",
                    "paragraphs": ["المسلمون نحو 60% والمسيحيون نحو 35% وغيرهم 5%."],
                }
            }
        if "ONE table" in prompt:
            return {
                "columns": ["الجماعة", "النسبة"],
                "rows": [
                    ["المسلمون", "60%"],
                    ["المسيحيون", "35%"],
                    ["غيرهم", "5%"],
                    ["مخترع", "99%"],
                ],
            }
        return {}

    builder, path = _report(tmp_path, ScriptedModel(reply))
    builder.edit(path, "add religions")
    result = builder.edit(path, "make graphs and table for it")
    assert result.changed, result.reply
    sections = builder.state(path).sections
    table = next(s for s in sections if s.kind == "table")
    assert table.title == "الأديان" and table.table is not None
    assert [row[0] for row in table.table.rows] == [
        "المسلمون",
        "المسيحيون",
        "غيرهم",
    ]  # 99%: made up
    assert sorted(c.type for c in table.charts) == ["bar", "pie"]
    again = builder.edit(path, "make graphs and table for it")
    assert not again.changed


def test_a_pie_of_shares_that_are_no_whole_is_not_drawn(tmp_path: Path) -> None:
    from offline_analyzer.builder.ops import shares_overflow

    state = DocState.model_validate(
        {"doc_type": "report", "name": "R", "role": "document", "sections": [
            {"id": "t", "title": "T", "kind": "table", "table": {"columns": ["g", "%"], "rows": [
                ["Muslims", "60%"], ["Christians", "40%"], ["Sunni", "50%"], ["Shia", "25%"]]}}]}
    )  # fmt: skip
    assert shares_overflow(state.sections[0], 1) == 175
    builder = DocumentBuilder(None, counter=EstimatedPages())
    path = tmp_path / "t.docx"
    builder._saved(path, store.Record(state), "")
    result = builder.edit(path, "add a pie chart")
    assert not result.changed and "175%" in result.reply


def test_charts_already_there_are_said_so(tmp_path: Path) -> None:
    state = DocState.model_validate(
        {"doc_type": "report", "name": "R", "role": "document", "sections": [
            {"id": "t", "title": "T", "kind": "table", "table": {"columns": ["g", "n"], "rows": [
                ["a", "10"], ["b", "20"]]}}]}
    )  # fmt: skip
    builder = DocumentBuilder(None, counter=EstimatedPages())
    path = tmp_path / "t.docx"
    builder._saved(path, store.Record(state), "")
    builder.edit(path, "add a bar chart")
    result = builder.edit(path, "add bar charts")
    assert not result.changed and "already has a bar chart" in result.reply


# --- after a refusal (2026-11-09, 12:20): "undo", "okay no need then" ------------------------

REFUSED = [
    {"role": "assistant", "content": "Changing التوزيع السكاني في لبنان: add pi chart"},
    {
        "role": "assistant",
        "content": "I could not make that change: add_chart: no table. Can you say it another way?",
    },
]


def test_undo_after_a_failure_is_undo() -> None:
    plan = _assistant().plan("undo", REFUSED, current=DOC)  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.brief == "undo"


def test_a_failure_is_no_question_to_answer() -> None:
    plan = _assistant().plan("make the title blue", REFUSED, current=DOC)  # type: ignore[arg-type]
    assert plan.brief == "make the title blue"


@pytest.mark.parametrize(
    "message", ["okay no need tyhen", "okay no need", "never mind", "okay", "no thanks"]
)
def test_no_need_then_is_nothing_to_do(message: str) -> None:
    plan = _assistant().plan(message, REFUSED, current=DOC)  # type: ignore[arg-type]
    assert plan.intent is Intent.ASK


def test_a_refusal_with_its_reason_is_said_as_a_choice(tmp_path: Path) -> None:
    from offline_analyzer.builder.service import _nothing_reply

    said = _nothing_reply(
        ["add_chart: the shares add up to 175% -- a pie would show them wrong"], True
    )
    assert said == "I did not do that: the shares add up to 175% -- a pie would show them wrong."
    assert "add_chart" not in _nothing_reply(["add_chart: no table"], True)
