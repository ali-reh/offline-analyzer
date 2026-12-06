"""Styling any template or document by asking (Ali, 2026-11-06: "i want to be able to
edit template and document styling by prompts"): the look read from the words in
English or Arabic, the chat sending it to the right file, and the file changed -- the
person's own copied first, the chat's in place, with undo."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from docx import Document

from offline_analyzer.services.assistant import Assistant, Intent
from offline_analyzer.services.file_delivery import FileDelivery, MadeFile
from offline_analyzer.services.house_style import asks_words, look_of, look_said

# --- the look, read from the words -----------------------------------------------------


@pytest.mark.parametrize(
    ("request_text", "look"),
    [
        ("make the headers black", {"heading_color": "#000000"}),
        ("make the headings dark red", {"heading_color": "#7F0000"}),
        ("text color grey", {"text_color": "#7F7F7F"}),
        ("make the table header light grey", {"table_header_color": "#D9D9D9"}),
        ("font Arial 12", {"font": "Arial", "font_size": 12.0}),
        ("use Times New Roman", {"font": "Times New Roman"}),
        ("headings in Georgia", {"heading_font": "Georgia"}),
        ("headings size 16", {"heading_size": 16.0}),
        ("center the title", {"title_align": "center"}),
        ("justify the text", {"align": "justify"}),
        ("center the headings", {"heading_align": "center"}),
        ("line spacing 1.5", {"line_spacing": 1.5}),
        ("narrow margins", {"margins_cm": {"all": 1.27}}),
        ("margins 2 cm", {"margins_cm": {"all": 2.0}}),
        ("A4 page", {"page_size": "A4"}),
        ("landscape", {"orientation": "landscape"}),
        ("bold headings", {"heading_bold": True}),
        ("headings not bold", {"heading_bold": False}),
        ("italic title", {"title_italic": True}),
        ("smaller headings", {"heading_size_delta": -1.0}),
        ("اجعل العناوين سوداء", {"heading_color": "#000000"}),
        ("النص باللون الأسود", {"text_color": "#000000"}),
        ("لون رأس الجدول رمادي", {"table_header_color": "#7F7F7F"}),
        ("الخط Arial حجم 12", {"font": "Arial", "font_size": 12.0}),
        ("استخدم خط Traditional Arabic", {"font": "Traditional Arabic"}),
        ("وسط العنوان", {"title_align": "center"}),
        ("اجعل النص مضبوطا", {"align": "justify"}),
        ("تباعد الأسطر 1.5", {"line_spacing": 1.5}),
        ("هوامش ضيقة", {"margins_cm": {"all": 1.27}}),
        ("العناوين بخط عريض", {"heading_bold": True}),
    ],
)
def test_the_look_is_read_from_the_words(request_text: str, look: dict[str, Any]) -> None:
    assert look_of(request_text) == look


def test_several_looks_at_once() -> None:
    assert look_of("العناوين سوداء والنص رمادي") == {
        "heading_color": "#000000",
        "text_color": "#7F7F7F",
    }
    assert look_of("make the headings dark red and the font Times New Roman") == {
        "font": "Times New Roman",
        "heading_color": "#7F0000",
    }


@pytest.mark.parametrize(
    "request_text",
    [
        "add a skills section",
        "translate it",
        "make it one page",
        "change the date to May 5",
        "change the font of the cover letter template",  # no font named
    ],
)
def test_no_look_is_read_where_none_is_asked(request_text: str) -> None:
    assert look_of(request_text) == {}


def test_the_cover_letter_is_no_letter_sized_page() -> None:
    assert look_of("change the font of the cover letter template to Arial") == {"font": "Arial"}


@pytest.mark.parametrize(
    ("request_text", "words"),
    [
        ("make the table header grey", False),
        ("make the title blue", False),
        ("لون رأس الجدول رمادي", False),
        ("make the title blue and add a closing line", True),
        ("اجعل العناوين سوداء وأضف قسم المهارات", True),
        ("rewrite the intro", True),
    ],
)
def test_words_asked_besides_the_look(request_text: str, words: bool) -> None:
    assert asks_words(request_text) is words


def test_what_changed_is_said_in_the_persons_language() -> None:
    look = {"heading_color": "#000000", "font": "Arial", "font_size": 12.0}
    assert look_said(look) == "Changed the look: headings black, font Arial, text 12 pt."
    arabic = look_said(look, arabic=True)
    assert arabic.startswith("غيّرت المظهر:") and "لون العناوين أسود" in arabic
    assert look_said({}) == ""


# --- the chat sends it to the right file -----------------------------------------------

TEMPLATES = [
    ("t-report", "تقرير عن التنوع السكاني في لبنان", "Report"),
    ("t-cv", "CV", "CV"),
    ("t-cover", "Cover letter", "Letter"),
]
DOCUMENTS = [("d-lease", "Lease agreement - Rami Haddad"), ("d-q3", "Q3 sales report")]


def _plan(text: str, current: str | None = None) -> Any:
    assistant = Assistant(None, lambda: TEMPLATES, lambda: DOCUMENTS, lambda: ["Report"])
    return assistant.plan(text, current=current)


@pytest.mark.parametrize(
    "request_text",
    [
        "make the headers black",
        "اجعل العناوين سوداء",
        "وسط العنوان",
        "font Arial 12",
        "الخط Arial حجم 12",
        "narrow margins",
        "justify the text",
        "can you make the headers black",
        "undo",
    ],
)
def test_with_a_document_open_a_look_changes_it(request_text: str) -> None:
    assert _plan(request_text, current="Offer.docx").intent is Intent.CHANGE_ARTIFACT


@pytest.mark.parametrize(
    ("request_text", "template"),
    [
        ("make the headers of my cv template black", "t-cv"),
        ("change the font of the cover letter template to Arial", "t-cover"),
        ("اجعل عناوين قالب السيرة الذاتية سوداء", "t-cv"),
    ],
)
def test_a_look_on_a_template_named_goes_to_that_template(request_text: str, template: str) -> None:
    plan = _plan(request_text)
    assert plan.intent is Intent.RESTYLE and plan.template_id == template and plan.look


@pytest.mark.parametrize(
    ("request_text", "document"),
    [
        ("make the headers in the lease black", "d-lease"),
        ("change the font of the Q3 sales report to Arial", "d-q3"),
    ],
)
def test_a_look_on_a_document_named_goes_to_that_document(request_text: str, document: str) -> None:
    plan = _plan(request_text)
    assert plan.intent is Intent.RESTYLE and plan.document_id == document and plan.look


@pytest.mark.parametrize(
    ("request_text", "template"),
    [
        ("modify the cv template", "t-cv"),
        ("edit my cv template", "t-cv"),
        ("open my cv template", "t-cv"),
        ("عدل قالب السيرة الذاتية", "t-cv"),
        ("modify a template", None),
    ],
)
def test_modifying_a_template_opens_it_to_change(request_text: str, template: str | None) -> None:
    plan = _plan(request_text)
    assert plan.intent is Intent.RESTYLE and plan.look == {} and plan.template_id == template


def test_with_nothing_open_or_named_the_chat_asks_which() -> None:
    plan = _plan("make the headers black")
    assert plan.intent is Intent.RESTYLE and plan.look == {"heading_color": "#000000"}
    assert plan.template_id is None and plan.document_id is None


@pytest.mark.parametrize(
    ("request_text", "not_intent"),
    [
        ("make a cv with black headings", Intent.RESTYLE),
        ("اعمل لي سيرة ذاتية بعناوين سوداء", Intent.RESTYLE),
        ("what font is best for a cv?", Intent.RESTYLE),
        ("change the theme to dark", Intent.RESTYLE),
        ("خلّي الشاشة غامقة", Intent.RESTYLE),
        ("the report is in Arial", Intent.RESTYLE),
        ("I want to change my house style to Calibri and navy blue", Intent.RESTYLE),
    ],
)
def test_not_a_look_change(request_text: str, not_intent: Intent) -> None:
    plan = _plan(request_text)
    assert not (plan.intent is not_intent and plan.look is not None)


# --- the file changed -------------------------------------------------------------------


def _word(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph("Report", style="Title")
    document.add_paragraph("Summary", style="Heading 1")
    document.add_paragraph("It covers {{topic}}.")
    document.save(str(path))
    return path


def _heading_colour(path: Path) -> str | None:
    colour = Document(str(path)).styles["Heading 1"].font.color
    return str(colour.rgb) if colour.type is not None else None


def test_their_own_file_is_copied_and_the_copy_changed(tmp_path: Path) -> None:
    theirs = _word(tmp_path / "library" / "Report.docx")
    chat = tmp_path / "chat"
    made = FileDelivery(None, None, None).revise(theirs, "make the headers black", chat)
    assert isinstance(made, MadeFile)
    assert made.path == chat / "Report (styled).docx"
    assert _heading_colour(made.path) == "000000"
    assert _heading_colour(theirs) != "000000"  # theirs untouched
    assert made.summary == "Changed the look: headings black."


def test_the_chats_own_file_is_changed_in_place_and_undone(tmp_path: Path) -> None:
    chat = tmp_path / "chat"
    mine = _word(chat / "Report.docx")
    delivery = FileDelivery(None, None, None)
    first = delivery.revise(mine, "اجعل العناوين سوداء", chat)
    assert isinstance(first, MadeFile) and first.path == mine
    assert _heading_colour(mine) == "000000"
    assert first.summary.startswith("غيّرت المظهر")
    delivery.revise(mine, "make the headings dark red", chat)
    assert _heading_colour(mine) == "7F0000"
    undone = delivery.revise(mine, "undo", chat)
    assert isinstance(undone, MadeFile) and undone.summary.startswith("Undone")
    assert _heading_colour(mine) == "000000"
    changes = delivery.revise(mine, "what did you change?", chat)
    assert "اجعل العناوين سوداء" in changes.question  # type: ignore[union-attr]


def test_undo_with_nothing_changed_says_so(tmp_path: Path) -> None:
    chat = tmp_path / "chat"
    mine = _word(chat / "Report.docx")
    said = FileDelivery(None, None, None).revise(mine, "undo", chat)
    assert said.path is None and "nothing to undo" in said.question  # type: ignore[union-attr]


def test_words_and_a_look_together(tmp_path: Path) -> None:
    from offline_analyzer.services.document_editor import Edited

    chat = tmp_path / "chat"
    mine = _word(chat / "Report.docx")
    delivery = FileDelivery(None, None, None)
    copied = chat / "Report (changed).docx"

    def edit_file(path: Path, request: str, folder: Path) -> Edited:
        Document(str(path)).save(str(copied))
        return Edited(copied, changes=["Added a closing line."])

    delivery.edit_file = edit_file  # type: ignore[method-assign]
    made = delivery.revise(mine, "make the headers black and add a closing line", chat)
    assert made.path == copied and _heading_colour(copied) == "000000"
    assert made.changes[-1] == "Changed the look: headings black."  # type: ignore[union-attr]


def test_only_word_files_take_a_look(tmp_path: Path) -> None:
    pdf = tmp_path / "chat" / "Report.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4")
    with pytest.raises(ValueError, match="Only Word files"):
        FileDelivery(None, None, None).look_file(pdf, {"heading_color": "#000000"}, pdf.parent)


def test_a_built_document_asked_in_arabic_is_answered_in_arabic(tmp_path: Path) -> None:
    from offline_analyzer.builder.service import DocumentBuilder

    builder = DocumentBuilder(None)
    made = builder.create_template("قالب مقترح مشروع", tmp_path).path
    delivery = FileDelivery(None, None, None, builder=builder)
    result = delivery.revise(made, "هوامش ضيقة", tmp_path)
    assert isinstance(result, MadeFile) and result.path == made
    assert result.summary == "غيّرت المظهر: الهوامش 1.27 سم."
    english = delivery.revise(made, "wide margins", tmp_path)
    assert not english.summary.startswith("غيّرت")  # type: ignore[union-attr]


# --- one section of a Word file ---------------------------------------------------------


def _offer(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph("Offer of employment", style="Title")
    for head, text in (
        ("Terms", "You start on {{start_date}} at {{salary}}."),
        ("Benefits", "Health cover and 25 days leave."),
        ("الشروط العامة", "تسري هذه الشروط من تاريخ {{date}}."),
    ):
        document.add_paragraph(head, style="Heading 1")
        document.add_paragraph(text)
    document.save(str(path))
    return path


def _first_run(path: Path, starts: str) -> Any:
    return next(p for p in Document(str(path)).paragraphs if p.text.startswith(starts)).runs[0]


def test_the_outline_is_the_files_own_headings(tmp_path: Path) -> None:
    from offline_analyzer.templates.word_look import outline

    assert outline(_offer(tmp_path / "Offer.docx")) == ["Terms", "Benefits", "الشروط العامة"]


@pytest.mark.parametrize(
    ("request_text", "section", "look"),
    [
        ("make the Terms section bold", "Terms", {"body_bold": True}),
        ("make the second section red", "Benefits", {"text_color": "#C00000"}),
        ("اجعل قسم الشروط العامة مائلا", "الشروط العامة", {"body_italic": True}),
        ("make the last section font Arial", "الشروط العامة", {"font": "Arial"}),
    ],
)
def test_a_section_is_read_against_the_files_own(
    request_text: str, section: str, look: dict[str, Any]
) -> None:
    said = look_of(request_text, ["Terms", "Benefits", "الشروط العامة"])
    assert said == {"sections": {section: look}}


def test_only_that_section_is_changed(tmp_path: Path) -> None:
    chat = tmp_path / "chat"
    mine = _offer(chat / "Offer.docx")
    delivery = FileDelivery(None, None, None)
    made = delivery.revise(mine, "make the Terms section bold", chat)
    assert made.summary == "Changed the look: the Terms section: text bold."  # type: ignore[union-attr]
    assert _first_run(mine, "You start").bold is True
    assert _first_run(mine, "Health").bold is not True
    delivery.revise(mine, "make the second section red", chat)
    assert str(_first_run(mine, "Health").font.color.rgb) == "C00000"
    assert _first_run(mine, "You start").font.color.type is None
    delivery.revise(mine, "اجعل قسم الشروط العامة مائلا", chat)
    assert _first_run(mine, "تسري").italic is True
    assert _first_run(mine, "Health").italic is not True


@pytest.mark.parametrize(
    ("request_text", "said"),
    [
        ("make the Pricing section bold", "has no section called"),
        ("اجعل قسم الأسعار عريضا", "لا يوجد قسم باسم"),
    ],
)
def test_a_section_the_file_has_not_is_said_with_the_ones_it_has(
    tmp_path: Path, request_text: str, said: str
) -> None:
    chat = tmp_path / "chat"
    mine = _offer(chat / "Offer.docx")
    before = mine.read_bytes()
    answer = FileDelivery(None, None, None).revise(mine, request_text, chat)
    assert answer.path is None and said in answer.question  # type: ignore[union-attr]
    assert "Terms" in answer.question  # type: ignore[union-attr]
    assert mine.read_bytes() == before


def test_a_section_look_with_a_document_open_changes_it() -> None:
    for text in ("make the Terms section bold", "اجعل قسم الشروط عريضا"):
        assert _plan(text, current="Offer.docx").intent is Intent.CHANGE_ARTIFACT


def test_a_section_by_its_place_is_kept_until_the_file_is_known() -> None:
    # "make the second section bold": not the whole text's look (it was body_bold), and
    # not a sample document's second section -- the file's own, once it is open.
    assert look_of("make the second section bold") == {"sections": {"second": {"body_bold": True}}}
