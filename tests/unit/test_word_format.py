"""Any Word formatting by asking (Ali, 2026-11-09: "add a page break after ..., add
spacing, restyle header 1, font, colors, aligning, basically every possible edit in
word"): read from the words, kept as rules, put on the Word file."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml.ns import qn

from offline_analyzer.builder import library, store
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.templates import word_format
from offline_analyzer.templates.word_format import apply, from_model, merged, read

OUTLINE = ["Introduction", "Objectives", "Budget", "Timeline", "Team", "Conclusion"]


def _said(request: str, outline: list[str] = OUTLINE) -> list[tuple[str, str, str, object]]:
    return [(r["target"], r["name"], r["prop"], r["value"]) for r in read(request, outline).rules]


@pytest.mark.parametrize(
    ("request_", "expected"),
    [
        ("add a page break after budget", [("section", "Budget", "page_break_after", True)]),
        (
            "insert a page break before the timeline section",
            [("section_heading", "Timeline", "page_break_before", True)],
        ),
        (
            "start the team section on a new page",
            [("section_heading", "Team", "page_break_before", True)],
        ),
        ("remove the page break after budget", [("section", "Budget", "page_break_after", False)]),
        ("each section on a new page", [("headings", "", "page_break_before", True)]),
        ("underline the headings", [("headings", "", "underline", True)]),
        ("highlight the budget section in yellow", [("section", "Budget", "highlight", "yellow")]),
        ("add 18pt space after the budget section", [("section", "Budget", "space_after", 18.0)]),
        ("add spacing before headings 24", [("headings", "", "space_before", 24.0)]),
        ("indent the conclusion by 2 cm", [("section", "Conclusion", "indent_left", 2.0)]),
        ("first line indent 1 cm for the body", [("body", "", "first_line", 1.0)]),
        (
            "add page numbers at the bottom right",
            [("document", "", "page_numbers", "bottom right")],
        ),
        (
            "add a footer saying Confidential draft",
            [("document", "", "footer_text", "Confidential draft")],
        ),
        ("keep the budget section together", [("section", "Budget", "keep_together", True)]),
        ("add a line under the headings in navy", [("headings", "", "border_bottom", "#1F3864")]),
        ("أضف أرقام الصفحات", [("document", "", "page_numbers", "bottom center")]),
        ("اجعل العنوان الأول تحته خط", [("heading1", "", "underline", True)]),
    ],
)
def test_requests_are_read_into_rules(
    request_: str, expected: list[tuple[str, str, str, object]]
) -> None:
    assert _said(request_) == expected


def test_a_heading_level_is_restyled_with_its_size_font_and_colour() -> None:
    said = set(_said("restyle header 1 to Arial 16 blue"))
    assert said == {
        ("heading1", "", "font", "Arial"),
        ("heading1", "", "size", 16.0),
        ("heading1", "", "color", "#2F5597"),
    }


def test_what_the_older_look_grammar_does_is_left_to_it() -> None:
    assert _said("make the headings blue") == []
    assert _said("line spacing 1.5") == []
    assert _said("make the font Arial") == []


def test_a_section_the_document_does_not_have_is_said_missing() -> None:
    found = read("add a page break after the appendix", OUTLINE)
    assert not found.rules and found.missing == ["appendix"]


def test_the_models_rules_are_checked() -> None:
    raw = {
        "rules": [
            {"target": "heading2", "name": "", "prop": "italic", "value": "true"},
            {"target": "section", "name": "budget", "prop": "page_break_after", "value": "true"},
            {"target": "section", "name": "Appendix", "prop": "bold", "value": "true"},  # none
            {"target": "nowhere", "name": "", "prop": "bold", "value": "true"},
            {"target": "body", "name": "", "prop": "wings", "value": "true"},
            {"target": "body", "name": "", "prop": "size", "value": "eleven"},
            {"target": "title", "name": "", "prop": "color", "value": "navy"},
        ]
    }
    assert [(r["target"], r["name"], r["prop"], r["value"]) for r in from_model(raw, OUTLINE)] == [
        ("heading2", "", "italic", True),
        ("section", "Budget", "page_break_after", True),
        ("title", "", "color", "#1F3864"),
    ]


def test_a_later_rule_replaces_the_same_one() -> None:
    old = [{"target": "heading1", "name": "", "prop": "font", "value": "Arial"}]
    new = [{"target": "heading1", "name": "", "prop": "font", "value": "Georgia"}]
    assert merged(old, new) == new


# --- on a Word file ----------------------------------------------------------------------


def _document(path: Path) -> Path:
    document = Document()
    document.add_paragraph("Proposal", style="Title")
    for title in ("Introduction", "Budget", "Timeline"):
        document.add_paragraph(title, style="Heading 1")
        document.add_paragraph(f"Text of {title.lower()}.")
        document.add_paragraph(f"Detail of {title.lower()}", style="Heading 2")
        document.add_paragraph("More text.")
    document.save(str(path))
    return path


def _paragraph(path: Path, text: str):  # type: ignore[no-untyped-def]
    return next(p for p in Document(str(path)).paragraphs if p.text == text)


def test_a_page_break_after_a_section_starts_the_next_one_on_a_new_page(tmp_path: Path) -> None:
    path = _document(tmp_path / "d.docx")
    done = apply(
        path, read("add a page break after budget", ["Introduction", "Budget", "Timeline"]).rules
    )
    assert done == ["page break after “Budget”"]
    assert _paragraph(path, "Timeline").paragraph_format.page_break_before is True
    assert not _paragraph(path, "Detail of budget").paragraph_format.page_break_before


def test_a_page_break_after_the_last_section_is_a_break_at_the_end(tmp_path: Path) -> None:
    path = _document(tmp_path / "d.docx")
    apply(
        path, [{"target": "section", "name": "Timeline", "prop": "page_break_after", "value": True}]
    )
    body = Document(str(path)).element.body
    last = [p for p in body.iter(qn("w:p"))][-1]
    assert any(b.get(qn("w:type")) == "page" for b in last.iter(qn("w:br")))


def test_heading_one_is_restyled_and_heading_two_is_not(tmp_path: Path) -> None:
    path = _document(tmp_path / "d.docx")
    apply(path, read("make heading 1 Georgia 16, underlined, dark green", []).rules)
    document = Document(str(path))
    one = _paragraph(path, "Budget")
    assert all(r.font.underline for r in one.runs)
    assert all(r.font.size is not None and r.font.size.pt == 16 for r in one.runs)
    assert not any(r.font.underline for r in _paragraph(path, "Detail of budget").runs)
    style = document.styles["Heading 1"]
    assert style.font.name == "Georgia" and style.font.underline


def test_a_section_is_highlighted_and_indented(tmp_path: Path) -> None:
    path = _document(tmp_path / "d.docx")
    outline = ["Introduction", "Budget", "Timeline"]
    apply(path, read("highlight the budget section in yellow", outline).rules)
    apply(path, read("indent the budget section by 2 cm", outline).rules)
    text = _paragraph(path, "Text of budget.")
    assert text.runs[0].font.highlight_color == WD_COLOR_INDEX.YELLOW
    assert round(text.paragraph_format.left_indent.cm, 1) == 2.0
    assert _paragraph(path, "Text of timeline.").runs[0].font.highlight_color is None


def test_page_numbers_and_a_footer(tmp_path: Path) -> None:
    path = _document(tmp_path / "d.docx")
    apply(path, read("add page numbers at the bottom right", []).rules)
    apply(path, read("add a footer saying Draft", []).rules)
    footer = Document(str(path)).sections[0].footer
    assert any(f.get(qn("w:instr")) == "PAGE" for f in footer._element.iter(qn("w:fldSimple")))
    assert any(p.text == "Draft" for p in footer.paragraphs)


def test_space_after_and_keep_together(tmp_path: Path) -> None:
    path = _document(tmp_path / "d.docx")
    outline = ["Introduction", "Budget", "Timeline"]
    apply(path, read("add 18pt space after the budget section", outline).rules)
    apply(path, read("keep the budget section together", outline).rules)
    heading = _paragraph(path, "Budget")
    assert heading.paragraph_format.space_after.pt == 18
    assert heading.paragraph_format.keep_with_next and heading.paragraph_format.keep_together


# --- in the builder --------------------------------------------------------------------------

#: The heading after "Budget" in the library's project proposal.
AFTER_BUDGET = "Monitoring and evaluation"


def _built(tmp_path: Path) -> tuple[DocumentBuilder, Path]:
    builder = DocumentBuilder(None)
    path = tmp_path / "Proposal.docx"
    builder._saved(path, store.Record(library.load("project_proposal")), "")
    return builder, path


def test_the_builder_puts_a_page_break_after_budget(tmp_path: Path) -> None:
    builder, path = _built(tmp_path)
    result = builder.edit(path, "add a page break after budget")
    assert result.reply == "Done: page break after “Budget”."
    # In the proposal of 2026-11-10 the budget is followed by monitoring and evaluation.
    assert _paragraph(path, AFTER_BUDGET).paragraph_format.page_break_before is True
    # Added to the formats the proposal comes with (its cover page and page numbers).
    assert builder.state(path).formats == [
        *library.load("project_proposal").formats,
        {"target": "section", "name": "Budget", "prop": "page_break_after", "value": True},
    ]


def test_the_builder_keeps_the_formatting_through_other_changes_and_undoes_it(
    tmp_path: Path,
) -> None:
    builder, path = _built(tmp_path)
    builder.edit(path, "add a page break after budget")
    builder.edit(path, "make the font Georgia")
    assert _paragraph(path, AFTER_BUDGET).paragraph_format.page_break_before is True
    builder.edit(path, "undo")
    builder.edit(path, "undo")
    assert not _paragraph(path, AFTER_BUDGET).paragraph_format.page_break_before


def test_the_builder_says_which_sections_there_are(tmp_path: Path) -> None:
    builder, path = _built(tmp_path)
    result = builder.edit(path, "add a page break after the appendix")
    assert not result.changed
    assert "no “appendix” section" in result.reply and "Budget" in result.reply


def test_a_page_break_is_not_read_as_the_page_size(tmp_path: Path) -> None:
    builder, path = _built(tmp_path)
    result = builder.edit(path, "add a page break after budget")
    assert "A4" not in result.reply and result.changed


def test_every_property_has_words() -> None:
    for prop in word_format.PROPS:
        value: object = True if prop not in ("page_numbers",) else "bottom center"
        assert word_format.describe({"target": "body", "name": "", "prop": prop, "value": value})
