"""Suite: CREATE -- templates made clean, designed and ready to fill (Task 28).

Every library template loads, holds only placeholders (no sample data), is drawn in every
format, and is the one a request names -- however it is said, misspelt or in Arabic.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from docx import Document

from offline_analyzer.builder import library, render, store
from offline_analyzer.builder.state import PLACEHOLDER, DocState
from tests.builder_support import ScriptedModel, builder

KEYS = library.names()
FORMATS = ("docx", "md", "html", "txt")


def test_the_library_has_the_sixteen_templates_asked_for() -> None:
    # The library replaced on 2026-11-10: sixteen kinds, each with an Arabic one beside it.
    assert set(KEYS) == {
        "cv", "cv_two_column", "cover_letter", "letter", "invoice", "meeting_notes",
        "report", "project_proposal", "certificate", "memo", "internship_report",
        "research_proposal", "grant_proposal", "article", "academic_article", "blog_article",
    }  # fmt: skip
    assert all(library.has_arabic(key) for key in KEYS)


@pytest.mark.parametrize("key", KEYS)
def test_a_template_is_a_template_with_placeholders(key: str) -> None:
    state = library.load(key)
    assert state.role == "template"
    assert len(state.placeholders()) >= 5
    # Digits after the first letter are names too ("section_1_heading", the new articles).
    field = r"[a-z_][a-z0-9_]*"
    assert all(re.fullmatch(rf"{field}(?:\.{field})?", name) for name in state.placeholders())


@pytest.mark.parametrize("key", KEYS)
def test_a_template_has_no_sample_data(key: str) -> None:
    """Fixed words only (Dear, Sincerely, Invoice); every value is a placeholder."""
    state = library.load(key)
    for text in state.texts():
        # A caption's number is a fixed word ("Table 1.", the academic article's), not data.
        bare = re.sub(r"\b(?:Table|Figure) \d+\.", "", PLACEHOLDER.sub("", text))
        assert not re.search(r"\d", bare), text
        assert not re.search(r"@|\+\d", bare), text


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("arabic", [False, True])
def test_a_template_carries_its_designed_look(key: str, arabic: bool) -> None:
    """Since 2026-11-10 each template has its own designed look (no longer plain black):
    an accent colour and its fonts."""
    typography = library.load(key, arabic=arabic).typography
    assert typography.accent and re.fullmatch(r"#[0-9A-Fa-f]{6}", typography.accent)
    assert typography.body_font


@pytest.mark.parametrize("key", KEYS)
def test_a_template_has_sections_with_unique_ids(key: str) -> None:
    state = library.load(key)
    ids = [s.id for s in state.sections]
    assert ids and len(ids) == len(set(ids)) and all(ids)


@pytest.mark.parametrize("key", KEYS)
def test_each_load_is_a_new_document(key: str) -> None:
    assert library.load(key).id != library.load(key).id


@pytest.mark.parametrize("key", KEYS)
def test_a_template_round_trips_as_json(key: str) -> None:
    state = library.load(key)
    assert DocState.model_validate(json.loads(state.model_dump_json())) == state


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("fmt", FORMATS)
def test_a_template_is_drawn_with_its_placeholders_showing(
    key: str, fmt: str, tmp_path: Path
) -> None:
    state = library.load(key)
    path = render.write(state, tmp_path / f"t.{fmt}")
    text = _text(path)
    first = state.placeholders()[0]
    assert "{{" + first + "}}" in text


def _text(path: Path) -> str:
    if path.suffix == ".docx":
        document = Document(str(path))
        cells = [c.text for t in document.tables for r in t.rows for c in r.cells]
        return "\n".join([p.text for p in document.paragraphs] + cells)
    return path.read_text(encoding="utf-8")


REQUESTS = [
    ("create a cv template", "cv"),
    ("make me a resume template", "cv"),
    ("I need a CV", "cv"),
    ("curriculum vitae template please", "cv"),
    ("a simple modern resume", "cv"),
    ("cv tempalte", "cv"),
    ("resumee template", "cv"),
    ("a C.V. for a nurse", "cv"),
    ("سيرة ذاتية", "cv"),
    ("اعمل لي قالب السيرة الذاتية", "cv"),
    ("two column cv template", "cv_two_column"),
    ("a resume with 2 columns", "cv_two_column"),
    ("cv with a sidebar", "cv_two_column"),
    ("cover letter template", "cover_letter"),
    ("a covering letter for a job", "cover_letter"),
    ("motivation letter", "cover_letter"),
    ("رسالة تغطية", "cover_letter"),
    ("a formal letter template", "letter"),
    ("write a letter to the municipality", "letter"),
    ("official letter", "letter"),
    ("خطاب رسمي", "letter"),
    ("invoice template", "invoice"),
    ("an invioce for my client", "invoice"),
    ("a receipt", "invoice"),
    ("فاتورة", "invoice"),
    ("meeting notes template", "meeting_notes"),
    ("minutes of the board meeting", "meeting_notes"),
    ("a template for meeting minutes", "meeting_notes"),
    ("محضر اجتماع", "meeting_notes"),
    ("report template", "report"),
    ("a monthly reprot", "report"),
    ("تقرير شهري", "report"),
    ("project proposal template", "project_proposal"),
    ("a proposal for a new website", "project_proposal"),
    ("project plan", "project_proposal"),
    ("certificate template", "certificate"),
    ("a certificate of completion", "certificate"),
    ("an award for the best employee", "certificate"),
    ("شهادة تقدير", "certificate"),
    ("memo template", "memo"),
    ("a memorandum to all staff", "memo"),
    ("مذكرة داخلية", "memo"),
    ("internship report template", "internship_report"),
    ("my internship report", "internship_report"),
    ("a training report for university", "internship_report"),
    ("تقرير التدريب", "internship_report"),
]


@pytest.mark.parametrize(("request_text", "key"), REQUESTS)
def test_the_template_a_request_names(request_text: str, key: str) -> None:
    assert library.pick(request_text) == key


@pytest.mark.parametrize(
    "request_text",
    ["hello", "what can you do", "a template for a rental agreement", "a lab report form"],
)
def test_a_request_for_no_library_kind_names_none_or_a_report(request_text: str) -> None:
    assert library.pick(request_text) in (None, "report")


@pytest.mark.parametrize(("request_text", "key"), REQUESTS[::3])
def test_create_template_makes_one_file_with_its_state(
    request_text: str, key: str, tmp_path: Path
) -> None:
    result = builder().create_template(request_text, tmp_path)
    assert result.path.is_file() and store.is_built(result.path)
    assert result.state.role == "template"
    assert result.state.source_template == key
    files = [p for p in tmp_path.iterdir() if p.is_file()]
    assert files == [result.path]


@pytest.mark.parametrize("style", ["plain", "styled"])
def test_create_template_style(style: str, tmp_path: Path) -> None:
    result = builder().create_template("a cv template", tmp_path, style=style)
    # "plain" keeps the template's designed look (2026-11-10); "styled" keeps an accent
    # and puts lines under the headings.
    designed = library.load("cv").typography
    if style == "plain":
        assert result.state.typography == designed
    else:
        assert result.state.typography.accent and result.state.typography.dividers


def test_create_template_with_wishes_said_with_it(tmp_path: Path) -> None:
    result = builder().create_template(
        "a cv template with a publications section in Georgia font", tmp_path
    )
    state = result.state
    assert state.section("publications") is not None
    assert state.typography.body_font == "Georgia"


def test_a_kind_the_library_lacks_is_designed_by_the_model(tmp_path: Path) -> None:
    design = {
        "doc_type": "rental_agreement",
        "name": "Rental agreement",
        "header": {"title": "Rental agreement", "details": ["{{agreement_date}}"]},
        "sections": [
            {
                "title": "Parties",
                "kind": "pairs",
                "pairs": [{"label": "Landlord", "value": "{{landlord_name}}"}],
            },
            {
                "title": "Conditions",
                "kind": "list",
                "repeat": "conditions",
                "items": ["{{conditions}}"],
            },
        ],
    }
    model = ScriptedModel([{"template": "none"}, design])
    result = builder(model).create_template("a template for a rental agreement", tmp_path)
    assert result.state.doc_type == "rental_agreement"
    assert "landlord_name" in result.state.placeholders()
    assert "TEMPLATE_CREATION" not in model.prompts[-1]  # the skill's text, not its name
    assert "Skill: designing a template" in model.prompts[-1]


def test_without_a_model_an_unknown_kind_says_what_it_has(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="CV"):
        builder().create_template("a template for a rental agreement", tmp_path)


def test_the_example_given_to_the_model_is_a_compact_template() -> None:
    example = json.loads(library.example("report"))
    assert "sections" in example and "typography" not in example


def test_a_thin_design_is_asked_for_again(tmp_path: Path) -> None:
    thin = {
        "doc_type": "lease",
        "name": "Lease",
        "header": {"title": "Lease"},
        "sections": [{"title": "Terms", "kind": "text", "paragraphs": ["{{terms}}"]}],
    }
    full = {
        "doc_type": "lease",
        "name": "Lease",
        "header": {"title": "Lease", "details": ["{{date}}"]},
        "sections": [
            {
                "title": "Parties",
                "kind": "pairs",
                "pairs": [
                    {"label": "Landlord", "value": "{{landlord}}"},
                    {"label": "Tenant", "value": "{{tenant}}"},
                ],
            },
            {
                "title": "Rent",
                "kind": "pairs",
                "pairs": [{"label": "Monthly rent", "value": "{{rent}}"}],
            },
            {"title": "Terms", "kind": "list", "repeat": "terms", "items": ["{{terms}}"]},
        ],
    }
    model = ScriptedModel([{"template": "none"}, thin, full])
    result = builder(model).create_template("a template for a lease", tmp_path)
    assert len(result.state.sections) == 3
    assert "too few" in model.prompts[-1]


@pytest.mark.parametrize(
    ("request_text", "title"),
    [  # the Arabic templates' own titles (2026-11-10)
        ("اعمل لي قالب سيرة ذاتية", "الخبرات العملية"),
        ("قالب فاتورة", "العناصر"),
        ("قالب محضر اجتماع", "المشاركون"),
    ],
)
def test_asked_in_arabic_the_template_is_arabic(
    request_text: str, title: str, tmp_path: Path
) -> None:
    result = builder().create_template(request_text, tmp_path)
    assert result.state.language == "ar" and result.state.rtl
    assert title in [s.title for s in result.state.sections]
    assert result.state.placeholders()  # the fields keep their names
