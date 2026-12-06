# ruff: noqa: E501
"""Long documents written section by section (Ali, 2026-11-09: "documents of more than 10
pages ... 80-90% pro documents"; the maker's one reply came out at three pages)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder.long_doc import ILLUSTRATIVE, pages_wanted
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.builder.state import DocState
from tests.builder_support import ScriptedModel


@pytest.mark.parametrize(
    ("request_", "pages"),
    [
        ("اعمل لي تقرير بالعربي من 12 صفحة عن الطاقة الشمسية", 12),
        ("a 10-12 pages business plan", 12),
        ("خطة عمل من عشر صفحات", 10),
        ("اكتب دراسة مفصلة عن التعليم", 6),
        ("make it one page", None),
        ("اعمل سيرة ذاتية", None),
        ("a 2 page letter", None),
    ],
)
def test_the_pages_a_request_asks_for(request_: str, pages: int | None) -> None:
    assert pages_wanted(request_) == pages


def test_illustrative_figures_are_read_in_both_languages() -> None:
    assert ILLUSTRATIVE.search("بأرقام توضيحية")
    assert ILLUSTRATIVE.search("بمحتوى توضيحي")
    assert ILLUSTRATIVE.search("with sample data")
    assert not ILLUSTRATIVE.search("بأرقام حقيقية")


OUTLINE = {
    "title": "الطاقة الشمسية في لبنان",
    "subtitle": "دراسة",
    "facts": ["القدرة المركبة 2023: 1200 ميغاواط"],
    "sections": [
        {"title": "الملخص التنفيذي", "purpose": "خلاصة", "words": 150, "table": None},
        {
            "title": "القدرة المركبة",
            "purpose": "أرقام",
            "words": 150,
            "table": {
                "title": "القدرة حسب السنة",
                "columns": ["السنة", "القدرة (ميغاواط)"],
                "rows": [["2021", "100 MW"], ["2022", "450"], ["2023", "1,200"]],
                "chart": {"type": "column", "title": "نمو القدرة"},
            },
        },
        {
            "title": "الحصص",
            "purpose": "توزيع",
            "words": 150,
            "table": {
                "title": "الحصص",
                "columns": ["القطاع", "الحصة (%)"],
                "rows": [["المنازل", "60"], ["المصانع", "40"]],
                "chart": {"type": "pie", "title": "توزيع الحصص"},
            },
        },
        {"title": "العوائق", "purpose": "عوائق", "words": 150, "table": None},
        {"title": "الخاتمة والتوصيات", "purpose": "خاتمة", "words": 150, "table": None},
    ],
}


def _writer(prompt: str) -> Any:
    if "Plan a professional document" in prompt:
        return OUTLINE
    if "table(s) for the sections" in prompt:
        return {
            "tables": [
                {
                    "section": 3,
                    "title": "العوائق حسب الأهمية",
                    "columns": ["العائق", "الأهمية (%)"],
                    "rows": [["الكلفة", "50"], ["التمويل", "30"], ["القوانين", "20"]],
                    "chart": {"type": "bar", "title": "أهم العوائق"},
                }
            ]
        }
    if "Rewrite this paragraph" in prompt:
        return {"paragraphs": ["فقرة مكتوبة بالعربية الفصحى كلها."]}
    if "more words for it" in prompt:
        _writer.calls += 1  # type: ignore[attr-defined]
        n = _writer.calls  # type: ignore[attr-defined]
        return {
            "paragraphs": [
                f"فقرة جديدة رقم {n} تضيف " + " ".join(f"مثالًا{n}-{i}" for i in range(40))
            ]
        }
    section = prompt.split("This section: “")[1].split("”")[0]
    return {
        "paragraphs": [
            f"**{section}**: نص عن {section} يشرح الواقع والفرص بوضوح وبأمثلة محددة.",
            "هذه جملة مكررة طويلة تظهر في أكثر من قسم من أقسام هذا المستند.",
        ],
        "bullets": ["- نقطة أولى"],
    }


_writer.calls = 0  # type: ignore[attr-defined]


class _Pages:
    """Pages as the words grow: one page per 120 words (a stand-in for LibreOffice)."""

    def available(self) -> bool:
        return True

    def pages(self, state: DocState) -> int:
        words = sum(len(p.split()) for s in state.sections for p in s.paragraphs)
        return 1 + words // 120


def test_a_long_document_is_written_section_by_section(tmp_path: Path) -> None:
    model = ScriptedModel(_writer)
    builder = DocumentBuilder(model, counter=_Pages())  # type: ignore[arg-type]
    request = (
        "اكتب دراسة من 4 صفحات عن الطاقة الشمسية في لبنان "
        "مع رسوم بيانية دائرية وأعمدة بأرقام توضيحية"
    )
    made = builder.long_document(request, tmp_path, "docx", "plain")
    state = builder.state(made.path)
    titles = [s.title for s in state.sections]
    assert titles[0] == "المحتويات" and titles[1] == "1. الملخص التنفيذي"
    assert "جدول 1: القدرة حسب السنة" in titles
    tables = [s for s in state.sections if s.kind == "table"]
    assert tables[0].table.rows == [["2021", "100"], ["2022", "450"], ["2023", "1200"]]  # type: ignore[union-attr]
    assert [c.type for t in tables for c in t.charts] == ["column", "pie", "bar"]  # one added
    assert tables[1].charts[0].title == "الشكل 2: توزيع الحصص"
    assert state.language == "ar" and state.rtl
    assert state.typography.accent  # a long report is designed, even when plain was the last look
    props = {f["prop"] for f in state.formats}
    assert {"page_numbers", "header_text", "page_break_after"} <= props
    text = " ".join(p for s in state.sections for p in s.paragraphs)
    assert "**" not in text and "- نقطة" not in text  # markdown gone
    assert text.count("هذه جملة مكررة طويلة") == 1  # said once
    assert "توضيحية" in state.header.details[1]  # said on the cover, not a last page of its own
    assert (
        state.header.details[0].endswith(" 2026") or state.header.details[0][-4:].isdigit()
    )  # the month
    numbered = [s.title for s in state.sections if s.kind == "text" and s.id.startswith("part-")]
    assert numbered[0].endswith("الملخص التنفيذي") and numbered[-1].endswith("الخاتمة والتوصيات")
    assert _Pages().pages(state) >= 4  # deepened to the pages asked
    assert "4" in made.reply and "رسوم" in made.reply
    asked = " ".join(model.prompts)
    assert "Plan a professional document of 4 pages" in asked


def test_english_words_in_an_arabic_paragraph_are_written_again(tmp_path: Path) -> None:
    def writer(prompt: str) -> Any:
        if "Plan a professional document" in prompt:
            return OUTLINE
        if "table(s) for the sections" in prompt:
            return {"tables": []}
        if "Rewrite this paragraph" in prompt:
            return {"paragraphs": ["فقرة مكتوبة بالعربية الفصحى كلها."]}
        return {"paragraphs": ["الطاقة الشمسية renewable energy مهمة في the future للبلاد."]}

    builder = DocumentBuilder(ScriptedModel(writer), counter=None)
    made = builder.long_document("اكتب تقرير مفصل عن الطاقة الشمسية", tmp_path)
    text = " ".join(p for s in builder.state(made.path).sections for p in s.paragraphs)
    assert "renewable" not in text and "فقرة مكتوبة بالعربية الفصحى كلها." in text


def test_long_and_chart_documents_go_to_the_long_writer() -> None:
    from offline_analyzer.services.file_delivery import FileDelivery

    class _B:
        model = object()

        @staticmethod
        def wants_template(brief: str) -> bool:
            return False

    delivery = FileDelivery.__new__(FileDelivery)
    delivery._builder = _B()  # type: ignore[attr-defined]
    assert delivery._long("اكتب تقرير من 12 صفحة عن السياحة")
    assert delivery._long("make a report about sales with a bar chart")
    assert not delivery._long("اعمل سيرة ذاتية من 4 صفحات")  # a CV stays a CV
    assert not delivery._long("write a short note to my landlord")
    assert json.dumps({"ok": True})


def test_the_summary_comes_first_and_the_conclusion_last() -> None:
    from offline_analyzer.builder.long_doc import _in_order

    titles = ["المقدمة", "الخاتمة", "الملخص التنفيذي", "التحليل", "التوصيات"]
    ordered = [s["title"] for s in _in_order([{"title": t} for t in titles])]
    assert ordered == ["الملخص التنفيذي", "المقدمة", "التحليل", "الخاتمة", "التوصيات"]


def test_every_section_is_told_the_facts_and_its_own_table(tmp_path: Path) -> None:
    """The night run (2026-11-09): 12 million dollars on page 2, 320 million riyals on 3."""
    model = ScriptedModel(_writer)
    builder = DocumentBuilder(model, counter=_Pages())  # type: ignore[arg-type]
    builder.long_document("اكتب دراسة من 4 صفحات عن الطاقة الشمسية", tmp_path, "docx", "plain")
    sections = [p for p in model.prompts if "This section: “" in p]
    assert sections and all("القدرة المركبة 2023: 1200 ميغاواط" in p for p in sections)
    capacity = next(p for p in sections if "This section: “القدرة المركبة”" in p)
    assert "This section has a table" in capacity and "1,200" in capacity


def test_letters_of_another_script_are_taken_out_and_the_summary_is_named() -> None:
    from offline_analyzer.builder.long_doc import _clean, _in_order

    assert _clean("تم توظيف 150 موظفًا 新 في قطاع") == "تم توظيف 150 موظفًا في قطاع"
    ordered = _in_order(
        [{"title": "المقدمة"}, {"title": "المقدمة التنفيذية"}, {"title": "الخاتمة"}]
    )
    assert [s["title"] for s in ordered] == ["الملخص التنفيذي", "المقدمة", "الخاتمة"]


def test_a_cell_is_cut_to_its_number_only_when_it_is_a_number() -> None:
    from offline_analyzer.builder.long_doc import _number

    assert _number("1,200 MW") == "1200"
    assert _number("نحو 450 ميغاواط") == "450"
    assert _number("عقد رقم 91 لمدة سنة") == "عقد رقم 91 لمدة سنة"


def test_a_column_writes_its_thousands_one_way() -> None:
    """The leases report (2026-11-10): «14,500» above «4500» in the rents column."""
    from offline_analyzer.builder.long_doc import _grouped

    rows = [["A", "14,500", "2024"], ["B", "4500", "2025"], ["C", "2750.5", "2026"]]
    assert _grouped(rows) == [
        ["A", "14,500", "2024"],
        ["B", "4,500", "2025"],
        ["C", "2,750.5", "2026"],
    ]
    years = [["A", "2024", "300"], ["B", "2025", "450"]]
    assert _grouped(years) == years  # no five-digit number: years stay as they are


def test_a_manual_is_shaped_as_a_manual_and_a_report_as_a_report() -> None:
    from offline_analyzer.builder.long_doc import _in_order, _shape

    assert "final provisions" in _shape("اكتب دليل سياسات الموارد البشرية لشركة فيها 50 موظف")
    assert "executive summary first" in _shape("اكتب تقرير عن الطاقة الشمسية")
    assert "next steps" in _shape("اعمل خطة عمل لمطعم")
    ordered = _in_order([{"title": "أحكام ختامية"}, {"title": "المقدمة"}, {"title": "الإجازات"}])
    assert ordered[-1]["title"] == "أحكام ختامية"


def test_a_paragraph_cut_off_ends_at_its_last_whole_sentence() -> None:
    from offline_analyzer.builder.long_doc import _whole

    cut = "تتركز المشاريع في الجنوب والبقاع بسبب وفرة الأراضي. يُعتبر هذا التوزيع مؤشرًا إلى الحاجة إلى دعم ح"
    assert _whole(cut) == "تتركز المشاريع في الجنوب والبقاع بسبب وفرة الأراضي."
    assert _whole("• نقطة بلا نقطة في آخرها") == "• نقطة بلا نقطة في آخرها"
    whole = "جملة كاملة تنتهي بنقطة كما يجب أن تنتهي الجمل في التقارير المهنية دائمًا."
    assert _whole(whole) == whole


def test_the_contents_says_the_page_each_section_starts_on(tmp_path: Path) -> None:
    from offline_analyzer.builder.long_doc import _paged_contents

    class _Paged(_Pages):
        def heading_pages(self, state: DocState, ids: list[str]) -> dict[str, int]:
            return {section_id: n + 2 for n, section_id in enumerate(ids)}

    model = ScriptedModel(_writer)
    builder = DocumentBuilder(model, counter=_Paged())  # type: ignore[arg-type]
    made = builder.long_document(
        "اكتب دراسة من 4 صفحات عن الطاقة الشمسية", tmp_path, "docx", "plain"
    )
    contents = builder.state(made.path).sections[0]
    assert contents.paragraphs[0] == "1. الملخص التنفيذي\t2"
    assert all("\t" in line for line in contents.paragraphs)
    state = builder.state(made.path)
    _paged_contents(state, _Pages())  # type: ignore[arg-type]  # a counter that cannot tell
    assert state.sections[0].paragraphs == contents.paragraphs


def test_empty_openers_are_taken_out() -> None:
    from offline_analyzer.builder.long_doc import _clean

    assert (
        _clean(
            "ارتفعت المبيعات 24%. بالإضافة إلى ذلك، افتتحت الشركة فرعًا. ومن ناحية أخرى، تراجعت الكلفة."
        )
        == "ارتفعت المبيعات 24%. افتتحت الشركة فرعًا. تراجعت الكلفة."
    )
    assert _clean("Sales rose. In addition, revenue grew.") == "Sales rose. Revenue grew."


def test_a_point_said_before_is_not_said_again() -> None:
    from offline_analyzer.builder.long_doc import _repeated_points

    state = DocState.model_validate(
        {
            "sections": [
                {"id": "part-1", "title": "1", "kind": "text", "paragraphs": [
                    "في عام 2006 تضرر أكثر من 150 ألف منزل في لبنان ونزح مليون شخص.",
                    "• تضرر أكثر من 150 ألف منزل في لبنان.",
                    "• أُرسلت بعثة مراقبة من 15 دولة.",
                ]},
                {"id": "part-2", "title": "2", "kind": "text", "paragraphs": [
                    "• تضرّر أكثر من 150 ألف منزل.",
                    "• تضرر أكثر من 200 ألف منزل في لبنان.",
                ]},
            ]
        }
    )  # fmt: skip
    assert _repeated_points(state) == 2
    assert state.sections[0].paragraphs[1] == "• أُرسلت بعثة مراقبة من 15 دولة."
    assert state.sections[1].paragraphs == ["• تضرر أكثر من 200 ألف منزل في لبنان."]  # a new figure


def test_a_sub_heading_used_again_is_left_out() -> None:
    from offline_analyzer.builder.long_doc import _repeated_headings

    state = DocState.model_validate(
        {
            "sections": [
                {"id": "part-1", "title": "1", "kind": "text", "paragraphs": ["**الاستثمار في البحث**", "نص أول."]},
                {"id": "part-2", "title": "2", "kind": "text", "paragraphs": ["**الاستثمار في البحث**", "نص ثانٍ."]},
            ]
        }
    )  # fmt: skip
    assert _repeated_headings(state) == 1
    assert state.sections[1].paragraphs == ["نص ثانٍ."]


def test_arabic_bold_is_drawn_and_a_sub_heading_stays_with_its_text(tmp_path: Path) -> None:
    """Night run (2026-11-09): **sub-headings** came out plain in Arabic -- Word and
    LibreOffice draw Arabic bold by w:bCs."""
    import zipfile

    from offline_analyzer.builder.long_doc import _split_points

    model = ScriptedModel(_writer)
    builder = DocumentBuilder(model, counter=_Pages())  # type: ignore[arg-type]
    made = builder.long_document(
        "اكتب دراسة من 4 صفحات عن الطاقة الشمسية", tmp_path, "docx", "plain"
    )
    xml = zipfile.ZipFile(made.path).read("word/document.xml").decode()
    assert "<w:bCs/>" in xml and "<w:keepNext/>" in xml
    assert _split_points(["تضمن التدريب تطوير المهارات. - بلغت المبيعات 80 مليون دولار."]) == [
        "تضمن التدريب تطوير المهارات.",
        "بلغت المبيعات 80 مليون دولار.",
    ]
    assert _split_points(["العمل من 2018 - 2021 في بيروت"]) == ["العمل من 2018 - 2021 في بيروت"]


def test_filler_is_taken_out_and_a_dense_paragraph_said_directly() -> None:
    from offline_analyzer.builder.long_doc import LongWriter, Written, _clean, _reviewed

    assert (
        _clean(
            "تضمن الشركة توازنًا بين المرونة والانضباط، مما يسهم في تعزيز ثقافة العمل. ويعمل الموظفون 40 ساعة."
        )
        == "تضمن الشركة توازنًا بين المرونة والانضباط. ويعمل الموظفون 40 ساعة."
    )

    def direct(prompt: str) -> Any:
        return {"paragraphs": ["يعمل الموظفون 40 ساعة أسبوعيًا وتُدفع الساعات الإضافية بزيادة 25%."]}

    from offline_analyzer.builder.model import BuilderModel

    writer = LongWriter(BuilderModel(ScriptedModel(direct)), None)  # type: ignore[arg-type]
    state = DocState.model_validate(
        {"sections": [{"id": "part-1", "title": "1", "kind": "text", "paragraphs": [
            "تُعتبر ساعات العمل 40 ساعة أسبوعيًا، وتُساهم الساعات الإضافية بزيادة 25% في تحفيز الموظفين."
        ]}]}
    )  # fmt: skip
    _reviewed(state, Written(state=state), True, set(), writer)
    assert state.sections[0].paragraphs == [
        "يعمل الموظفون 40 ساعة أسبوعيًا وتُدفع الساعات الإضافية بزيادة 25%."
    ]


def test_a_sub_heading_with_nothing_under_it_is_left_out() -> None:
    from offline_analyzer.builder.long_doc import _bare_headings

    state = DocState.model_validate(
        {"sections": [{"id": "part-1", "title": "1", "kind": "text", "paragraphs": [
            "**الاستراتيجية التسويقية**", "**الاستراتيجية التسويقية**", "**القنوات**", "نص.",
            "**الأخيرة**",
        ]}]}
    )  # fmt: skip
    _bare_headings(state)
    assert state.sections[0].paragraphs == ["**القنوات**", "نص."]


def test_a_manual_has_no_charts_unless_asked(tmp_path: Path) -> None:
    model = ScriptedModel(_writer)
    builder = DocumentBuilder(model, counter=_Pages())  # type: ignore[arg-type]
    made = builder.long_document("اكتب دليل سياسات من 4 صفحات لشركة", tmp_path, "docx", "plain")
    state = builder.state(made.path)
    assert [s for s in state.sections if s.kind == "table"]
    assert not [c for s in state.sections for c in s.charts]


def test_a_report_without_a_summary_is_given_one(tmp_path: Path) -> None:
    """Night run (2026-11-09): the Lebanon-Israel report began with «المقدمة»."""
    import copy

    no_summary = copy.deepcopy(OUTLINE)
    no_summary["sections"] = [s for s in no_summary["sections"] if s["title"] != "الملخص التنفيذي"]
    no_summary["sections"].insert(0, {"title": "المقدمة", "purpose": "مدخل", "words": 150})

    def writer(prompt: str) -> Any:
        return no_summary if "Plan a professional document" in prompt else _writer(prompt)

    builder = DocumentBuilder(ScriptedModel(writer), counter=_Pages())  # type: ignore[arg-type]
    made = builder.long_document(
        "اكتب تقرير من 6 صفحات عن الطاقة الشمسية", tmp_path, "docx", "plain"
    )
    titles = [s.title for s in builder.state(made.path).sections if s.id.startswith("part-")]
    assert titles[0] == "1. الملخص التنفيذي" and titles[1] == "2. المقدمة"


LEASES = (
    "[lease_ar]\nعقد إيجار — رقم 91. مدة الإيجار ستة أشهر تبدأ في الأول من أيلول 2024. الأجرة 3200 دولار في الشهر.\n\n"
    "[lease_en]\nLEASE AGREEMENT — Contract No. 77. Twelve months from 1 March 2024. The rent is 4500 USD per month. Sixty days of notice."
)


def test_a_table_from_the_sources_keeps_only_their_figures() -> None:
    """Night run (2026-11-09): rents «بالدينار» 300/320 and a «lease_ar_2» that does not
    exist, in a report on the library's leases (3200 and 4500 US dollars)."""
    from offline_analyzer.builder.long_doc import _grounded_tables

    plan = {
        "sections": [
            {
                "title": "a",
                "table": {
                    "rows": [["lease_ar", "300"], ["lease_en", "320"], ["lease_ar_2", "330"]]
                },
            },
            {
                "title": "b",
                "table": {
                    "rows": [
                        ["lease_ar", "3,200", "6"],
                        ["lease_en", "4500", "12"],
                        ["lease_ar_2", "3200", "6"],
                    ]
                },
            },
        ]
    }
    assert _grounded_tables(plan, LEASES) == 1
    assert plan["sections"][0]["table"] is None
    assert plan["sections"][1]["table"]["rows"] == [
        ["lease_ar", "3,200", "6"],
        ["lease_en", "4500", "12"],
    ]


def test_a_sentence_with_a_figure_the_sources_do_not_give_is_taken_out() -> None:
    from offline_analyzer.builder.long_doc import _ungrounded_sentences

    state = DocState.model_validate(
        {"sections": [{"id": "part-1", "title": "1", "kind": "text", "paragraphs": [
            "تبلغ الأجرة في عقد lease_ar 3200 دولار شهريًا. وتبلغ قيمة الإيجار 300 دينار.",
            "مدة العقد ستة أشهر تبدأ في أيلول 2024، ومدة الإشعار ستون يومًا في العقد الإنجليزي.",
        ]}]}
    )  # fmt: skip
    assert _ungrounded_sentences(state, LEASES) == 1
    assert state.sections[0].paragraphs[0] == "تبلغ الأجرة في عقد lease_ar 3200 دولار شهريًا."
    assert len(state.sections[0].paragraphs) == 2


def test_a_table_of_different_measures_gets_no_chart() -> None:
    """Night run A1 (2026-11-09): bars of «عدد المنازل 5000» beside «التوفير لكل منزل 150»."""
    from offline_analyzer.builder.long_doc import _one_measure

    assert not _one_measure(
        [["عدد المنازل", "5000"], ["التوفير السنوي لكل منزل", "150"], ["الإجمالي السنوي", "750000"]]
    )
    assert _one_measure([["القطاع الخاص", "45"], ["الحكومة", "75"], ["مصادر دولية", "30"]])
    assert not _one_measure([["أ", "2"], ["ب", "900"]])  # a hundredfold apart


def test_large_figures_are_written_with_thousands_and_still_charted(tmp_path: Path) -> None:
    """Night run (2026-11-09): «4800000» in the annual report's table."""
    import copy

    from offline_analyzer.builder.long_doc import _number

    assert _number("4800000") == "4,800,000" and _number("2024") == "2024"
    big = copy.deepcopy(OUTLINE)
    big["sections"][1]["table"]["rows"] = [
        ["2021", "4800000"],
        ["2022", "2400000"],
        ["2023", "1440000"],
    ]

    def writer(prompt: str) -> Any:
        return big if "Plan a professional document" in prompt else _writer(prompt)

    builder = DocumentBuilder(ScriptedModel(writer), counter=_Pages())  # type: ignore[arg-type]
    made = builder.long_document(
        "اكتب دراسة من 4 صفحات مع رسوم بيانية بأرقام توضيحية", tmp_path, "docx", "plain"
    )
    table = next(s for s in builder.state(made.path).sections if s.kind == "table")
    assert table.table.rows[0] == ["2021", "4,800,000"] and table.charts  # type: ignore[union-attr]


def test_a_manual_ends_with_its_final_provisions(tmp_path: Path) -> None:
    """Night run (2026-11-09): an HR manual's last section was «13. الأخير»."""
    builder = DocumentBuilder(ScriptedModel(_writer), counter=_Pages())  # type: ignore[arg-type]
    made = builder.long_document("اكتب دليل سياسات من 4 صفحات لشركة", tmp_path, "docx", "plain")
    titles = [s.title for s in builder.state(made.path).sections if s.id.startswith("part-")]
    assert titles[-1].endswith("أحكام ختامية")


def test_tables_are_asked_one_at_a_time_when_the_batch_gives_none(tmp_path: Path) -> None:
    """4-hard H4 (2026-11-09): a study with charts asked came out with no table at all."""
    import copy

    bare = copy.deepcopy(OUTLINE)
    for section in bare["sections"]:
        section["table"] = None
    bare["sections"].insert(4, {"title": "التحليل الاقتصادي", "purpose": "أرقام", "words": 150})

    def writer(prompt: str) -> Any:
        if "Plan a professional document" in prompt:
            return bare
        if "table(s) for the sections" in prompt:
            return {"tables": []}
        if "Give ONE table" in prompt:
            return {
                "title": "الكلفة",
                "columns": ["البند", "الكلفة (دولار)"],
                "rows": [["الألواح", "500"], ["البطاريات", "800"], ["التركيب", "300"]],
                "chart": {"type": "bar", "title": "الكلفة"},
            }
        return _writer(prompt)

    builder = DocumentBuilder(ScriptedModel(writer), counter=_Pages())  # type: ignore[arg-type]
    made = builder.long_document(
        "اكتب دراسة من 4 صفحات مع رسوم بيانية بأرقام تقديرية", tmp_path, "docx", "plain"
    )
    state = builder.state(made.path)
    assert len([s for s in state.sections if s.kind == "table"]) == 3
    assert all(s.charts for s in state.sections if s.kind == "table")


def test_two_sources_with_the_same_text_are_said_to_be_one() -> None:
    """4-hard H6 (2026-11-09): lease_copy (word for word lease_ar) counted as a 4th contract."""
    from offline_analyzer.builder.long_doc import _same_sources

    lease = "عقد إيجار رقم 91. الأجرة 3200 دولار في الشهر لمدة ستة أشهر تبدأ في أيلول 2024."
    said = _same_sources(
        f"[lease_ar]\n{lease}\n\n[lease_en]\nLEASE No. 77, 4500 USD a month for twelve months.\n\n[lease_copy]\n{lease}"
    )
    assert said == [
        "«lease_copy» is an exact copy of «lease_ar» -- the same document under two names, not another one; say so, and count it once."
    ]


def test_a_thin_outline_is_asked_for_again(tmp_path: Path) -> None:
    """5-after D1 (2026-11-09): "the outline came back too thin" with many documents' notes."""
    calls = {"outline": 0}

    def writer(prompt: str) -> Any:
        if "Plan a professional document" in prompt:
            calls["outline"] += 1
            return (
                {"title": "x", "sections": [{"title": "a", "purpose": "b", "words": 100}]}
                if calls["outline"] == 1
                else OUTLINE
            )
        return _writer(prompt)

    builder = DocumentBuilder(ScriptedModel(writer), counter=_Pages())  # type: ignore[arg-type]
    made = builder.long_document(
        "اكتب دراسة من 4 صفحات عن الطاقة الشمسية", tmp_path, "docx", "plain"
    )
    assert calls["outline"] == 2 and made.path is not None


def test_a_table_of_placeholders_is_no_table() -> None:
    """Ali's leases report (2026-11-10): two tables with «value» in every cell."""
    from offline_analyzer.builder.long_doc import _placeholders

    assert _placeholders([["عقد 77", "value"], ["عقد 78", "value"]])
    assert _placeholders([["A", "…"], ["B", "[الرقم]"]])
    assert not _placeholders([["عقد 77", "4500"], ["عقد 78", "2750"]])


def test_a_country_nobody_named_is_taken_out() -> None:
    """«عقود الإيجار في لبنان» for leases that name no country, from a request in
    Lebanese (2026-11-10)."""
    from offline_analyzer.builder import library
    from offline_analyzer.builder.long_doc import _unasked_places

    def report() -> Any:
        state = library.load("report")
        state.name = state.header.title = "عقود الإيجار في لبنان: تحليل وبيانات"
        text = next(s for s in state.sections if s.kind == "text")
        text.paragraphs = [
            "تشهد السوق اللبنانية طلبًا متزايدًا. تبلغ أجرة العقد 77 نحو 4500 دولار. "
            "ويعاني لبنان من أزمة سكن."
        ]
        return state, text

    state, text = report()
    assert _unasked_places(state, "اعمل لي تقرير عن عقود الإيجار بمكتبتي\n[lease_en] ...") > 0
    assert state.header.title == "عقود الإيجار: تحليل وبيانات" and "لبنان" not in state.name
    assert text.paragraphs == ["تشهد السوق طلبًا متزايدًا. تبلغ أجرة العقد 77 نحو 4500 دولار."]
    state, text = report()
    assert _unasked_places(state, "مقترح لمخيم صيفي بجبيل") == 0  # Jbeil is in Lebanon
    assert "لبنان" in state.header.title
