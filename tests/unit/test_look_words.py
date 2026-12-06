"""Arabic requests about the look, read by the builder's rules (Ali, 2026-11-06: "i want
to be able to edit template and document styling by prompts"): «اجعل العناوين سوداء»
was the model's to guess; now it is an operation, as "make the headers black" is."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.builder import library, rules
from offline_analyzer.builder.arabic import in_arabic
from offline_analyzer.builder.look_words import asks_content, in_english


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        ("اجعل العناوين سوداء", "headings black"),
        ("غير لون العناوين إلى الأزرق", "headings blue"),
        ("اجعل العناوين بالأزرق الغامق", "headings dark blue"),
        ("العناوين حمراء", "headings red"),
        ("العنوان أحمر", "title red"),
        ("لون العناوين كحلي", "headings navy"),
        ("النص باللون الأسود", "text color black"),
        ("اجعل النص رماديا", "text color grey"),
        ("لون رأس الجدول رمادي", "table header grey"),
        ("رأس الجدول رمادي فاتح", "table header light grey"),
        ("العناوين سوداء والنص رمادي", "headings black, text color grey"),
        ("الخط Arial حجم 12", "font Arial, font size 12"),
        ("استخدم خط Times New Roman", "font Times New Roman"),
        ("بخط تايمز نيو رومان", "font Times New Roman"),
        ("استخدم خط Traditional Arabic", "font Traditional Arabic"),
        ("الخط العربي التقليدي حجم 14", "font Traditional Arabic, font size 14"),
        ("خط العناوين Georgia", "headings font Georgia"),
        ("العناوين بحجم 16", "headings size 16"),
        ("حجم الخط 11", "font size 11"),
        ("كبر الخط", "bigger text"),
        ("صغر الخط", "smaller text"),
        ("كبّر العناوين", "bigger headings"),
        ("صغّر العنوان", "smaller title"),
        ("وسط العنوان", "center the title"),
        ("وسّط العناوين", "center the headings"),
        ("خلي العنوان بالنص", "center the title"),
        ("اجعل النص مضبوطا", "justify the text"),
        ("النص على اليمين", "align the text right"),
        ("العنوان على اليسار", "align the title left"),
        ("تباعد الأسطر 1.5", "line spacing 1.5"),
        ("تباعد الاسطر 2", "line spacing 2"),
        ("مسافات أكبر بين السطور", "more spacing"),
        ("قلل المسافات", "tighter spacing"),
        ("هوامش ضيقة", "narrow margins"),
        ("هوامش عريضة", "wide margins"),
        ("هوامش عادية", "normal margins"),
        ("الهوامش 2 سم", "margins 2 cm"),
        ("الهوامش 2.5 سم", "margins 2.5 cm"),
        ("العناوين بخط عريض", "bold headings"),
        ("العناوين بخط غامق", "bold headings"),
        ("النص بدون خط عريض", "text not bold"),
        ("العنوان مائل", "italic title"),
        ("ورق A4", "A4 page"),
    ],
)
def test_an_arabic_look_is_said_in_the_rules_english(arabic: str, english: str) -> None:
    assert in_english(arabic) == english


@pytest.mark.parametrize(
    "request_text",
    [
        "أضف قسم الخبرات",
        "ترجم المستند",
        "اجعلها صفحة واحدة",
        "خلّي الشاشة غامقة",
        "غير الوضع إلى داكن",
        "اجعل العناوين غامقة",  # dark, not said of the font: not bold
        "make the headers black",  # not Arabic: the rules read it as it is
        "مرحبا",
    ],
)
def test_what_is_not_an_arabic_look_is_left_as_it_is(request_text: str) -> None:
    assert in_english(request_text) == ""


def test_words_asked_besides_the_look_are_seen() -> None:
    assert asks_content("اجعل العناوين سوداء وأضف قسم المهارات")
    assert not asks_content("اجعل العناوين سوداء")


@pytest.mark.parametrize(
    ("request_text", "op", "fields"),
    [
        ("اجعل العناوين سوداء", "set_accent", {"color": "black"}),
        ("غير لون العناوين إلى الأزرق", "set_accent", {"color": "blue"}),
        ("النص باللون الرمادي", "set_accent", {"scope": "body", "color": "grey"}),
        ("الخط Arial حجم 12", "set_size", {"scope": "all", "size": 12.0}),
        ("استخدم خط Traditional Arabic", "set_font", {"family": "Traditional Arabic"}),
        ("كبر الخط", "set_size", {"delta": 1.0}),
        ("صغر العناوين", "set_size", {"scope": "headings", "delta": -1.0}),
        ("وسط العنوان", "set_align", {"scope": "title", "align": "center"}),
        ("اجعل النص مضبوطا", "set_align", {"align": "justify"}),
        ("تباعد الأسطر 1.5", "set_spacing", {"what": "line", "value": 1.5}),
        ("هوامش ضيقة", "set_margins", {"value": 1.27}),
        ("الهوامش 2 سم", "set_margins", {"value": 2.0}),
        ("العناوين بخط عريض", "set_emphasis", {"scope": "headings", "bold": True}),
        ("العنوان مائل", "set_emphasis", {"scope": "title", "italic": True}),
        ("ورق A4", "set_page", {"page_size": "A4"}),
    ],
)
def test_the_builder_does_an_arabic_look_itself(
    request_text: str, op: str, fields: dict[str, object]
) -> None:
    for state in (library.load("project_proposal"), in_arabic(library.load("project_proposal"))):
        reading = rules.read(request_text, state)
        found = [o for o in reading.ops if o.op == op]
        assert found, f"{request_text!r}: {[o.op for o in reading.ops]}"
        said = found[0].model_dump(exclude_none=True)
        assert all(said.get(k) == v for k, v in fields.items()), said
        assert reading.unknown == []  # nothing left to the model


def test_both_parts_of_an_arabic_font_and_size_are_done() -> None:
    reading = rules.read("الخط Arial حجم 12", library.load("cv"))
    assert {o.op for o in reading.ops} == {"set_font", "set_size"}


def test_an_arabic_look_with_words_asked_leaves_the_words_to_the_model() -> None:
    reading = rules.read("اجعل العناوين سوداء وأضف قسم المهارات", library.load("cv"))
    assert any(o.op == "set_accent" for o in reading.ops)
    assert reading.unknown  # "add a skills section": the model's


@pytest.mark.parametrize(
    "request_text",
    ["font Traditional Arabic", "use Simplified Arabic font", "استخدم خط Traditional Arabic"],
)
def test_a_font_with_arabic_in_its_name_is_not_a_translation(request_text: str) -> None:
    ops = rules.read(request_text, library.load("cv")).ops
    assert [o.op for o in ops] == ["set_font"]


def test_text_colour_is_the_texts_not_the_headings() -> None:
    from offline_analyzer.builder.ops import apply_ops

    state = library.load("cv")
    headings = state.typography.accent  # the CV's own accent since 2026-11-10
    reading = rules.read("text color grey", state)
    after = apply_ops(state, reading.ops).state
    assert after.typography.text_color is not None and after.typography.accent == headings


@pytest.mark.parametrize(
    ("request_text", "family", "size"),
    [
        ("font Times New Roman 11", "Times New Roman", 11.0),
        ("use Book Antiqua 12", "Book Antiqua", 12.0),
        ("font Arial 12", "Arial", 12.0),
    ],
)
def test_a_size_after_a_long_font_name_is_read(request_text: str, family: str, size: float) -> None:
    ops = rules.read(request_text, library.load("report")).ops
    assert [(o.op, o.family or o.size) for o in ops] == [("set_font", family), ("set_size", size)]


def test_a_number_after_a_font_that_is_not_a_size_is_left() -> None:
    ops = rules.read("Arial 2 cm margins", library.load("report")).ops
    assert not any(o.op == "set_size" for o in ops)


@pytest.mark.parametrize(
    ("request_text", "section"),
    [
        ("make the second section bold", "Introduction"),
        ("make the last section italic", "Conclusion"),
        ("make the first section bold", "Summary"),
    ],
)
def test_a_section_by_its_place_is_that_section(request_text: str, section: str) -> None:
    from offline_analyzer.builder.ops import apply_ops

    state = library.load("report")
    ops = rules.read(request_text, state).ops
    assert [o.scope for o in ops] == [section]
    after = apply_ops(state, ops).state
    assert after.typography.body_bold is False and after.typography.body_italic is False


def test_a_section_that_is_not_there_is_said_not_done_to_all() -> None:
    from offline_analyzer.builder.ops import apply_ops

    state = library.load("report")
    applied = apply_ops(state, rules.read("make the ninth section bold", state).ops)
    assert applied.failed and applied.state.typography.body_bold is False


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        ("اجعل قسم الشروط عريضا", "bold text in the الشروط section"),
        ("اجعل قسم الشروط باللون الأحمر", "text color red in the الشروط section"),
        ("القسم الثاني مائل", "italic text in the second section"),
        ("القسم الأخير بخط عريض", "bold text in the last section"),
        ("اجعل قسم الأهداف بخط Arial", "font Arial in the الاهداف section"),
    ],
)
def test_a_section_said_in_arabic_is_that_section(arabic: str, english: str) -> None:
    assert in_english(arabic) == english


def test_a_section_to_add_is_not_a_section_to_style() -> None:
    assert in_english("اجعل العناوين سوداء وأضف قسم المهارات") == "headings black"
    assert in_english("أضف قسم المهارات") == ""


@pytest.mark.parametrize(
    ("request_text", "scope", "colour"),
    [
        ("make the Findings section red", "Findings", "red"),
        ("make the second section red", "Introduction", "red"),
        ("table header grey", "table", "grey"),
        ("make the table header light grey", "table", "light grey"),
        ("لون رأس الجدول رمادي فاتح", "table", "light grey"),
    ],
)
def test_a_colour_for_a_section_or_a_table(request_text: str, scope: str, colour: str) -> None:
    from offline_analyzer.builder.ops import apply_ops

    state = library.load("report")
    headings = state.typography.accent  # the report's own accent since 2026-11-10
    ops = rules.read(request_text, state).ops
    assert [(o.op, o.scope, o.color) for o in ops] == [("set_accent", scope, colour)]
    after = apply_ops(state, ops).state
    assert after.typography.accent == headings  # not the headings'
    if scope == "table":
        assert after.typography.table_header_color is not None
    else:
        assert next(s for s in after.sections if s.title == scope).style.color is not None


@pytest.mark.parametrize(
    "request_text",
    ["make the Terms section bold", "make the terms section red"],
)
def test_a_section_that_is_not_there_is_not_the_whole_document(request_text: str) -> None:
    from offline_analyzer.builder.ops import apply_ops

    state = library.load("report")
    headings = state.typography.accent  # the report's own accent since 2026-11-10
    applied = apply_ops(state, rules.read(request_text, state).ops)
    assert applied.failed
    t = applied.state.typography
    assert not t.body_bold and t.accent == headings


def test_a_built_table_header_is_drawn_in_its_colour(tmp_path: Path) -> None:
    from docx import Document
    from docx.oxml.ns import qn

    from offline_analyzer.builder import render
    from offline_analyzer.builder.ops import apply_ops

    state = library.load("invoice")
    state = apply_ops(state, rules.read("table header light grey", state).ops).state
    path = render.write(state, tmp_path / "invoice.docx")
    cell = Document(str(path)).tables[0].rows[0].cells[0]
    assert cell._tc.tcPr.find(qn("w:shd")).get(qn("w:fill")) == "D9D9D9"
