"""A document translated whole (Ali, 2026-11-06: "... in arabic" left it half English,
left to right, with a card full of raw operations)."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn

from offline_analyzer.builder import render, rules
from offline_analyzer.builder.model import unnumbered
from offline_analyzer.builder.state import DocState, Header, Section
from tests.builder_support import ScriptedModel, builder, built_cv, lina_cv


@pytest.mark.parametrize(
    ("request_text", "target"),
    [
        ("fill it in arabic", "ar"), ("make it arabic", "ar"), ("translate it", "ar"),
        ("translate the cv to arabic", "ar"), ("arabic version please", "ar"),
        ("بالعربي", "ar"),
    ],
)  # fmt: skip
def test_asked_in_any_words_it_is_one_translation(request_text: str, target: str) -> None:
    ops = rules.read(request_text, lina_cv()).ops
    assert [(o.op, o.instruction) for o in ops] == [("translate", target)]


def test_another_language_goes_to_the_model() -> None:
    assert rules.read("translate it to french", lina_cv()).unknown


@pytest.mark.parametrize(
    ("after", "before", "kept"),
    [
        ("5. مقدمة", "Introduction", "مقدمة"),
        ("16. Session 1: History", "Session 1: History", "Session 1: History"),
        ("1. First step", "1. First step", "1. First step"),
        ("2) Two", "Two", "Two"),
    ],
)
def test_the_number_it_was_listed_under_is_taken_off(after: str, before: str, kept: str) -> None:
    assert unnumbered(after, before) == kept


def test_the_whole_document_is_translated_and_drawn_right_to_left(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    pieces = [t for t in made.state(path).texts() if t.strip() and "{{" not in t]
    arabic = [
        f"{n}. نص {n}" if not any(c.isdigit() for c in t) else t for n, t in enumerate(pieces, 1)
    ]
    made._model = type(made)(ScriptedModel([{"texts": arabic}] * 3))._model
    result = made.edit(path, "fill it in arabic")
    state = made.state(path)
    assert state.language == "ar" and state.typography.align == "right"
    assert result.reply.startswith("Done: Translated into Arabic")
    assert not any(t.startswith(("1. ", "2. ")) for t in state.texts())  # numbering taken off
    title = Document(str(path)).paragraphs[0]
    assert title._p.pPr.find(qn("w:bidi")) is not None


def test_the_reply_says_three_changes_and_counts_the_rest(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    result = made.edit(path, "make the font Georgia, font size 11, tighter spacing, margins 1.5 cm")
    assert result.reply.count(";") <= 3 and "more change" in result.reply


def _paragraph_bidi(path: Path) -> list[bool]:
    return [
        p._p.pPr is not None and p._p.pPr.find(qn("w:bidi")) is not None
        for p in Document(str(path)).paragraphs
    ]


def test_each_paragraph_is_drawn_in_its_own_direction(tmp_path: Path) -> None:
    mixed = DocState(
        language="en",
        header=Header(title="Conference"),
        sections=[Section(title="Notes", paragraphs=["An English line.", "سطر عربي."])],
    )
    path = render.write(mixed, tmp_path / "mixed.docx")
    bidi = dict(
        zip([p.text for p in Document(str(path)).paragraphs], _paragraph_bidi(path), strict=True)
    )
    assert bidi["An English line."] is False
    assert bidi["سطر عربي."] is True


def test_translating_needs_the_model(tmp_path: Path) -> None:
    made = builder()
    path = made.create_template("a cv template", tmp_path).path
    result = made.edit(path, "fill it in arabic")
    assert not result.changed and "model" in result.reply


@pytest.mark.parametrize(
    "request_text",
    [
        "make it full arabic", "i want it all in arabic", "arabic please",
        "convert to arabic language", "everything in arabic",
        "اجعله كله بالعربي",
    ],
)  # fmt: skip
def test_arabic_said_any_way_is_a_translation(request_text: str) -> None:
    """Ali (2026-11-06): "make it full arabic" went to the model, which replaced headings."""
    ops = rules.read(request_text, lina_cv()).ops
    assert [(o.op, o.instruction) for o in ops] == [("translate", "ar")]


@pytest.mark.parametrize(
    "request_text",
    ["add Arabic to languages", "I also speak Arabic", "arabic proposal for a conference"],
)
def test_arabic_as_something_in_the_document_is_not(request_text: str) -> None:
    assert all(o.op != "translate" for o in rules.read(request_text, lina_cv()).ops)


def test_the_models_replacements_into_arabic_become_one_translation() -> None:
    from offline_analyzer.builder.ops import Op
    from offline_analyzer.builder.service import _one_translation

    ops = [
        Op(op="replace_text", find="Introduction", replace="مقدمة"),
        Op(op="replace_text", find="Background", replace="الخلفية"),
        Op(op="replace_text", find="Objectives", replace="الأهداف"),
        Op(op="set_font", family="Arial"),
    ]
    assert [(o.op, o.instruction) for o in _one_translation(ops)] == [
        ("set_font", None),
        ("translate", "ar"),
    ]


def test_a_piece_in_a_foreign_script_is_asked_again(tmp_path: Path) -> None:
    """The real run (2026-11-06): qwen3 wrote three Chinese characters in an Arabic line."""
    from offline_analyzer.builder.model import BuilderModel
    from offline_analyzer.builder.state import DocState, Section

    state = DocState(sections=[Section(title="Background", paragraphs=["A long history."])])
    chinese = "تاريخ 经历了 طويل."
    first = {"texts": ["الخلفية", chinese]}
    second = {"texts": ["تاريخ طويل."]}
    model = ScriptedModel([first, second])
    after, count = BuilderModel(model).translate(state, "ar")  # type: ignore[arg-type]
    assert count == 2 and len(model.prompts) == 2
    assert after.sections[0].paragraphs == ["تاريخ طويل."]


def test_a_foreign_script_left_after_the_second_try_is_taken_out() -> None:
    from offline_analyzer.builder.model import BuilderModel
    from offline_analyzer.builder.state import DocState, Section

    state = DocState(sections=[Section(title="", paragraphs=["A long history."])])
    chinese = {"texts": ["تاريخ 经历 طويل."]}
    after, _ = BuilderModel(ScriptedModel([chinese, chinese])).translate(state, "ar")  # type: ignore[arg-type]
    assert "经" not in after.sections[0].paragraphs[0]
