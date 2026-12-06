"""A Word file's look changed as asked -- any Word file, its words and fields untouched
(templates/word_look.py)."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from offline_analyzer.templates.word_look import apply


def _file(folder: Path) -> Path:
    """A template of the kind people have: a Title, a Heading, a heading made bold by
    hand, an Arabic paragraph right to left, a field, a table with a row of headings,
    and a form's "Name: ____" table."""
    path = folder / "template.docx"
    document = Document()
    document.add_paragraph("Project proposal", style="Title")
    document.add_paragraph("Summary", style="Heading 1")
    document.add_paragraph("This proposal asks for {{amount}} to build {{project_name}}.")
    arabic = document.add_paragraph("يقدم هذا المقترح {{summary}} للجهة المانحة.")
    arabic._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    hand = document.add_paragraph()
    run = hand.add_run("Objectives")
    run.bold = True
    run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
    sized = document.add_paragraph()
    sized.add_run("Small print set by hand.").font.size = Pt(9)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Item", "Cost"
    table.cell(1, 0).text, table.cell(1, 1).text = "{{item}}", "{{cost}}"
    form = document.add_table(rows=1, cols=2)
    form.cell(0, 0).text, form.cell(0, 1).text = "Name:", "______"
    document.save(str(path))
    return path


def _paragraph(document: object, starts: str) -> object:
    return next(p for p in document.paragraphs if p.text.startswith(starts))  # type: ignore[attr-defined]


def _jc(paragraph: object) -> str | None:
    properties = paragraph._p.pPr  # type: ignore[attr-defined]
    found = properties.find(qn("w:jc")) if properties is not None else None
    return found.get(qn("w:val")) if found is not None else None


def _run_colour(paragraph: object) -> str | None:
    run = paragraph.runs[0]  # type: ignore[attr-defined]
    return str(run.font.color.rgb) if run.font.color.type is not None else None


@pytest.fixture
def word(tmp_path: Path) -> Path:
    return _file(tmp_path)


def test_headings_colour_reaches_styled_and_hand_made_headings(word: Path) -> None:
    done = apply(word, {"heading_color": "#000000"})
    document = Document(str(word))
    assert str(document.styles["Heading 1"].font.color.rgb) == "000000"
    assert str(document.styles["Title"].font.color.rgb) == "000000"
    assert _run_colour(_paragraph(document, "Objectives")) == "000000"  # bold by hand
    assert any("headings colour" in d for d in done)


def test_the_text_colour_leaves_the_headings(word: Path) -> None:
    apply(word, {"text_color": "#7F7F7F"})
    document = Document(str(word))
    assert str(document.styles["Normal"].font.color.rgb) == "7F7F7F"
    assert _run_colour(_paragraph(document, "Objectives")) == "1F3864"


def test_the_font_names_every_script(word: Path) -> None:
    apply(word, {"font": "Traditional Arabic"})
    document = Document(str(word))
    fonts = document.styles["Normal"].element.rPr.find(qn("w:rFonts"))
    assert fonts.get(qn("w:ascii")) == "Traditional Arabic"
    assert fonts.get(qn("w:cs")) == "Traditional Arabic"  # what Arabic text is drawn in


def test_the_headings_font_only_on_headings(word: Path) -> None:
    apply(word, {"heading_font": "Georgia"})
    document = Document(str(word))
    assert document.styles["Heading 1"].font.name == "Georgia"
    assert document.styles["Normal"].font.name != "Georgia"


def test_a_text_size_sets_the_complex_script_size_too(word: Path) -> None:
    apply(word, {"font_size": 13})
    normal = Document(str(word)).styles["Normal"]
    assert normal.font.size == Pt(13)
    assert normal.element.rPr.find(qn("w:szCs")).get(qn("w:val")) == "26"


def test_a_run_sized_by_hand_takes_a_step(word: Path) -> None:
    apply(word, {"size_delta": 1})
    run = _paragraph(Document(str(word)), "Small print").runs[0]
    assert run.font.size == Pt(10)


def test_a_hand_made_heading_takes_the_headings_size(word: Path) -> None:
    apply(word, {"heading_size": 16})
    document = Document(str(word))
    assert document.styles["Heading 1"].font.size == Pt(16)
    assert _paragraph(document, "Objectives").runs[0].font.size == Pt(16)


@pytest.mark.parametrize(("align", "jc"), [("center", "center"), ("justify", "both")])
def test_the_text_alignment(word: Path, align: str, jc: str) -> None:
    apply(word, {"align": align})
    document = Document(str(word))
    assert _jc(_paragraph(document, "This proposal")) == jc
    assert _jc(_paragraph(document, "Summary")) is None  # headings keep theirs


def test_right_in_a_right_to_left_paragraph_is_written_as_word_reads_it(word: Path) -> None:
    apply(word, {"align": "right"})
    document = Document(str(word))
    assert _jc(_paragraph(document, "يقدم")) == "left"  # its start: the right
    assert _jc(_paragraph(document, "This proposal")) == "right"


def test_the_title_alignment(word: Path) -> None:
    apply(word, {"title_align": "center"})
    document = Document(str(word))
    assert _jc(_paragraph(document, "Project proposal")) == "center"
    assert _jc(_paragraph(document, "This proposal")) is None


def test_line_spacing(word: Path) -> None:
    apply(word, {"line_spacing": 1.5})
    assert Document(str(word)).styles["Normal"].paragraph_format.line_spacing == 1.5


@pytest.mark.parametrize(
    ("look", "left_cm"),
    [({"margins": "narrow"}, 1.27), ({"margins": "wide"}, 5.08), ({"margins_cm": {"all": 2}}, 2.0)],
)
def test_margins(word: Path, look: dict[str, object], left_cm: float) -> None:
    apply(word, look)
    assert round(Document(str(word)).sections[0].left_margin.cm, 2) == left_cm


def test_one_side_margin(word: Path) -> None:
    apply(word, {"margins_cm": {"top": 3}})
    section = Document(str(word)).sections[0]
    assert round(section.top_margin.cm, 2) == 3.0 and round(section.left_margin.cm, 2) != 3.0


def test_page_size_and_orientation(word: Path) -> None:
    apply(word, {"page_size": "Letter", "orientation": "landscape"})
    section = Document(str(word)).sections[0]
    assert round(section.page_width.cm, 2) == 27.94 and round(section.page_height.cm, 2) == 21.59


def test_the_table_header_colour_skips_a_forms_label_row(word: Path) -> None:
    done = apply(word, {"table_header_color": "#D9D9D9"})
    document = Document(str(word))
    header = document.tables[0].rows[0].cells[0]._tc.tcPr.find(qn("w:shd"))
    assert header.get(qn("w:fill")) == "D9D9D9"
    form = document.tables[1].rows[0].cells[0]._tc.tcPr
    assert form is None or form.find(qn("w:shd")) is None  # "Name: | ____" is no header
    assert any("1 table" in d for d in done)


def test_bold_and_not_bold(word: Path) -> None:
    apply(word, {"heading_bold": False, "body_italic": True})
    document = Document(str(word))
    assert document.styles["Heading 1"].font.bold is False
    assert _paragraph(document, "Objectives").runs[0].bold is False
    assert document.styles["Normal"].font.italic is True


def test_the_words_and_fields_are_never_touched(word: Path) -> None:
    before = [p.text for p in Document(str(word)).paragraphs]
    apply(
        word,
        {"font": "Arial", "font_size": 12, "heading_color": "#C00000", "align": "justify",
         "margins": "narrow", "table_header_color": "#D9D9D9", "heading_bold": True},
    )  # fmt: skip
    document = Document(str(word))
    assert [p.text for p in document.paragraphs] == before
    assert document.tables[0].cell(1, 0).text == "{{item}}"


def test_nothing_asked_changes_nothing(word: Path) -> None:
    before = word.read_bytes()
    assert apply(word, {}) == []
    assert word.read_bytes() == before
