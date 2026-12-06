"""What the real Arabic evaluation found (doc-lab/arabic-real, 2026-11-06), kept fixed:
Arabic requests for templates, forms and articles are made in the chat, not answered in
words; a template asked for a particular use is designed for it, in Arabic, not the
library's general one; Arabic replies and names; articles long, with their facts, and
without empty bylines or sources to fill."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder.state import PLACEHOLDER
from offline_analyzer.services.assistant import Assistant, Intent
from tests.builder_support import ScriptedModel, builder

MADE = {
    Intent.MAKE_DOCUMENT,
    Intent.WRITE_DOCUMENT,
    Intent.DESIGN_TEMPLATE,
    Intent.EXTRACT_TEMPLATE,
}


def _intent(text: str) -> Intent:
    return Assistant(None, lambda: [], lambda: [], lambda: []).plan(text).intent


# --- routing: the evaluation's prompts, made in the chat ------------------------------


@pytest.mark.parametrize(
    "request_text",
    [
        "قالب استمارة مقترح مشروع تقدمه منظمة غير حكومية إلى جهة حكومية",
        "قالب مقترح بحثي لطالب ماجستير",
        "اكتب دعوة لتقديم مقترحات لتمويل مبادرات محلية لمنظمات المجتمع المدني في صعيد مصر",
        "نموذج مبادرة مجتمعية",
        "قالب استمارة تقديم مقترح مشروع للحصول على دعم مالي وفني لتوسيع الأنشطة وخلق فرص عمل",
        "مقترح منحة صغيرة لتعزيز التنمية وتمكين التعاونيات العاملة في سلسلة قيمة القمح",
        "قالب محضر اجتماع مجلس إدارة شركة مساهمة",
        "قالب محضر اجتماع مع جدول الأعمال",
        "قالب سيرة ذاتية مختصرة بالعربي",
        "نموذج خطاب رسمي موجه إلى مدير شركة",
        "اكتب مقالا عن الطاقة الشمسية",
        "مقال عن تغير المناخ",
        "اكتب مقال عن الذكاء الاصطناعي",
        "اكتب مقالا عن تكنولوجيا التعليم والتعليم الإلكتروني",
        "arabic small grant proposal for strengthening wheat cooperatives",
        "write an article about solar energy",
        "research proposal template for a master's student",
        "board meeting minutes template for a joint stock company",
        "community initiative form",
        "write a call for proposals for local NGOs",
    ],
)
def test_a_document_or_template_asked_for_is_made(request_text: str) -> None:
    assert _intent(request_text) in MADE


@pytest.mark.parametrize(
    "request_text",
    [
        "قالب السيرة الذاتية تبعي منيح ولا صار قديم؟",
        "نموذج الذكاء الاصطناعي بطيء",
        "the cv template is broken",
        "forms",
        "what is a research proposal template?",
    ],
)
def test_said_about_a_template_or_the_model_is_not_a_new_one(request_text: str) -> None:
    assert _intent(request_text) is not Intent.DESIGN_TEMPLATE


def test_a_document_on_an_existing_template_is_not_a_new_template() -> None:
    text = "بدي تقرير عن التنوع السكاني بطرابلس على نفس قالب تقرير لبنان"
    assert _intent(text) is Intent.WRITE_DOCUMENT


# --- templates: designed for what was asked, in Arabic -----------------------------------

RESEARCH: dict[str, Any] = {
    "doc_type": "research_proposal",
    "name": "مقترح بحثي",
    "header": {"title": "{{research_title}}", "subtitle": "مقترح بحثي لرسالة ماجستير",
               "details": ["{{student_name}}", "{{supervisor_name}}"]},
    "sections": [
        {"title": "الملخص", "kind": "text", "paragraphs": ["{{abstract}} (لا يزيد عن 300 كلمة)"]},
        {"title": "مشكلة البحث", "kind": "text", "paragraphs": ["{{research_problem}}"]},
        {"title": "أسئلة البحث", "kind": "list", "repeat": "questions", "items": ["{{questions}}"]},
        {"title": "الأهداف", "kind": "list", "repeat": "objectives", "items": ["{{objectives}}"]},
        {"title": "الدراسات السابقة", "kind": "text", "paragraphs": ["{{literature_review}}"]},
        {"title": "المنهجية", "kind": "pairs", "pairs": [
            {"label": "التصميم", "value": "{{research_design}}"},
            {"label": "العينة", "value": "{{sample}}"}]},
        {"title": "المراجع", "kind": "list", "repeat": "references", "items": ["{{references}}"]},
    ],
}  # fmt: skip


def test_a_template_for_a_particular_use_is_designed_for_it_in_arabic(tmp_path: Path) -> None:
    model = ScriptedModel([RESEARCH])
    result = builder(model).create_template("قالب مقترح بحثي لطالب ماجستير", tmp_path)
    prompt = model.prompts[-1]
    assert "Skill: designing a template" in prompt and "ARABIC" in prompt
    assert "{{project_title}}" not in prompt  # not the library's general proposal to copy
    state = result.state
    assert "research_problem" in state.placeholders() and "questions" in state.placeholders()
    assert [s.title for s in state.sections][:2] == ["الملخص", "مشكلة البحث"]
    assert state.language == "ar" and state.typography.align == "right"
    assert result.path.name.startswith("قالب مقترح بحثي")
    assert result.reply.startswith("هذا قالب مقترح بحثي") and "حقل" in result.reply


def test_a_runaway_design_is_asked_again(tmp_path: Path) -> None:
    runaway = RESEARCH | {
        "sections": [
            *RESEARCH["sections"][:6],
            {"title": "الخطة", "kind": "list", "repeat": "plan_" + "and_dates_" * 10,
             "items": ["{{plan_" + "and_dates_" * 10 + "}}"]},
        ]
    }  # fmt: skip
    model = ScriptedModel([runaway, RESEARCH])
    result = builder(model).create_template("قالب مقترح بحثي لطالب ماجستير", tmp_path)
    assert len(model.prompts) == 2
    assert all(len(name) <= 40 for name in result.state.placeholders())


@pytest.mark.parametrize(
    "request_text",
    ["قالب سيرة ذاتية مختصرة بالعربي", "proposal template", "cv template in arabic"],
)
def test_a_plain_template_of_a_kind_is_the_librarys(request_text: str, tmp_path: Path) -> None:
    model = ScriptedModel([])
    result = builder(model).create_template(request_text, tmp_path)
    assert model.prompts == []  # no design asked
    assert result.state.placeholders()


def test_an_arabic_library_template_has_an_arabic_name(tmp_path: Path) -> None:
    result = builder(ScriptedModel([])).create_template("قالب سيرة ذاتية مختصرة بالعربي", tmp_path)
    assert result.path.name.startswith("قالب") and result.reply.startswith("هذا قالب")


def test_an_english_template_reply_stays_english(tmp_path: Path) -> None:
    result = builder(ScriptedModel([])).create_template("proposal template", tmp_path)
    assert result.reply.startswith("Here is the") and "template" in result.path.name


def test_arabic_placeholder_names_are_fields() -> None:
    found = [m.group(1) for m in PLACEHOLDER.finditer("{{اسم_المنظمة}} و {{الميزانية.البند}}")]
    assert found == ["اسم_المنظمة", "الميزانية.البند"]
    assert PLACEHOLDER.search("{{1st}}") is None


# --- articles: long, with their facts, no blanks for byline or sources ------------------


def _article(words_per_paragraph: int) -> dict[str, Any]:
    counter = iter(range(100))

    def paragraph() -> str:  # each its own: the same paragraph twice is kept once
        return (
            f"فقرة {next(counter)} "
            + " ".join(["كلمة"] * (words_per_paragraph - 7))
            + (" تبلغ القدرة المركبة 1600 جيجاواط.")
        )

    return {
        "doc_type": "article",
        "name": "الطاقة الشمسية",
        "header": {"title": "الطاقة الشمسية", "details": ["[اسم الكاتب]", "[التاريخ]"]},
        "sections": [
            {"title": "مقدمة", "kind": "text", "paragraphs": [paragraph(), paragraph()]},
            {"title": "كيف تعمل", "kind": "text", "paragraphs": [paragraph(), paragraph()]},
            {"title": "الفوائد", "kind": "text", "paragraphs": [paragraph(), paragraph()]},
            {"title": "التحديات", "kind": "text", "paragraphs": [paragraph(), paragraph()]},
            {"title": "الخاتمة", "kind": "text", "paragraphs": [paragraph()]},
            {"title": "المراجع", "kind": "list", "items": ["[المصدر 1]", "[المصدر 2]"]},
        ],
    }


def test_an_article_keeps_its_facts_and_drops_empty_byline_and_sources(tmp_path: Path) -> None:
    model = ScriptedModel([_article(80)])
    result = builder(model).make_document("اكتب مقالا عن الطاقة الشمسية", tmp_path)
    state = result.state
    assert "ARTICLE: 800 to 1000 words" in model.prompts[-1]
    assert "1600" in " ".join(state.texts())  # general knowledge, not a blank
    assert state.header.details == []
    assert all(s.title != "المراجع" for s in state.sections)
    assert result.reply.startswith("هذا «")


def test_a_short_article_is_asked_again_longer(tmp_path: Path) -> None:
    model = ScriptedModel([_article(20), _article(80)])
    result = builder(model).make_document("write an article about solar energy", tmp_path)
    assert len(model.prompts) == 2 and "too short" in model.prompts[-1]
    assert sum(len(t.split()) for t in result.state.texts()) >= 600


def test_numbers_in_a_proposal_are_still_not_invented(tmp_path: Path) -> None:
    proposal = _article(80) | {"doc_type": "proposal", "name": "مقترح منحة"}
    result = builder(ScriptedModel([proposal])).make_document(
        "مقترح منحة صغيرة لتعزيز التعاونيات", tmp_path
    )
    assert "1600" not in " ".join(result.state.texts())


# --- designs drawn whole: the model's shape mistakes, put right -------------------------


def test_the_schema_asks_for_the_repeat_name_before_the_items() -> None:
    from offline_analyzer.builder.model import DRAFT_SCHEMA, TEMPLATE_SCHEMA

    for schema in (TEMPLATE_SCHEMA, DRAFT_SCHEMA):
        order = list(schema["properties"]["sections"]["items"]["properties"])
        assert order.index("repeat") < order.index("items") < order.index("table")
        assert schema["properties"]["sections"]["items"]["properties"]["repeat"]["maxLength"] <= 40


def test_a_text_section_written_as_items_is_drawn_as_paragraphs(tmp_path: Path) -> None:
    misshaped = RESEARCH | {
        "sections": [
            {"title": "المقدمة", "kind": "text", "repeat": "introduction",
             "items": ["{{introduction}}"], "signers": ["{{contact_person}}"]},
            *RESEARCH["sections"],
        ]
    }  # fmt: skip
    result = builder(ScriptedModel([misshaped])).create_template(
        "قالب مقترح بحثي لطالب ماجستير", tmp_path
    )
    first = result.state.sections[0]
    assert first.paragraphs == ["{{introduction}}"] and first.items == []
    assert first.repeat is None and first.signers == []


# --- clean Arabic: no other scripts, no broken headings, the Arabic comma ----------------


@pytest.mark.parametrize(
    ("heading", "clean"),
    [
        ("الأهداف والPriorities الأولويات", "الأهداف والأولويات"),  # noqa: RUF001
        ("من يمكنه التقديم (ال Eligibility)", "من يمكنه التقديم"),
        ("معايير الاختيار (Selection criteria)", "معايير الاختيار"),
        ("الthemes / الجلسات", "الجلسات"),  # noqa: RUF001
    ],
)
def test_an_english_word_in_an_arabic_heading_leaves_no_pieces(heading: str, clean: str) -> None:
    from offline_analyzer.builder.service import _script_only
    from offline_analyzer.builder.state import DocState

    state = DocState.model_validate(
        {"doc_type": "x", "name": "x", "language": "ar",
         "sections": [{"title": heading, "kind": "text", "paragraphs": ["نص"]}]}
    )  # fmt: skip
    _script_only(state)
    assert state.sections[0].title == clean


def test_thai_and_cyrillic_are_taken_out_and_commas_are_arabic() -> None:
    from offline_analyzer.builder.service import _script_only
    from offline_analyzer.builder.state import DocState

    state = DocState.model_validate(
        {"doc_type": "x", "name": "x", "language": "ar", "sections": [
            {"title": "السекريتارية", "kind": "text",
             "paragraphs": ["الأمن الغذائي والโภري", "المبلغ 1,000 دولار"]},
            {"title": "التوقيع", "kind": "signature",
             "signers": ["{{organization_name}}, المنظمة"]},
        ]}
    )  # fmt: skip
    _script_only(state)
    words = " ".join(state.texts())
    assert "سек" not in words and "โภ" not in words
    assert state.sections[1].signers == ["{{organization_name}}، المنظمة"]
    assert "1,000" in words  # a number's comma stays


def test_a_designed_arabic_template_is_cleaned_too(tmp_path: Path) -> None:
    cyrillic = RESEARCH | {
        "sections": [{"title": "السекريتارية", "kind": "text", "paragraphs": ["{{secretary}}"]},
                     *RESEARCH["sections"]]
    }  # fmt: skip
    result = builder(ScriptedModel([cyrillic])).create_template(
        "قالب مقترح بحثي لطالب ماجستير", tmp_path
    )
    assert "ек" not in result.state.sections[0].title


@pytest.mark.parametrize(
    ("hint", "said", "write"),
    [
        ("write: a short summary", "a short summary", True),
        ("اكتب: ملخصا للمشروع", "ملخصا للمشروع", True),
        ("the applicant's name", "the applicant's name", False),
    ],
)
def test_a_field_to_write_is_said_in_either_language(hint: str, said: str, write: bool) -> None:
    from offline_analyzer.builder.fill import written_hint

    assert written_hint(hint) == (said, write)
