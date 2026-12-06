"""Arabic templates and documents (Task 28, tested by Ali 2026-11-06 with a proposal):
right to left for real, months in either calendar's names, nothing invented."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn

from offline_analyzer.builder import library, render
from offline_analyzer.builder.arabic import in_arabic
from offline_analyzer.builder.fill import Sources, as_written, fields_of, filled
from offline_analyzer.services.assistant import Assistant, Intent
from tests.builder_support import ScriptedModel, builder

SOURCE = "الجدول الزمني: التصميم في كانون الأول 2026، البرمجة في كانون الثاني 2027."


@pytest.mark.parametrize(
    ("value", "given"),
    [
        ("ديسمبر 2026", True),
        ("كانون الأول 2026", True),
        ("يناير 2027", True),
        ("December 2026", True),
        ("مارس 2027", False),
        ("ديسمبر 2025", False),
    ],
)
def test_a_month_in_either_calendars_name_is_the_same_month(value: str, given: bool) -> None:
    assert Sources(SOURCE).has(value) is given


def test_a_month_is_written_as_the_person_wrote_it() -> None:
    assert as_written("ديسمبر 2026", SOURCE) == "كانون الأول 2026"
    assert as_written("you may", "in May") == "you may"  # English months are left alone


@pytest.mark.parametrize(
    ("value", "given"),
    [("حجز عبر الانترنت", True), ("الحجز عبر الإنترنت", True), ("وحجز", True), ("فندق", False)],
)
def test_arabic_words_compared_without_their_variants(value: str, given: bool) -> None:
    assert Sources("الأهداف: الحجز عبر الإنترنت").has(value) is given


def test_a_table_row_keeps_its_filled_cells() -> None:
    template = in_arabic(library.load("project_proposal"))
    # The proposal of 2026-11-10 has a work plan (phase, period, deliverable), not a timeline.
    values = {
        "work_plan": [{"phase": "التصميم", "period": "كانون الأول 2026", "deliverable": None}]
    }
    shown = render.drawn(filled(template, values))
    work_plan = shown.section("work_plan")
    assert work_plan is not None and work_plan.table is not None
    assert work_plan.table.rows == [["التصميم", "كانون الأول 2026", ""]]


def test_an_arabic_document_is_named_in_arabic(tmp_path: Path) -> None:
    template = in_arabic(library.load("project_proposal"))
    template.name = "Project proposal template"
    document = filled(template, {"project_title": "موقع حجز لفندق زحلة"})
    assert document.name == "مقترح مشروع - موقع حجز لفندق زحلة"


def _paragraph_alignment(paragraph: object) -> str | None:
    p_pr = paragraph._p.pPr  # type: ignore[attr-defined]
    jc = p_pr.find(qn("w:jc")) if p_pr is not None else None
    return jc.get(qn("w:val")) if jc is not None else None


def test_arabic_is_drawn_from_the_right(tmp_path: Path) -> None:
    state = in_arabic(library.load("project_proposal"))
    document = Document(str(render.write(state, tmp_path / "ar.docx")))
    # In a right-to-left paragraph "left" is the start: the right of the page.
    assert document.styles["Normal"].paragraph_format.alignment == 0  # LEFT
    assert all(t._tbl.tblPr.find(qn("w:bidiVisual")) is not None for t in document.tables)
    title = document.paragraphs[0]
    assert title._p.pPr.find(qn("w:bidi")) is not None
    assert "‎{{project_title}}‎" in title.text


def test_arabic_html_keeps_placeholders_left_to_right(tmp_path: Path) -> None:
    state = in_arabic(library.load("project_proposal"))
    page = render.write(state, tmp_path / "ar.html").read_text(encoding="utf-8")
    assert 'dir="rtl"' in page and '<bdi dir="ltr">{{project_title}}</bdi>' in page
    assert "text-align: right" in page


@pytest.mark.parametrize(
    "request_text",
    [
        "قالب مقترح مشروع",
        "اعمل لي قالب مقترح مشروع",
        "create a proposal template in arabic",
        "proposal template بالعربي",
    ],
)
def test_an_arabic_proposal_template_is_made(request_text: str, tmp_path: Path) -> None:
    result = builder().create_template(request_text, tmp_path)
    assert result.state.language == "ar"
    assert result.state.source_template == "project_proposal"
    assert "الميزانية التقديرية" in [s.title for s in result.state.sections]  # its own title


@pytest.mark.parametrize("request_text", ["قالب مقترح مشروع", "proposal template", "a cv template"])
def test_a_template_named_without_a_verb_is_made(request_text: str) -> None:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assert assistant.plan(request_text).intent is Intent.DESIGN_TEMPLATE


@pytest.mark.parametrize(
    "request_text", ["my templates", "templates", "what is a proposal template?"]
)
def test_not_every_line_with_template_is_a_request_to_make_one(request_text: str) -> None:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assert assistant.plan(request_text).intent is not Intent.DESIGN_TEMPLATE


def test_an_arabic_proposal_filled_from_arabic_details(tmp_path: Path) -> None:
    # The proposal of 2026-11-10: a work plan (phase, period, deliverable), a budget with a
    # total per item, the organisation that submits it.
    values = {
        "project_title": "موقع حجز إلكتروني لفندق زحلة",
        "organization": "إيلي فارس",
        "work_plan": [
            {"phase": "التصميم", "period": "ديسمبر 2026", "deliverable": "تصميم كامل"},
            {"phase": "البرمجة", "period": "يناير 2027", "deliverable": None},
        ],
        "budget": [{"item": "التصميم", "total": "2000 دولار"}],
    }
    request = (
        "املأ القالب: المشروع موقع حجز إلكتروني لفندق زحلة، أعدّه إيلي فارس. الجدول الزمني: "
        "التصميم في كانون الأول 2026، البرمجة في كانون الثاني 2027. الميزانية: التصميم 2000 دولار."
    )
    made = builder(ScriptedModel([values]))
    template = made.create_template("قالب مقترح مشروع", tmp_path).path
    result = made.fill(template, [("Request", request)], tmp_path)
    work_plan = render.drawn(result.state).section("work_plan")
    assert work_plan is not None and work_plan.table is not None
    assert [r[1] for r in work_plan.table.rows] == ["كانون الأول 2026", "كانون الثاني 2027"]
    assert "تصميم كامل" not in " ".join(result.state.texts())  # invented: left out
    assert result.state.language == "ar"
    assert fields_of(template.parent and made.state(template))  # the template is still there
