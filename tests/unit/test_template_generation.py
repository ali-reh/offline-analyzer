"""Generating a template from a description (TF34), on a scripted model: questions
first for a short request, a draft whose every declared field the reader finds again
(no more, no fewer), refinements that change only what they name, right to left for
Arabic, nothing in the library until saved, and a saved one fills and exports like an
upload."""

from __future__ import annotations

import copy
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind
from offline_analyzer.services.template_generation import TemplateGenerator, clean
from offline_analyzer.templates.docx_builder import DocxBuilder
from offline_analyzer.templates.docx_fields import DocxFieldReader, slug
from offline_analyzer.templates.pdf_converter import find_soffice


def _f(key: str, label: str, kind: str = "text") -> dict[str, Any]:
    return {"key": key, "label": label, "kind": kind, "required": True}


def _section(
    heading: str, *fields: dict[str, Any], tables: list[dict[str, Any]] = ()
) -> dict[str, Any]:  # type: ignore[assignment]
    return {
        "heading": heading,
        "instruction": f"Write the {heading.lower()} [here].",
        "fields": list(fields),
        "tables": list(tables),
    }


#: The worked example in template-filler-tasks.md (TF34).
FYP: dict[str, Any] = {
    "title": "Final Year Project Proposal",
    "category": "Proposal",
    "language": "en",
    "right_to_left": False,
    "title_fields": [
        _f("project_title", "Project title"),
        _f("university", "University"),
        _f("faculty", "Faculty"),
        _f("department", "Department"),
        _f("academic_year", "Academic year"),
        _f("supervisor_name", "Supervisor"),
        _f("submission_date", "Submission date", "date"),
    ],
    "sections": [
        _section(
            "Students",
            tables=[
                {
                    "key": "students",
                    "label": "Students",
                    "columns": ["Name", "ID", "Email"],
                    "rows": 1,
                }
            ],
        ),
        _section("Abstract", _f("abstract", "Abstract", "paragraph")),
        _section("Introduction and background", _f("introduction", "Introduction", "paragraph")),
        _section("Problem statement", _f("problem_statement", "Problem statement", "paragraph")),
        _section("Objectives", _f("objectives", "Objective", "list")),
        _section("Scope and limitations", _f("scope", "Scope and limitations", "paragraph")),
        _section("Literature review", _f("literature_review", "Literature review", "paragraph")),
        _section("Proposed methodology", _f("methodology", "Methodology", "paragraph")),
        _section("Tools and technologies", _f("tools", "Tool", "list")),
        _section(
            "Timeline",
            tables=[
                {
                    "key": "timeline",
                    "label": "Timeline",
                    "columns": ["Task", "Start", "End"],
                    "rows": 1,
                }
            ],
        ),
        _section(
            "Budget and resources",
            _f("budget_total", "Total"),
            tables=[{"key": "budget", "label": "Budget", "columns": ["Item", "Cost"], "rows": 1}],
        ),
        _section("Expected outcomes", _f("expected_outcomes", "Expected outcomes", "paragraph")),
        _section("References", _f("references", "Reference", "list")),
    ],
    "header_field": "project_title",
    "page_numbers": True,
}


class _Designer:
    """Answers the generation prompt from a script: questions for a short request,
    then the structures it is given, in order."""

    name = "fake-designer"

    def __init__(self, *structures: dict[str, Any], questions: bool = True) -> None:
        self.structures = list(structures)
        self.ask_first = questions
        self.prompts: list[str] = []

    def chat(self, messages: Any, **_: Any) -> str:
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        if "return `questions` and no structure" in prompt and self.ask_first:
            return json.dumps(
                {
                    "questions": [
                        {"question": "How many students are in the group?", "default": "one"},
                        {
                            "question": "Does the university want a budget section?",
                            "default": "yes",
                        },
                        {"question": "Which language?", "default": "English"},
                    ]
                }
            )
        return json.dumps({"questions": [], "structure": self.structures.pop(0)})


@pytest.fixture
def app(settings: Settings) -> Container:
    return build_container(settings)


def _generator(
    app: Container, *structures: dict[str, Any], questions: bool = True
) -> tuple[TemplateGenerator, _Designer]:
    model = _Designer(*structures, questions=questions)
    reader = DocxFieldReader()
    return TemplateGenerator(model, app.templates, reader, DocxBuilder()), model  # type: ignore[arg-type]


def test_a_short_request_asks_first_then_drafts_the_worked_example(app: Container) -> None:
    generator, _model = _generator(app, FYP)

    asked = generator.draft("generate me a proposal template for an FYP project")
    assert asked.questions[0].question == "How many students are in the group?"
    assert asked.structure is None and app.templates.list_templates() == []

    draft = generator.draft("generate me a proposal template for an FYP project", "just make it")

    assert draft.structure is not None and draft.missing == [] and draft.extra == []
    assert sorted(draft.found) == sorted(draft.structure.declared())
    headings = [s.heading for s in draft.structure.sections]
    assert headings[:3] == ["Students", "Abstract", "Introduction and background"]
    assert "References" in headings and "Budget and resources" in headings
    assert app.templates.list_templates() == []  # nothing saved until accepted


def test_the_reader_finds_exactly_the_declared_fields_with_their_kinds(tmp_path: Path) -> None:
    structure = clean(FYP, slug)
    path = DocxBuilder().build(structure, tmp_path / "fyp.docx")

    found = {f.key: f for f in DocxFieldReader().read(path)}

    assert set(found) == set(structure.declared())
    assert found["students"].kind is FieldKind.TABLE_ROW and found["students"].columns == [
        "name",
        "id",
        "email",
    ]
    assert found["objectives"].kind is FieldKind.LIST
    # The instruction "[here]" is the template's words, never a field.
    assert "here" not in found


def test_we_are_three_students_and_remove_the_budget_change_only_that(app: Container) -> None:
    three = copy.deepcopy(FYP)
    three["sections"][0]["tables"][0]["rows"] = 3
    no_budget = copy.deepcopy(three)
    no_budget["sections"] = [
        s for s in no_budget["sections"] if s["heading"] != "Budget and resources"
    ]
    generator, _model = _generator(app, FYP, three, no_budget, questions=False)
    first = generator.draft(
        "a proposal template for an FYP project with students, a timeline and a budget"
    )

    second = generator.refine(first, "we are three students")
    third = generator.refine(second, "remove the budget")

    assert second.missing == [] and second.extra == [] and third.missing == [] and third.extra == []
    assert second.structure.sections[0].tables[0].rows == 3  # type: ignore[union-attr]
    assert set(first.found) == set(second.found)  # three empty rows: same fields
    assert set(second.found) - set(third.found) == {"budget", "budget_total"}


def test_an_arabic_request_gives_a_right_to_left_template(tmp_path: Path) -> None:
    arabic = {
        "title": "طلب إجازة",
        "language": "ar",
        "title_fields": [_f("employee_name", "اسم الموظف")],
        "sections": [_section("السبب", _f("reason", "السبب", "paragraph"))],
    }
    structure = clean(arabic, slug)
    path = DocxBuilder().build(structure, tmp_path / "leave.docx")

    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert structure.right_to_left and "<w:bidi/>" in xml and "<w:rtl/>" in xml
    assert {f.key for f in DocxFieldReader().read(path)} == {"employee_name", "reason"}


def test_a_saved_template_fills_and_exports_like_an_upload(app: Container, tmp_path: Path) -> None:
    generator, _model = _generator(app, FYP, questions=False)
    draft = generator.draft("a proposal template for an FYP project", "one student, with a budget")

    template = generator.save(draft)

    assert template.category == "Proposal" and template.latest is not None
    assert template.latest.profile is not None  # profiled like an upload (TF18)
    project = app.projects.start(template.id).project
    for item in app.projects.fields(project):
        value: object = (
            ["One"]
            if item.kind is FieldKind.LIST
            else [{c: "x" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.label} text"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.approve(project.id)
    version = app.projects.generate(project.id)
    assert version.issues == []  # no placeholder left, nothing missing
    exported = app.projects.export(project.id, tmp_path, formats=["docx"])
    assert exported[0].path.exists()


@pytest.mark.skipif(find_soffice() is None, reason="LibreOffice is not installed here")
def test_libreoffice_opens_a_generated_template(tmp_path: Path) -> None:
    from offline_analyzer.templates.pdf_converter import LibreOfficeConverter

    path = DocxBuilder().build(clean(FYP, slug), tmp_path / "fyp.docx")
    LibreOfficeConverter().to_pdf(path, tmp_path / "fyp.pdf")
    assert (tmp_path / "fyp.pdf").stat().st_size > 1000


@pytest.mark.parametrize(
    ("mode", "title", "fields"),
    [
        ("cv", "CV", [_f("full_name", "Full name"), _f("skills", "Skill", "list")]),
        (
            "cover_letter",
            "Cover letter",
            [_f("recipient_name", "Recipient"), _f("body", "Body", "paragraph")],
        ),
        ("business_proposal", "Proposal", [_f("client", "Client"), _f("grand_total", "Total")]),
        (
            "internship_report",
            "Internship report",
            [_f("student_name", "Student"), _f("tasks", "Task", "list")],
        ),
        ("contract", "Service agreement", [_f("provider_name", "Provider"), _f("fee", "Fee")]),
        (
            "general",
            "Meeting minutes",
            [_f("meeting_date", "Date", "date"), _f("notes", "Notes", "paragraph")],
        ),
    ],
)
def test_one_description_per_document_mode(
    app: Container, mode: str, title: str, fields: list[dict[str, Any]]
) -> None:
    structure = {
        "title": title,
        "category": title,
        "title_fields": fields[:1],
        "sections": [_section("Main", *fields[1:])],
    }
    generator, _model = _generator(app, structure, questions=False)

    draft = generator.draft(f"a {title.lower()} template", "just make it")
    template = generator.save(draft)

    assert draft.missing == [] and draft.extra == []
    project = app.projects.start(template.id).project
    assert app.projects.mode(project).id == mode


FYP_REQUEST = "generate me a proposal template for an FYP project"


def _no_budget() -> dict[str, Any]:
    changed = copy.deepcopy(FYP)
    changed["sections"] = [s for s in changed["sections"] if s["heading"] != "Budget and resources"]
    return changed


def test_a_short_request_is_asked_about_even_when_the_model_drafts_at_once(
    app: Container,
) -> None:
    generator, _model = _generator(app, FYP, questions=False)  # it never asks

    asked = generator.draft(FYP_REQUEST)

    assert asked.structure is None and asked.questions  # code still asks first
    assert "How many people" in asked.questions[0].question


# --- the look, changed by chatting -----------------------------------------------------


def test_colours_and_fonts_are_understood_as_people_say_them() -> None:
    from offline_analyzer.services.template_generation import color

    structure = clean(
        {**FYP, "style": {"heading_color": "dark blue", "font": "arial", "font_size": 13}}, slug
    )

    assert structure.style.heading_color == "#1F3864" and structure.style.font == "Arial"
    assert structure.style.font_size == 13
    assert color("#c00000", "#000000") == "#C00000" and color("sparkly", "#123456") == "#123456"
    odd = clean({**FYP, "style": {"font": "Comic Sans", "font_size": 72}}, slug)
    assert odd.style.font == "Calibri" and odd.style.font_size == 11  # kept to what is safe


def test_the_word_file_has_the_colours_and_font(tmp_path: Path) -> None:
    from docx import Document

    structure = clean(
        {
            **FYP,
            "style": {
                "heading_color": "#C00000",
                "table_header_color": "#FFC000",
                "font": "Georgia",
            },
        },
        slug,
    )
    path = DocxBuilder().build(structure, tmp_path / "styled.docx")

    document = Document(str(path))
    assert str(document.styles["Heading 1"].font.color.rgb) == "C00000"
    assert document.styles["Normal"].font.name == "Georgia"
    with zipfile.ZipFile(path) as archive:
        assert b'w:fill="FFC000"' in archive.read("word/document.xml")
    assert {f.key for f in DocxFieldReader().read(path)} == set(structure.declared())  # still found


def test_a_change_that_names_no_colour_keeps_the_look(app: Container) -> None:
    styled = {**FYP, "style": {"heading_color": "#C00000"}}
    no_style = {k: v for k, v in FYP.items() if k != "style"}
    generator, _model = _generator(app, styled, no_style, questions=False)
    first = generator.draft("a proposal template for an FYP project", "just make it")

    second = generator.refine(first, "add a references section")

    assert second.structure is not None and second.structure.style.heading_color == "#C00000"


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("make the headings dark red and use Arial", {"heading_color": "#7F0000", "font": "Arial"}),
        (
            "table header light blue and the text gray",
            {"table_header_color": "#DEEAF6", "text_color": "#7F7F7F"},
        ),
        ("bigger text", {"font_size": 12}),
        ("font size 10 please", {"font_size": 10}),
        ("make the title #00AA55", {"heading_color": "#00AA55"}),
        ("add a column for Grade", {}),
    ],
)
def test_the_look_is_read_from_the_words(request_text: str, expected: dict[str, object]) -> None:
    """qwen3:14b gave a "dark red and Arial" request back with the look unchanged;
    code reads it from the words."""
    from offline_analyzer.core.models import StructureStyle
    from offline_analyzer.services.template_generation import style_from_request

    before = StructureStyle()
    after = style_from_request(request_text, before)

    assert after.model_dump() == {**before.model_dump(), **expected}


# --- the page limit: fitted in code, by the real pages ----------------------------------


@pytest.mark.parametrize(
    ("request_", "pages", "room"),
    [
        (
            "make the cv one page without losing any of the current content and "
            "consider the space for new content",
            1,
            0.25,
        ),
        ("the cv is now 2 pages, make it a single page without losing any content", 1, 0.0),
        ("keep it to two pages", 2, 0.0),
        ("خليها صفحة واحدة", 1, 0.0),
        ("add one page of references", None, 0.0),
        ("make the headings dark blue", None, 0.0),
    ],
)
def test_a_length_asked_for_in_words_becomes_the_page_limit(
    request_: str, pages: int | None, room: float
) -> None:
    from offline_analyzer.core.models import StructureStyle
    from offline_analyzer.services.template_generation import style_from_request

    style = style_from_request(request_, StructureStyle())
    assert style.pages == pages and style.room == room


def test_the_margins_and_spacing_are_set_on_the_page_and_the_styles(tmp_path: Path) -> None:
    from docx import Document

    structure = clean(copy.deepcopy(FYP))
    plain = DocxBuilder().build(structure, tmp_path / "plain.docx")
    structure.style = structure.style.model_copy(update={"margins": "narrow", "spacing": "compact"})
    tight = DocxBuilder().build(structure, tmp_path / "tight.docx")
    assert round(Document(str(plain)).sections[0].left_margin.cm, 1) == 3.2  # left as it was
    page = Document(str(tight)).sections[0]
    assert round(page.left_margin.cm, 2) == 1.27 and round(page.top_margin.cm, 2) == 1.27
    normal = Document(str(tight)).styles["Normal"].paragraph_format
    assert normal.space_after.pt == 2 and normal.line_spacing == 1.0


class _Pages:
    """LibreOffice, stood in for: how many pages a look prints on is given."""

    def unavailable(self) -> str | None:
        return None


def _fitting(app: Container, pages_of: Any, *structures: dict[str, Any]) -> TemplateGenerator:
    generator = TemplateGenerator(
        _Designer(*structures, questions=False),  # type: ignore[arg-type]
        app.templates,
        DocxFieldReader(),
        DocxBuilder(),
        converter=_Pages(),
        renderer=object(),
    )
    generator.measure = pages_of  # type: ignore[method-assign]
    return generator


def test_one_page_is_reached_by_tightening_the_look_and_nothing_is_left_out(
    app: Container,
) -> None:
    # Two pages until the spacing is compact and the margins narrow.
    def pages_of(_path: Path, style: Any) -> tuple[int, float]:
        tight = style.spacing == "compact" and style.margins == "narrow"
        return (1, 0.6) if tight else (2, 0.3)

    generator = _fitting(app, pages_of, FYP, FYP)
    draft = generator.draft(FYP_REQUEST, "just make it")
    changed = generator.refine(draft, "the cv is now 2 pages, make it a single page")
    assert changed.structure is not None and draft.structure is not None
    assert changed.structure.style.pages == 1
    assert changed.fit == "fits on 1 page: compact spacing, narrow margins"
    assert changed.found == draft.found  # every field still there


def test_room_for_new_content_and_a_look_too_tight_to_fit_are_said(app: Container) -> None:
    def pages_of(_path: Path, style: Any) -> tuple[int, float]:
        return (1, 0.9) if style.font_size > 10 else (1, 0.8)  # never below 0.75 full

    generator = _fitting(app, pages_of, FYP)
    draft = generator.draft(FYP_REQUEST, "just make it")
    refined = _fitting(app, pages_of, FYP).refine(
        draft, "make it one page and consider the space for new content"
    )
    assert refined.structure is not None and refined.structure.style.font_size == 10
    assert refined.fit == (
        "fits on 1 page (compact spacing, narrow margins, text 10 pt) and is 80% full, so "
        "the 25% kept free for new content does not fit: shorten something to make room"
    )


def test_a_later_change_keeps_the_page_limit(app: Container) -> None:
    def pages_of(_path: Path, _style: Any) -> tuple[int, float]:
        return 1, 0.5

    blue = copy.deepcopy(FYP)
    blue["style"] = {"heading_color": "#1F3864"}  # a style that says nothing of pages
    generator = _fitting(app, pages_of, FYP, FYP, blue)
    draft = generator.draft(FYP_REQUEST, "just make it")
    one = generator.refine(draft, "make it one page")
    again = generator.refine(one, "make the headings dark blue")
    assert again.structure is not None and again.structure.style.pages == 1
    assert again.fit == "fits on 1 page as it is"


def test_without_libreoffice_the_limit_is_kept_and_said_unchecked(app: Container) -> None:
    generator, _model = _generator(app, FYP, FYP, questions=False)
    draft = generator.draft(FYP_REQUEST, "just make it")
    changed = generator.refine(draft, "make it one page")
    assert changed.structure is not None and changed.structure.style.pages == 1
    assert "cannot be counted without LibreOffice" in changed.fit


def test_the_designer_knows_word_and_the_kind_of_template(app: Container) -> None:
    generator, model = _generator(app, FYP, questions=False)
    generator.draft("a CV template for a junior designer, one page, modern", "just make it")
    prompt = model.prompts[-1]
    assert "### Word" in prompt and "style.pages" in prompt
    assert "### CV" in prompt and "ATS-friendly" in prompt


def test_compact_puts_short_fields_side_by_side_and_every_field_is_still_found(
    tmp_path: Path,
) -> None:
    from docx import Document

    structure = clean(copy.deepcopy(FYP))
    plain = DocxBuilder().build(structure, tmp_path / "plain.docx")
    structure.style = structure.style.model_copy(update={"spacing": "compact"})
    tight = DocxBuilder().build(structure, tmp_path / "tight.docx")
    reader = DocxFieldReader()
    assert [f.key for f in reader.read(tight)] == [f.key for f in reader.read(plain)]
    assert len(Document(str(tight)).paragraphs) < len(Document(str(plain)).paragraphs)
    assert any("   ·   " in p.text for p in Document(str(tight)).paragraphs)


def test_a_length_is_no_number_of_rows() -> None:
    from offline_analyzer.services.template_generation import _counts

    assert not _counts("the cv is now 2 pages, make it a single page")
    assert not _counts("خليها صفحتين")
    assert _counts("three rows for the students") and _counts("add 2 rows")


def test_the_page_number_is_not_counted_as_content(app: Container, tmp_path: Path) -> None:
    import pymupdf

    class _Writer(_Pages):
        def to_pdf(self, source: Path, target: Path) -> None:
            pdf = pymupdf.open()
            page = pdf.new_page()  # A4-ish, 842 high
            page.insert_text((72, 120), "Profile: the only line of content")
            page.insert_text((72, 830), "1")  # the footer, low in a narrow margin
            pdf.save(str(target))

    generator = TemplateGenerator(
        _Designer(FYP, questions=False),  # type: ignore[arg-type]
        app.templates,
        DocxFieldReader(),
        DocxBuilder(),
        converter=_Writer(),
        renderer=object(),
    )
    style = clean(copy.deepcopy(FYP)).style.model_copy(update={"margins": "narrow"})
    source = tmp_path / "cv.docx"
    source.write_bytes(b"")
    pages, filled = generator.measure(source, style)
    assert pages == 1 and filled < 0.2
