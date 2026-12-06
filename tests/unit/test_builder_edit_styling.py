"""Suite: EDIT-STYLING -- fonts, sizes, spacing, margins, page, columns, alignment,
bullets, lines and colour changed by asking, in plain words (Task 28).

Each request is read by the same rules the chat uses, applied to Lina's CV, and the
setting is checked; a sample goes all the way to the Word file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from docx import Document

from offline_analyzer.builder import library, rules
from offline_analyzer.builder.ops import apply_ops
from offline_analyzer.builder.state import DocState
from tests.builder_support import built_cv, lina_cv


def _get(state: DocState, path: str) -> Any:
    if path.startswith("section:"):
        name, _, rest = path[len("section:") :].partition(".")
        target: Any = state.section(name)
    else:
        target, _, rest = state, "", path
    for part in rest.split("."):
        target = getattr(target, part)
    return target


def _edited(request: str, state: DocState | None = None) -> DocState:
    state = state or lina_cv()
    reading = rules.read(request, state)
    assert not reading.unknown, f"no rule read {reading.unknown!r}"
    return apply_ops(state, reading.ops).state


# The CV's defaults (its design of 2026-11-10): Georgia 11.5 pt, Cambria headings 15, title
# 24 centred, line height 1.35, 4 pt after paragraphs, 12 pt before sections, margins
# 2.2 / 2.5 cm, A4 portrait, one column, dividers on, headings in capitals, disc bullets,
# accent #2B3A4A. A relative change is written as a step from them.
_CV = library.load("cv")
BODY, HEADINGS, TITLE = (
    _CV.typography.body_size,
    _CV.typography.heading_size,
    _CV.typography.title_size,
)
LINE, MARGIN = _CV.typography.line_height, _CV.layout.margin_left
CASES: list[tuple[str, str, Any]] = [
    # font family
    ("make the font Times New Roman", "typography.body_font", "Times New Roman"),
    ("use Arial", "typography.body_font", "Arial"),
    ("change the font to Georgia", "typography.body_font", "Georgia"),
    ("font: Garamond", "typography.body_font", "Garamond"),
    ("headings in Cambria", "typography.heading_font", "Cambria"),
    ("make the body text Verdana", "typography.body_font", "Verdana"),
    ("I want a serif font", "typography.body_font", "Georgia"),
    ("sans serif font please", "typography.body_font", "Arial"),
    ("switch the font to tnr", "typography.body_font", "Times New Roman"),
    ("اجعل الخط Arial", "typography.body_font", "Arial"),
    ("make the headings Arial Narrow", "typography.heading_font", "Arial Narrow"),
    ("font segoe ui", "typography.body_font", "Segoe UI"),
    ("fnt calibri", "typography.body_font", "Calibri"),
    ("make the skills section Courier New", "section:skills.style.font", "Courier New"),
    # sizes, absolute
    ("font size 11", "typography.body_size", 11.0),
    ("make the text 12pt", "typography.body_size", 12.0),
    ("body text size 10", "typography.body_size", 10.0),
    ("headings 14 pt", "typography.heading_size", 14.0),
    ("make the name 28pt", "typography.title_size", 28.0),
    ("font 9", "typography.body_size", 9.0),
    ("set the font size to 11.5", "typography.body_size", 11.5),
    ("fnt size 12", "typography.body_size", 12.0),
    # sizes, relative
    ("make the font bigger", "typography.body_size", BODY + 1),
    ("make the font a bit bigger", "typography.body_size", BODY + 0.5),
    ("make the font much bigger", "typography.body_size", BODY + 2),
    ("make the font smaller", "typography.body_size", BODY - 1),
    ("slightly smaller text", "typography.body_size", BODY - 0.5),
    ("increase the font size", "typography.body_size", BODY + 1),
    ("decrease font size", "typography.body_size", BODY - 1),
    ("make the headings bigger", "typography.heading_size", HEADINGS + 1),
    ("make the headings smaller", "typography.heading_size", HEADINGS - 1),
    ("make the headings biger", "typography.heading_size", HEADINGS + 1),
    ("make my name bigger", "typography.title_size", TITLE + 2),
    ("bigger font for the skills section", "section:skills.style.size", BODY + 1),
    ("make the text easier to read", "typography.body_size", BODY + 1),
    ("اجعل الخط أكبر", "typography.body_size", BODY + 1),
    ("make the font a little smaller", "typography.body_size", BODY - 0.5),
    ("make the name stand out", "typography.title_size", TITLE + 4),
    # emphasis
    ("make the headings not bold", "typography.heading_bold", False),
    ("make the headings italic", "typography.heading_italic", True),
    ("headings in normal case", "typography.heading_upper", False),
    ("make the body text italic", "typography.body_italic", True),
    ("unbold the name", "typography.title_bold", False),
    ("make the summary bold", "section:summary.style.bold", True),
    ("make the skills italic", "section:skills.style.italic", True),
    # spacing
    ("line spacing 1.5", "typography.line_height", 1.5),
    ("double spaced", "typography.line_height", 2.0),
    ("single spacing", "typography.line_height", 1.0),
    ("tighter spacing", "typography.paragraph_spacing", 2.0),
    ("tighter spacing", "typography.section_spacing", 8.0),
    ("more space between sections", "typography.section_spacing", 16.0),
    ("less space between paragraphs", "typography.paragraph_spacing", 2.0),
    ("more breathing room", "typography.paragraph_spacing", 6.0),
    ("more compact", "typography.paragraph_spacing", 2.0),
    ("more compact", "layout.margin_left", MARGIN - 0.3),
    ("reduce the spacing a bit", "typography.paragraph_spacing", 3.0),
    ("increase line spacing", "typography.line_height", LINE + 0.1),
    ("tighther spacing pls", "typography.paragraph_spacing", 2.0),
    ("spread it out", "typography.section_spacing", 16.0),
    # margins
    ("margins 2.5 cm", "layout.margin_top", 2.5),
    ("margins 1 inch", "layout.margin_left", 2.54),
    ("narrow margins", "layout.margin_right", 1.27),
    ("wide margins", "layout.margin_bottom", 3.0),
    ("smaller margins", "layout.margin_left", MARGIN - 0.5),
    ("bigger margins", "layout.margin_left", MARGIN + 0.5),
    ("left margin 3 cm", "layout.margin_left", 3.0),
    ("top margin 15 mm", "layout.margin_top", 1.5),
    ("normal margins", "layout.margin_left", 2.54),
    ("make the margins a bit smaller", "layout.margin_left", MARGIN - 0.25),
    ("margins of 2 centimetres", "layout.margin_left", 2.0),
    # page
    ("letter size", "layout.page_size", "Letter"),
    ("use US letter paper", "layout.page_size", "Letter"),
    ("make it landscape", "layout.orientation", "landscape"),
    ("A4 landscape", "layout.orientation", "landscape"),
    # columns
    ("two columns", "layout.columns", 2),
    ("2 column layout", "layout.columns", 2),
    ("put skills in the sidebar", "section:skills.column", "side"),
    ("put skills in the sidebar", "layout.columns", 2),
    # alignment
    ("center the name", "typography.title_align", "center"),
    ("justify the text", "typography.align", "justify"),
    ("center everything", "typography.align", "center"),
    ("right align the name", "typography.title_align", "right"),
    ("align the summary to the right", "section:summary.style.align", "right"),
    ("center the header", "typography.title_align", "center"),
    # bullets
    ("use dashes for bullets", "typography.bullet", "dash"),
    ("numbered list", "typography.bullet", "number"),
    ("square bullets", "typography.bullet", "square"),
    ("no bullets", "typography.bullet", "none"),
    ("check marks for bullet points", "typography.bullet", "check"),
    ("arrow bullets", "typography.bullet", "arrow"),
    ("round bullets", "typography.bullet", "disc"),
    # lines under headings
    ("remove the lines under headings", "typography.dividers", False),
    ("no dividers", "typography.dividers", False),
    # colour
    ("make the headings navy", "typography.accent", "#1F3864"),
    ("add some color", "typography.accent", "#1F3864"),
    ("accent colour teal", "typography.accent", "#0E7C7B"),
    ("use #8B0000 as accent", "typography.accent", "#8B0000"),
    ("make it blue", "typography.accent", "#2F5597"),
    ("red headings", "typography.accent", "#C00000"),
    # lists on one line
    ("put the certifications on one line", "section:certifications.inline", True),
    ("show skills as a bullet list", "section:skills.inline", False),
]


@pytest.mark.parametrize(("request_text", "path", "expected"), CASES)
def test_a_styling_request_changes_its_setting(request_text: str, path: str, expected: Any) -> None:
    after = _edited(request_text)
    value = _get(after, path)
    if isinstance(expected, float):
        assert value == pytest.approx(expected)
    else:
        assert value == expected


@pytest.mark.parametrize(("request_text", "path", "expected"), CASES[::4])
def test_a_styling_request_changes_nothing_else(
    request_text: str, path: str, expected: Any
) -> None:
    before = lina_cv()
    after = _edited(request_text, before)
    assert after.texts() == before.texts()
    assert [s.id for s in after.sections if s.id] == [s.id for s in before.sections]


def test_back_to_black() -> None:
    blue = _edited("make it blue")
    assert _edited("black and white please", blue).typography.accent is None


def test_back_to_one_column() -> None:
    two = _edited("two columns")
    assert _edited("single column", two).layout.columns == 1


def test_lines_back_on() -> None:
    off = _edited("remove the dividers")
    assert _edited("add lines between sections", off).typography.dividers is True


def test_relative_changes_add_up() -> None:
    state = lina_cv()
    for _ in range(3):
        state = _edited("make the font a bit bigger", state)
    assert state.typography.body_size == pytest.approx(BODY + 1.5)


def test_sizes_stay_in_range() -> None:
    state = lina_cv()
    for _ in range(30):
        state = _edited("make the font much smaller", state)
    assert state.typography.body_size >= 6


def test_margins_stay_in_range() -> None:
    assert _edited("margins 0 cm").layout.margin_left >= 0.5


def test_two_changes_in_one_request() -> None:
    after = _edited("make the font Arial and the margins 1.5 cm, then use dashes for bullets")
    assert after.typography.body_font == "Arial"
    assert after.layout.margin_left == 1.5
    assert after.typography.bullet == "dash"


# --- all the way to the Word file -----------------------------------------------------------------

DOCX_CASES = [
    ("make the font Times New Roman", lambda d: d.styles["Normal"].font.name == "Times New Roman"),
    ("font size 12", lambda d: d.styles["Normal"].font.size.pt == 12),
    ("make the font a bit bigger", lambda d: d.styles["Normal"].font.size.pt == BODY + 0.5),
    ("margins 1.5 cm", lambda d: round(d.sections[0].left_margin.cm, 2) == 1.5),
    ("make it landscape", lambda d: d.sections[0].page_width > d.sections[0].page_height),
    ("letter size", lambda d: round(d.sections[0].page_width.inches, 1) == 8.5),
    ("line spacing 1.5", lambda d: d.styles["Normal"].paragraph_format.line_spacing == 1.5),
    ("make the headings navy", lambda d: str(d.styles["Heading 1"].font.color.rgb) == "1F3864"),
    ("headings in Georgia", lambda d: d.styles["Heading 1"].font.name == "Georgia"),
    ("make the headings italic", lambda d: d.styles["Heading 1"].font.italic is True),
    # The CV's name is centred already (2026-11-10): moved to the right instead.
    ("right align the name", lambda d: d.styles["Title"].paragraph_format.alignment == 2),
    ("make the name 30pt", lambda d: d.styles["Title"].font.size.pt == 30),
    (
        "use dashes for bullets",
        lambda d: any(p.text.startswith("\N{EN DASH}") for p in d.paragraphs),
    ),
    ("numbered list", lambda d: any(p.text.startswith("1.") for p in d.paragraphs)),
    ("two columns", lambda d: len(d.tables) == 1 and len(d.tables[0].columns) == 3),
    ("tighter spacing", lambda d: d.styles["Normal"].paragraph_format.space_after.pt == 2),
    ("justify the text", lambda d: d.styles["Normal"].paragraph_format.alignment == 3),
    # The CV's lists are one item a line already (2026-11-10): one put on one line instead.
    (
        "put the languages on one line",
        lambda d: any(
            all(w in p.text for w in ("Arabic", "English", "French")) for p in d.paragraphs
        ),
    ),
]


@pytest.mark.parametrize(("request_text", "check"), DOCX_CASES)
def test_the_change_reaches_the_word_file(request_text: str, check: Any, tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    result = made.edit(path, request_text)
    assert result.changed, result.reply
    assert not result.failed, result.failed
    assert check(Document(str(path)))


@pytest.mark.parametrize(
    "request_text", ["no colours, keep it black", "keep it black", "make the headings black"]
)
def test_black_is_the_plain_look(request_text: str) -> None:
    """Eval run 2: "keep it black" went to the model, which set a black accent."""
    blue = _edited("make it blue")
    assert _edited(request_text, blue).typography.accent is None
