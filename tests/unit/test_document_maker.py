"""A document written from a brief: the format and language read from the request, the
model held to a schema, its reply repaired, numbers it made up listed."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import pytest

from offline_analyzer.services.document_maker import (
    DocumentMaker,
    format_of,
    invented_numbers,
    is_arabic,
    schema,
)

BRIEF = (
    "Make a 6-slide deck for Cedar Logistics, from Maya Haddad (COO), March 2026. "
    "Notes: 2025 revenue $14.2M (+22%); Beirut 6.0, North 1.9 ($M)."
)
DECK = {
    "kind": "deck",
    "theme": "ocean",
    "organization": "Cedar Logistics",
    "author": "Maya Haddad, COO",
    "date": "March 2026",
    "title": "Revenue up 22%",
    "subtitle": "Board update",
    "slides": [
        {"layout": "kpis", "title": "2025", "kpis": [{"value": "$14.2M", "label": "Revenue"}]},
        {
            "layout": "chart",
            "title": "Beirut leads",
            "chart": {
                "type": "column",
                "categories": ["Beirut", "North"],
                "series": [{"name": "2025", "values": [6.0, 1.9, 99]}],
                "unit": "$M",
            },
            "note": "Beirut is 76% of the total",
        },
    ],
}


class _Model:
    name = "scripted"

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages: Sequence[dict[str, str]], **options: Any) -> str:
        self.calls.append({"prompt": messages[-1]["content"], **options})
        return self.replies.pop(0)

    def complete(self, prompt: str, **options: Any) -> str:
        return self.chat([{"role": "user", "content": prompt}], **options)

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


@pytest.mark.parametrize(
    ("brief", "expected"),
    [
        ("Make a 12-slide board presentation about the plan", "pptx"),
        ("I need a PowerPoint for the kickoff", "pptx"),
        ("A one-page PDF fact sheet for donors", "pdf"),
        ("Write a memo to all supervisors", "docx"),
        ("Draft the quarterly report as a Word document", "docx"),
        ("بدي عرض تقديمي عن المشروع", "pptx"),
    ],
)
def test_the_format_is_read_from_the_request(brief: str, expected: str) -> None:
    assert format_of(brief) == expected


def test_arabic_requests_are_told_apart() -> None:
    assert is_arabic("اكتب تقريراً عن المدارس 2025")
    assert not is_arabic("Write a report about the 2025 schools programme")


def test_a_deck_is_made_repaired_and_its_made_up_numbers_listed() -> None:
    model = _Model(json.dumps(DECK))
    made = DocumentMaker(model, polish=False).make(BRIEF)  # type: ignore[arg-type]
    spec = made.spec
    assert spec.format == "pptx" and spec.kind == "deck" and spec.language == "en"
    assert spec.organization == "Cedar Logistics"
    chart = spec.charts()[0]
    assert chart.series[0].values == [6.0, 1.9]  # the extra value cut to the categories
    assert "76" in made.invented and "14.2" not in made.invented
    call = model.calls[0]
    assert BRIEF in call["prompt"] and "about 6 slides" in call["prompt"]
    assert "Bluewave Swim School" in call["prompt"]  # the deck example, not the report one
    assert call["json_schema"]["properties"]["slides"]["items"]["required"] == ["layout", "title"]


def test_a_reply_that_is_not_json_is_asked_for_again_then_given_up() -> None:
    model = _Model("not json", json.dumps(DECK))
    made = DocumentMaker(model, polish=False).make(BRIEF)  # type: ignore[arg-type]
    assert made.attempts == 2
    with pytest.raises(ValueError, match="could not be read"):
        DocumentMaker(_Model("no", "still no")).make(BRIEF)  # type: ignore[arg-type]


def test_a_word_document_gets_blocks_and_no_slides() -> None:
    reply = {**DECK, "kind": "memo", "blocks": [{"type": "paragraph", "text": "Hello"}]}
    model = _Model(json.dumps(reply))
    made = DocumentMaker(model).make("Write a memo to the supervisors about overtime")  # type: ignore[arg-type]
    assert made.spec.format == "docx" and made.spec.slides == []
    assert made.spec.kind == "memo" and len(made.spec.blocks) == 1
    assert made.skill == "memo"
    prompt = model.calls[0]["prompt"]
    assert "Riverbend Bakery" in prompt and "Bluewave" not in prompt  # the memo's example
    assert "per agenda item" not in prompt  # that kind's rules alone, not the minutes'


def test_the_schema_requires_the_cover_fields() -> None:
    deck, doc = schema(deck=True), schema(deck=False)
    for key in ("organization", "author", "date", "title", "subtitle"):
        assert key in deck["required"] and key in doc["required"]
    assert "slides" in deck["properties"] and "blocks" not in deck["properties"]
    assert "blocks" in doc["properties"] and "slides" not in doc["properties"]


def test_small_counts_and_numbers_in_the_brief_are_not_called_invented() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec

    spec = DocumentSpec(title="3 steps to $14.20M and 1,200 trucks in 2026 with 77 more")
    assert invented_numbers(spec, "revenue $14.2M, 1200 trucks, year 2026") == ["77"]


def test_a_reports_tables_are_charted_when_it_has_too_few_charts() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec, Table
    from offline_analyzer.services.document_maker import chart_from_table, charted

    crops = Table(
        columns=["Crop", "Tonnes", "Revenue"],
        rows=[
            ["Grapes", "1,180", "$1.18M"],
            ["Greenhouse vegetables", "860", "$1.08M"],
            ["Potatoes", "1,720", "$0.72M"],
            ["Total", "3,760", "$2.98M"],
        ],
        total_row=True,
    )
    quarters = Table(
        columns=["Quarter", "Farms", "Target"],
        rows=[
            ["Q1 2025", "140", "150"],
            ["Q2 2025", "168", "175"],
            ["Q3 2025", "190", "200"],
            ["Q4 2025", "212", "225"],
        ],
    )
    shares = Table(
        columns=["Service", "Share"],
        rows=[["Parcels", "40%"], ["Retail", "35%"], ["Cold chain", "25%"]],
    )
    chart = chart_from_table(crops)
    assert chart is not None and chart.type == "bar"  # long names: bars
    assert chart.categories == ["Grapes", "Greenhouse vegetables", "Potatoes"]  # no total
    assert chart.series[0].values == [1180, 860, 1720]
    line = chart_from_table(quarters)
    assert line is not None and line.type == "line" and len(line.series) == 2
    pie = chart_from_table(shares)
    assert pie is not None and pie.type == "doughnut" and pie.unit == "%"
    assert chart_from_table(Table(columns=["A", "B"], rows=[["x", "y"], ["z", "w"]])) is None

    report = DocumentSpec(
        format="docx",
        kind="report",
        title="R",
        blocks=[
            Block(type="table", table=crops, caption="Sales by crop"),
            Block(type="table", table=quarters),
        ],
    )
    kinds = [b.type for b in charted(report).blocks]
    assert kinds == ["table", "chart", "table", "chart"]
    invoice = report.model_copy(update={"kind": "invoice"})
    assert [b.type for b in charted(invoice).blocks] == ["table", "table"]


def test_the_editors_pass_states_each_slides_point_without_new_numbers() -> None:
    polish = {
        "slides": [
            {
                "n": 1,
                "current": "2025",
                "title": "Revenue reached $14.2M, up 22%",
                "note": "A record year.",
            },  # counted from 1, as models do
            {
                "n": 1,
                "current": "Beirut leads",
                "title": "Beirut is 99% of everything",
                "note": "Beirut leads the North.",
            },
        ]
    }
    model = _Model(json.dumps(DECK), json.dumps({"charts": []}), json.dumps(polish))
    spec = DocumentMaker(model).make(BRIEF).spec  # type: ignore[arg-type]
    assert spec.slides[0].title == "Revenue reached $14.2M, up 22%"
    assert spec.slides[0].note == "A record year."
    assert spec.slides[1].title == "Beirut leads"  # 99 is not in the brief: kept as it was
    assert spec.slides[1].note == "Beirut is 76% of the total"  # a note is never replaced
    assert "slide 1: Beirut leads" in model.calls[1]["prompt"]  # the charts pass came first
    assert "2025: Beirut $6M, North $1.9M" in model.calls[2]["prompt"]


def test_a_deck_survives_an_editors_pass_that_fails() -> None:
    model = _Model(json.dumps(DECK))  # nothing scripted for the second call
    spec = DocumentMaker(model).make(BRIEF).spec  # type: ignore[arg-type]
    assert spec.slides[1].title == "Beirut leads"


def test_section_dividers_stay_only_where_they_divide_something() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec, Slide
    from offline_analyzer.services.document_maker import tidied

    def deck(*layouts: str) -> DocumentSpec:
        return DocumentSpec(
            format="pptx",
            slides=[
                Slide(layout=x, title=f"{x} {n}", bullets=["x"]) for n, x in enumerate(layouts)
            ],  # type: ignore[arg-type]
        )

    lone = deck("bullets", "section", "bullets")
    many = deck("section", "chart", "section", "bullets", "section", "kpis", "closing")
    two = deck("section", "chart", "kpis", "table", "section", "bullets", "chart", "timeline")
    assert [s.layout for s in tidied(lone).slides] == ["bullets", "bullets"]
    assert [s.layout for s in tidied(many).slides] == ["chart", "bullets", "kpis", "closing"]
    assert len(tidied(two).slides) == 8  # each divider has three slides behind it


def test_a_report_without_charts_gets_the_charts_its_notes_call_for() -> None:
    report = {
        **DECK,
        "kind": "report",
        "blocks": [
            {"type": "heading", "text": "Executive summary"},
            {"type": "paragraph", "text": "Revenue was $14.2M."},
            {"type": "heading", "text": "Results by region"},
            {"type": "paragraph", "text": "Beirut led."},
            {"type": "heading", "text": "Outlook"},
            {"type": "paragraph", "text": "More hubs."},
        ],
    }
    charts = {
        "charts": [
            {
                "after": "Results by region",
                "caption": "Revenue by region, 2025",
                "chart": {
                    "type": "column",
                    "categories": ["Beirut", "North"],
                    "series": [{"name": "2025", "values": [6.0, 1.9]}],
                    "unit": "$M",
                },
            },
            {
                "after": "Outlook",
                "caption": "Made up",
                "chart": {
                    "type": "column",
                    "categories": ["A", "B"],
                    "series": [{"name": "x", "values": [42, 77]}],
                },
            },
        ]
    }
    model = _Model(json.dumps(report), json.dumps(charts))
    brief = (
        "Write a Word report for Cedar Logistics, from Maya Haddad (COO), March 2026. "
        "Notes: 2025 revenue $14.2M (+22%); Beirut 6.0, North 1.9 ($M)."
    )
    spec = DocumentMaker(model).make(brief).spec  # type: ignore[arg-type]
    kinds = [b.type for b in spec.blocks]
    assert kinds == [
        "heading",
        "paragraph",
        "heading",
        "paragraph",
        "chart",
        "heading",
        "paragraph",
    ]
    placed = spec.blocks[4]
    assert placed.caption == "Revenue by region, 2025" and placed.chart is not None
    assert "Results by region" in model.calls[1]["prompt"]  # the sections were shown


def test_an_invoice_without_its_lines_gets_them_from_a_second_call() -> None:
    invoice = {
        **DECK,
        "kind": "invoice",
        "blocks": [
            {"type": "key_values", "pairs": [{"label": "Invoice no.", "value": "A-1"}]},
            {"type": "callout", "title": "Payment terms", "text": "30 days"},
        ],
    }
    lines = {
        "caption": "Line items",
        "table": {
            "columns": ["Description", "Qty", "Unit price", "Amount"],
            "rows": [["Box trucks", "6", "$98,500", "$591,000"], ["Total", "", "", "$591,000"]],
            "total_row": True,
        },
    }
    model = _Model(json.dumps(invoice), json.dumps(lines))
    brief = (
        "Make a one-page PDF invoice to Cedar Logistics. Notes: 6 box trucks at $98,500 = "
        "$591,000, due in 30 days."
    )
    spec = DocumentMaker(model).make(brief).spec  # type: ignore[arg-type]
    assert [b.type for b in spec.blocks] == ["key_values", "table", "callout"]
    assert spec.blocks[1].table is not None and spec.blocks[1].table.total_row
    assert "line items" in model.calls[1]["prompt"]


def test_figures_worked_out_exactly_from_the_brief_are_not_made_up() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec

    brief = "revenue $M 2024 -> 2025: Beirut 5.1 -> 6.0, North 1.4 -> 1.9; total 14.2"
    spec = DocumentSpec(title="Beirut +17.6%, North +35.7%, North is 13.4%; 77.7 and 16")
    assert invented_numbers(spec, brief) == ["77.7", "16"]


def test_what_the_notes_say_and_the_document_left_out_is_put_back() -> None:
    from offline_analyzer.services.document_maker import missing_lines

    brief = (
        "Write a Word letter for Cedar Logistics, from Maya Haddad (COO), March 2026.\n"
        "Notes:\n"
        "- revenue $14.2M, up 22%\n"
        "- Tripoli hub opens July 2026; lease $95,000 a year\n"
        "- 64 new hires, led by Rana Itani\n"
        "- 38 trucks, 12 more ordered for $1.63M\n"
    )
    report = {
        **DECK,
        "kind": "letter",
        "blocks": [
            {"type": "heading", "text": "Summary"},
            {"type": "paragraph", "text": "Revenue was $14.2M, up 22%."},
            {"type": "heading", "text": "Next year"},
            {"type": "paragraph", "text": "More hubs."},
        ],
    }
    gaps = {
        "additions": [
            {
                "where": "Next year",
                "text": "The Tripoli hub opens in July 2026 (lease $95,000 a year).",
            },
            {"where": "Next year", "text": "Rana Itani leads the 64 new hires."},
            {"where": "Summary", "text": "We will spend $9.9M on everything."},  # not in the notes
        ]
    }
    from offline_analyzer.authoring.spec import DocumentSpec

    spec = DocumentSpec.model_validate({**report, "format": "docx"})
    assert len(missing_lines(spec, brief)) == 3  # hub, hires, trucks; revenue is shown
    model = _Model(json.dumps(report), json.dumps(gaps))
    made = DocumentMaker(model).make(brief).spec  # type: ignore[arg-type]
    texts = [b.text for b in made.blocks]
    assert texts[-2:] == [  # one paragraph per section
        "More hubs.",
        "The Tripoli hub opens in July 2026 (lease $95,000 a year). "
        "Rana Itani leads the 64 new hires.",
    ]
    assert not any("9.9M" in t for t in texts)
    assert "Tripoli hub opens July 2026" in model.calls[1]["prompt"]


def test_a_deck_with_few_charts_gets_a_chart_slide_for_a_series_in_its_notes() -> None:
    charts = {
        "charts": [
            {
                "after": "slide 0: 2025",
                "caption": "Revenue reached $14.2M",
                "chart": {
                    "type": "column",
                    "categories": ["2024", "2025"],
                    "series": [{"name": "Revenue", "values": [11.6, 14.2]}],
                },
            }
        ]
    }
    brief = BRIEF + " 2024 revenue $11.6M."
    model = _Model(json.dumps(DECK), json.dumps(charts), json.dumps({"slides": []}))
    spec = DocumentMaker(model).make(brief).spec  # type: ignore[arg-type]
    assert [s.layout for s in spec.slides] == ["kpis", "chart", "chart"]
    added = spec.slides[1]
    assert added.title == "Revenue reached $14.2M" and added.chart is not None


def test_a_title_meant_for_another_slide_is_not_taken() -> None:
    shifted = {
        "slides": [  # the second slide's point, answered for the first
            {"n": 0, "current": "2025", "title": "Beirut made $6.0M, the North $1.9M", "note": ""},
        ]
    }
    model = _Model(json.dumps(DECK), json.dumps({"charts": []}), json.dumps(shifted))
    spec = DocumentMaker(model).make(BRIEF).spec  # type: ignore[arg-type]
    assert spec.slides[0].title == "2025"


def test_the_deck_opens_on_its_agenda_and_cards_show_no_empty_change() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec, Kpi, Slide, repaired
    from offline_analyzer.services.document_maker import tidied

    deck = DocumentSpec(
        format="pptx",
        slides=[
            Slide(
                layout="kpis",
                title="2025",
                kpis=[
                    Kpi(value="38", label="Trucks", change="+0"),
                    Kpi(value="$41", label="Cost", change="-6%"),
                    Kpi(value="$143.20", label="Revenue per member", change="+"),
                    Kpi(value="12", label="Audits", change="New measure"),
                ],
            ),
            Slide(layout="agenda", title="Agenda", bullets=["a", "b"]),
            Slide(layout="bullets", title="More", bullets=["c"]),
        ],
    )
    tidy = repaired(tidied(deck))
    assert [s.layout for s in tidy.slides] == ["agenda", "kpis", "bullets"]
    assert [k.change for k in tidy.slides[1].kpis] == ["", "-6%", "", "New measure"]


def test_the_recommended_option_is_found_by_its_heading() -> None:
    reply = {
        **DECK,
        "slides": [
            {
                "layout": "comparison",
                "title": "Three options",
                "columns": [
                    {"heading": "Bigger Dora hub", "bullets": ["$2.1M"]},
                    {"heading": "Three regional hubs", "bullets": ["$4.6M"]},
                    {"heading": "Partner warehouses", "bullets": ["$0.9M"]},
                ],
                "recommended": "Three regional hubs",
            }
        ],
    }
    model = _Model(json.dumps(reply))
    spec = DocumentMaker(model, polish=False).make(BRIEF).spec  # type: ignore[arg-type]
    assert spec.slides[0].recommended == 1


def test_a_callout_left_with_only_its_title_gets_its_text() -> None:
    memo = {
        **DECK,
        "kind": "memo",
        "blocks": [
            {"type": "paragraph", "text": "Overtime is up."},
            {"type": "callout", "title": "Decision for supervisors"},
        ],
    }
    texts = {"callouts": [{"n": 0, "text": "Shift plans go to Karim by Thursday."}]}
    model = _Model(json.dumps(memo), json.dumps(texts))
    spec = DocumentMaker(model).make("Write a memo to the supervisors about overtime").spec  # type: ignore[arg-type]
    callout = spec.blocks[1]
    assert (callout.title, callout.text) == (
        "Decision for supervisors",
        "Shift plans go to Karim by Thursday.",
    )
    assert "0. Decision for supervisors" in model.calls[1]["prompt"]


def test_a_chart_or_card_with_made_up_figures_is_not_kept() -> None:
    from offline_analyzer.authoring.spec import Chart, DocumentSpec, Kpi, Series, Slide
    from offline_analyzer.services.document_maker import without_invented

    brief = "gyms ~35% full 10:00-16:00; revenue $0.55M 2026, $1.7M 2027; 12 gyms in the beta"
    deck = DocumentSpec(
        format="pptx",
        slides=[
            Slide(
                layout="chart",
                title="Utilisation",
                chart=Chart(
                    categories=["10-12", "12-14", "14-16"],
                    series=[Series(name="Full", values=[65, 58, 35])],
                    unit="%",
                ),
            ),
            Slide(
                layout="kpis",
                title="Revenue",
                kpis=[
                    Kpi(value="$0.55M", label="2026", change="from 12 gyms"),
                    Kpi(value="$1.7M", label="2027", change="from 60 gyms"),
                    Kpi(value="$9.9M", label="2029"),
                ],
            ),
        ],
    )
    kept = without_invented(deck, brief).slides
    assert [s.layout for s in kept] == ["kpis"]
    assert [(k.value, k.change) for k in kept[0].kpis] == [
        ("$0.55M", "from 12 gyms"),
        ("$1.7M", ""),
    ]


def test_sentences_about_the_document_itself_are_not_added() -> None:
    from offline_analyzer.services.document_maker import _prose

    assert _prose("The Tripoli hub opens in July 2026.")
    assert not _prose("The 2024 revenue of $11.6M is missing from the document.")
    assert not _prose(
        "Approve the annual report, authored by Nadim Saliba, with an executive summary."
    )
    assert not _prose("dates: Apr 2026 leases + truck order -> Jul 2026 Tripoli")
    assert not _prose("The cost overview should include that the VAT rate is 11%.")
    assert not _prose("Payment options should note that one option splits the cost.")
    assert _prose("Members should book classes a day ahead.")


def test_an_invoices_totals_from_the_brief_end_its_line_items() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec, Table
    from offline_analyzer.services.document_maker import with_totals

    brief = (
        "lines: portal licence $95,000; integration $41,000; training $12,000. "
        "Subtotal $148,000, VAT 11% $16,280, total $164,280"
    )
    lines = Table(
        columns=["Description", "Qty", "Unit price", "Amount"],
        rows=[
            ["Portal licence", "1", "$95,000", "$95,000"],
            ["Integration", "1", "$41,000", "$41,000"],
            ["Training", "1", "$12,000", "$12,000"],
        ],
    )
    invoice = DocumentSpec(format="pdf", kind="invoice", blocks=[Block(type="table", table=lines)])
    table = with_totals(invoice, brief).blocks[0].table
    assert table is not None
    assert table.rows[-3:] == [
        ["Subtotal", "", "", "$148,000"],
        ["VAT 11%", "", "", "$16,280"],
        ["Total", "", "", "$164,280"],
    ]
    assert table.total_row
    report = invoice.model_copy(update={"kind": "report"})
    assert with_totals(report, brief).blocks[0].table == lines


def test_a_cover_name_the_brief_never_gives_is_cleared() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec
    from offline_analyzer.services.document_maker import without_invented

    brief = (
        "Board report, from me, Rania Saade (rania.saade@atlasmarkets.example). "
        "Dora sorted 35,000 parcels in December; owner Joelle Rizk CRO"
    )
    made_up = DocumentSpec(
        format="docx", kind="report", organization="Dora Logistics", author="Joe Karam, Legal"
    )
    cleared = without_invented(made_up, brief)
    assert (cleared.organization, cleared.author) == ("", "")
    given = DocumentSpec(
        format="docx",
        kind="report",
        organization="Atlas Markets",
        author="Joelle Rizk, Chief Risk Officer",
    )
    kept = without_invented(given, brief)
    assert (kept.organization, kept.author) == ("Atlas Markets", "Joelle Rizk, Chief Risk Officer")


def test_a_sentence_about_what_the_document_lacks_is_not_kept() -> None:
    from offline_analyzer.services.document_maker import _ABOUT_ITSELF

    assert _ABOUT_ITSELF.search("Maher Daou is a missing name in the document.")
    assert _ABOUT_ITSELF.search("31% inactive is a missing figure in the document.")
    assert not _ABOUT_ITSELF.search("31% of members have not shopped in three months.")


def test_a_chart_or_cards_shown_already_are_not_shown_again() -> None:
    from offline_analyzer.authoring.spec import Block, Chart, DocumentSpec, Kpi, Series, Slide
    from offline_analyzer.services.document_maker import without_repeats

    sales = Chart(
        type="bar", categories=["Batroun", "Zahle"], series=[Series(name="Sales", values=[464, 52])]
    )
    cards = [Kpi(value="464k", label="Batroun"), Kpi(value="52k", label="Zahle")]
    deck = DocumentSpec(
        format="pptx",
        slides=[
            Slide(layout="chart", title="Sales by location", chart=sales),
            Slide(layout="kpis", title="Sales 2025", kpis=cards),
            Slide(layout="chart", title="Sales by region", chart=sales),
            Slide(layout="kpis", title="Sales 2025", kpis=cards),
            Slide(layout="bullets", title="Next", bullets=["Open Saida"]),
        ],
    )
    assert [s.title for s in without_repeats(deck).slides] == [
        "Sales by location",
        "Sales 2025",
        "Next",
    ]
    report = DocumentSpec(
        format="docx",
        blocks=[
            Block(type="chart", chart=sales),
            Block(type="paragraph", text="Batroun leads."),
            Block(type="chart", chart=sales, caption="Again"),
        ],
    )
    assert [b.type for b in without_repeats(report).blocks] == ["chart", "paragraph"]


def test_the_closing_slide_ends_the_deck_and_a_two_option_name_recommends_none() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec, Slide
    from offline_analyzer.services.document_maker import _recommended_by_heading, tidied

    deck = DocumentSpec(
        format="pptx",
        slides=[
            Slide(layout="bullets", title="Q3", bullets=["a"]),
            Slide(layout="closing", title="Decision requested", bullets=["Approve"]),
            Slide(layout="quote", title="", text="Our best quarter."),
        ],
    )
    assert [s.layout for s in tidied(deck).slides] == ["bullets", "quote", "closing"]
    reply = {
        "slides": [
            {
                "layout": "comparison",
                "recommended": "2024 vs 2025",
                "columns": [{"heading": "2024"}, {"heading": "2025"}],
            },
            {
                "layout": "comparison",
                "recommended": "Option B",
                "columns": [{"heading": "Option A: keep"}, {"heading": "Option B: scale up"}],
            },
        ]
    }
    _recommended_by_heading(reply)
    assert [s["recommended"] for s in reply["slides"]] == [None, 1]


def test_a_document_written_twice_over_keeps_its_first_copy() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec, Kpi
    from offline_analyzer.services.document_maker import _ABOUT_ITSELF, without_repeats

    intro = "Harbor Bean Cafe is more than a coffee brand."
    cards = [Kpi(value="$285,000", label="Average investment")]
    brochure = DocumentSpec(
        format="pdf",
        kind="brochure",
        blocks=[
            Block(type="heading", text="Why Harbor Bean Cafe?"),
            Block(type="paragraph", text=intro),
            Block(type="callout", title="Join us", text="Twelve cafes."),
            Block(type="heading", text="2026 locations"),
            Block(type="heading", text="Opening costs"),
            Block(type="kpis", kpis=cards),
            Block(type="heading", text="Join the revolution"),
            Block(type="paragraph", text=intro),
            Block(type="callout", title="Join us", text="Twelve cafes, and growing."),
            Block(type="callout", title="Key insight", text="Phase 1 cut water use by 31%."),
            Block(type="callout", title="Key insight", text="Phase 2 lowers the share to 20%."),
            Block(type="heading", text="Opening costs"),
            Block(type="paragraph", text="Fit-out is the largest cost."),
            Block(type="heading", text="Contact"),
            Block(type="paragraph", text="franchise@harborbean.example"),
        ],
    )
    kept = without_repeats(brochure).blocks
    assert [(b.type, b.text or b.title) for b in kept] == [
        ("heading", "Why Harbor Bean Cafe?"),
        ("paragraph", intro),
        ("callout", "Twelve cafes."),
        ("heading", "Opening costs"),
        ("kpis", ""),
        ("heading", "Join the revolution"),
        ("callout", "Phase 1 cut water use by 31%."),
        ("callout", "Phase 2 lowers the share to 20%."),
        ("heading", "Contact"),
        ("paragraph", "franchise@harborbean.example"),
    ]
    not_included = (
        "\u0644\u0645 \u064a\u062a\u0645 \u062a\u0636\u0645\u064a\u0646 "
        "\u0639\u062f\u062f 212 \u0645\u0632\u0631\u0639\u0629."
    )
    assert _ABOUT_ITSELF.search(not_included)


def test_a_takeaway_that_lists_the_slides_figures_again_is_not_added() -> None:
    from offline_analyzer.services.document_maker import _restates

    cards = "190 Farms on drip by Sept 2025 ; 200 Target for 2025 ; 31% Water saved vs furrow"
    assert _restates("190 Farms on drip by Sept 2025; 200 Target for 2025; 31% Water saved", cards)
    assert not _restates("Ten farms short of the 200 target, with 31% less water", cards)
    assert not _restates("Drip farms use 31% less water than furrow", cards)


def test_a_callout_titling_the_text_under_it_becomes_a_heading() -> None:
    memo = {
        **DECK,
        "kind": "memo",
        "blocks": [
            {"type": "heading", "text": "Tripoli opens 14 September", "level": 1},
            {"type": "paragraph", "text": "The power connection slipped."},
            {"type": "callout", "title": "Cost of delay"},
            {"type": "paragraph", "text": "The delay costs $48,000."},
            {"type": "callout", "title": "Decision needed"},
        ],
    }
    model = _Model(json.dumps(memo))
    spec = DocumentMaker(model, polish=False).make("Write a memo: Tripoli opens late").spec  # type: ignore[arg-type]
    assert [(b.type, b.text or b.title) for b in spec.blocks] == [
        ("heading", "Tripoli opens 14 September"),
        ("paragraph", "The power connection slipped."),
        ("heading", "Cost of delay"),
        ("paragraph", "The delay costs $48,000."),
        ("callout", "Decision needed"),  # a box of its own: its text is asked for
    ]


def test_a_memo_gets_the_table_its_notes_set_side_by_side_under_its_section() -> None:
    memo = {
        **DECK,
        "kind": "memo",
        "blocks": [
            {"type": "heading", "text": "Why the opening moves"},
            {"type": "paragraph", "text": "The power connection slipped."},
            {"type": "heading", "text": "Key dates, old and new"},
            {"type": "paragraph", "text": "Every date moves by about ten weeks."},
            {"type": "heading", "text": "Next steps"},
            {"type": "paragraph", "text": "Maya to approve."},
        ],
    }
    dates = {
        "caption": "Key dates: board plan and new",
        "table": {
            "columns": ["Milestone", "Board plan", "New"],
            "rows": [["Power", "15 May", "10 Aug"], ["Opening", "July", "14 Sep 2026"]],
        },
    }
    model = _Model(json.dumps(memo), json.dumps(dates), json.dumps({"charts": []}))
    brief = (
        "Write a memo: Tripoli opens 14 Sep 2026. Dates (board plan -> new): power 15 May "
        "-> 10 Aug; opening July -> 14 Sep 2026."
    )
    spec = DocumentMaker(model).make(brief).spec  # type: ignore[arg-type]
    kinds = [b.type for b in spec.blocks]
    assert kinds[2:6] == ["heading", "paragraph", "table", "heading"]
    assert "side by side" in model.calls[1]["prompt"]


def test_a_one_page_document_gets_one_chart_at_most() -> None:
    one_pager = {
        **DECK,
        "kind": "one_pager",
        "blocks": [
            {"type": "heading", "text": "Results"},
            {"type": "paragraph", "text": "Revenue was $14.2M."},
        ],
    }

    def chart(name: str, values: list[float]) -> dict[str, Any]:
        return {
            "after": "Results",
            "caption": name,
            "chart": {
                "type": "column",
                "categories": ["Beirut", "North"],
                "series": [{"name": name, "values": values}],
            },
        }

    charts = {"charts": [chart("Revenue", [6.0, 1.9]), chart("Growth", [22, 14.2])]}
    model = _Model(json.dumps(one_pager), json.dumps(charts))
    brief = "A one-page PDF: revenue $14.2M (+22%); Beirut 6.0, North 1.9 ($M)."
    spec = DocumentMaker(model).make(brief).spec  # type: ignore[arg-type]
    assert len(spec.charts()) == 1


def test_a_table_the_request_asks_for_is_added_under_its_section() -> None:
    brochure = {
        **DECK,
        "kind": "brochure",
        "language": "ar",
        "blocks": [
            {"type": "heading", "text": "خدماتنا"},
            {"type": "paragraph", "text": "طرود وتجارة إلكترونية."},
            {"type": "heading", "text": "مراكزنا الإقليمية الجديدة"},
            {"type": "paragraph", "text": "ثلاثة مراكز جديدة."},
            {"type": "heading", "text": "تواصل معنا"},
        ],
    }
    hubs = {
        "caption": "المراكز ومواعيد افتتاحها",
        "table": {
            "columns": ["المركز", "الافتتاح"],
            "rows": [["طرابلس", "14 أيلول 2026"], ["زحلة", "12 تشرين الأول 2026"]],
        },
    }
    model = _Model(json.dumps(brochure), json.dumps(hubs), json.dumps({"charts": []}))
    brief = (
        "بدنا بروشور PDF، جدول بالمراكز ومواعيد افتتاحها، وطرق التواصل.\n"
        "ملاحظات:\n- طرابلس 14 أيلول 2026، زحلة 12 تشرين الأول 2026"
    )
    spec = DocumentMaker(model).make(brief).spec  # type: ignore[arg-type]
    assert [b.type for b in spec.blocks][2:5] == ["heading", "paragraph", "table"]
    assert "جدول بالمراكز ومواعيد افتتاحها" in model.calls[1]["prompt"]


def test_a_quote_nobody_in_the_brief_said_is_not_kept() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec
    from offline_analyzer.services.document_maker import without_invented

    brief = (
        "Notes: quote, Samir Bitar, Chair: we built a strong business from one building "
        "in Dora; next chapter is being close to customers in every region"
    )
    spec = DocumentSpec(
        blocks=[
            Block(
                type="quote",
                text="Our next chapter is close to customers.",
                attribution="Samir Bitar, Chair",
            ),
            Block(type="quote", text="We built a strong business from one building in Dora."),
            Block(type="quote", text="We believe reliable delivery is the key to success."),
        ]
    )
    kept = [b.text for b in without_invented(spec, brief).blocks]
    assert kept == [
        "Our next chapter is close to customers.",
        "We built a strong business from one building in Dora.",
    ]


@pytest.mark.parametrize(
    ("brief", "recipient"),
    [
        (
            "Draft a memo from me (Karim Mansour) to Maya Haddad, COO, cc Elie Karam and "
            "Lina Sfeir, dated 9 June 2026, saying the hub opens late.",
            "Maya Haddad, COO\ncc: Elie Karam and Lina Sfeir",
        ),
        (
            "Short memo from me, Dr. Karim Sfeir, to all final-year students, cc the Dean "
            "Prof. Nadine Haddad, dated 9 March 2026. Announce the move.",
            "All final-year students\ncc: the Dean Prof. Nadine Haddad",
        ),
        ("Write a memo to announce the new shifts. Notes: to all staff", ""),
    ],
)
def test_who_a_memo_goes_to_is_read_from_the_request(brief: str, recipient: str) -> None:
    from offline_analyzer.services.document_maker import recipient_from

    assert recipient_from(brief) == recipient


def test_a_decision_box_said_twice_in_other_words_is_kept_once() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec
    from offline_analyzer.services.document_maker import without_repeats

    spec = DocumentSpec(
        blocks=[
            Block(
                type="callout",
                title="Decision for the Shareholders",
                text="Expand across Lebanon by opening hubs in Tripoli, Zahle and Saida, "
                "backed by a $4.2M investment plan.",
            ),
            Block(type="paragraph", text="Outlook."),
            Block(
                type="callout",
                title="Decision for the Shareholders",
                text="Proceed with the $4.2M Three Hubs plan: new hubs in Tripoli, Zahle "
                "and Saida and 12 new trucks, to relieve Dora.",
            ),
        ]
    )
    assert [b.type for b in without_repeats(spec).blocks] == ["callout", "paragraph"]


def test_a_first_heading_saying_the_title_again_goes_alone() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec
    from offline_analyzer.services.document_maker import without_repeats

    spec = DocumentSpec(
        kind="one_pager",
        title="Fast-Track Zone Now Open",
        blocks=[
            Block(type="heading", text="Fast-track zone now open"),
            Block(type="paragraph", text="A new zone is open."),
            Block(type="heading", text="Book clinics online"),
            Block(type="paragraph", text="Visit Northgate Connect."),
        ],
    )
    kept = without_repeats(spec).blocks
    assert [b.text for b in kept] == [
        "A new zone is open.",
        "Book clinics online",
        "Visit Northgate Connect.",
    ]


def test_markdown_links_are_written_out() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec, Table
    from offline_analyzer.services.document_maker import _unlinked

    spec = DocumentSpec(
        blocks=[
            Block(
                type="paragraph",
                text="Visit [connect.northgate.example](http://connect.northgate.example) "
                "or [book online](https://www.northgate.example/book/).",
            ),
            Block(type="bullets", items=["Mail [us](mailto:care@northgate.example)"]),
            Block(
                type="table",
                table=Table(columns=["Where", "Site"], rows=[["Web", "[site](https://a.example)"]]),
            ),
        ]
    )
    _unlinked(spec)
    assert spec.blocks[0].text == (
        "Visit connect.northgate.example or book online (northgate.example/book)."
    )
    assert spec.blocks[1].items == ["Mail us (care@northgate.example)"]
    assert spec.blocks[2].table is not None
    assert spec.blocks[2].table.rows == [["Web", "site (a.example)"]]


def test_the_recipient_is_asked_for_and_kept_only_when_the_request_names_it() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec
    from offline_analyzer.services.document_maker import without_invented

    assert "recipient" in schema(deck=False)["required"]
    brief = "Grant proposal to the Solar Fund, for Ingrid Solberg, programme officer."
    named = DocumentSpec(kind="proposal", recipient="Ingrid Solberg, Programme Officer")
    assert without_invented(named, brief).recipient == "Ingrid Solberg, Programme Officer"
    made_up = DocumentSpec(kind="proposal", recipient="Board of Trustees")
    assert without_invented(made_up, brief).recipient == ""


def test_a_deck_misses_the_people_its_request_names_but_a_document_does_not() -> None:
    from offline_analyzer.authoring.spec import DocumentSpec, Slide
    from offline_analyzer.services.document_maker import missing_lines

    brief = (
        "Board deck for 14 October 2026 (Hala Tabet chair, Samir Rizk of Levant Seed "
        "Partners, me Nour Khalil).\nNotes:\n- revenue $226k"
    )
    deck = DocumentSpec(
        kind="deck", author="Nour Khalil", slides=[Slide(layout="bullets", title="$226k")]
    )
    lines = missing_lines(deck, brief)
    assert len(lines) == 1
    assert "Hala Tabet, Samir Rizk of Levant Seed Partners" in lines[0]
    report = DocumentSpec(kind="report", author="Nour Khalil")
    assert all("Hala Tabet" not in line for line in missing_lines(report, brief))
