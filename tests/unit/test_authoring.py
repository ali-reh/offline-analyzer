"""The design engine: a spec repaired, checked and drawn as a deck or a Word file with
native charts, text sized to its box, Arabic right to left."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")

from offline_analyzer.authoring.charts import number_format
from offline_analyzer.authoring.render import render
from offline_analyzer.authoring.spec import (
    Block,
    Chart,
    DocumentSpec,
    Series,
    Slide,
    Table,
    problems,
    repaired,
)
from offline_analyzer.authoring.textfit import fit
from offline_analyzer.authoring.themes import on

COLUMNS = Chart(
    type="column",
    categories=["Beirut", "North"],
    series=[Series(name="2025", values=[6.0, 1.9])],
    unit="$M",
)


def _deck(*slides: Slide, **top: object) -> DocumentSpec:
    fields: dict[str, object] = {"format": "pptx", "kind": "deck", "title": "Plan"}
    return DocumentSpec.model_validate({**fields, **top, "slides": list(slides)})


def _doc(*blocks: Block, **top: object) -> DocumentSpec:
    fields: dict[str, object] = {"format": "docx", "kind": "report", "title": "Report"}
    return DocumentSpec.model_validate({**fields, **top, "blocks": list(blocks)})


# --- the spec --------------------------------------------------------------------------


def test_values_written_with_units_are_read_as_numbers() -> None:
    series = Series.model_validate({"name": "x", "values": ["4.2M", "1,200", "36%", "n/a"]})
    assert series.values == [4.2, 1200.0, 36.0, 0.0]


def test_a_series_that_does_not_match_its_categories_is_a_problem_and_is_repaired() -> None:
    chart = Chart(categories=["a", "b", "c"], series=[Series(name="s", values=[1, 2])])
    spec = _deck(Slide(layout="chart", title="T", chart=chart))
    assert any("2 values for 3 categories" in p for p in problems(spec))
    fixed = repaired(spec)
    assert fixed.slides[0].chart is not None
    assert fixed.slides[0].chart.series[0].values == [1, 2, 0]
    assert problems(fixed) == []


def test_a_pie_keeps_one_series_and_turns_into_columns_with_negative_values() -> None:
    two = Chart(
        type="pie",
        categories=["a", "b"],
        series=[Series(name="x", values=[1, 2]), Series(name="y", values=[3, 4])],
    )
    negative = Chart(type="doughnut", categories=["a", "b"], series=[Series(values=[-1, 2])])
    fixed = repaired(_deck(Slide(layout="chart", title="T", chart=two)))
    assert len(fixed.charts()[0].series) == 1
    fixed = repaired(_deck(Slide(layout="chart", title="T", chart=negative)))
    assert fixed.charts()[0].type == "column"


def test_a_slide_without_its_content_takes_a_layout_that_has_it() -> None:
    spec = _deck(
        Slide(layout="chart", title="No chart", bullets=["a point"]),
        Slide(layout="kpis", title="No cards", bullets=["b"]),
        Slide(layout="bullets", title="Only a title"),
        Slide(layout="bullets"),
    )
    layouts = [s.layout for s in repaired(spec).slides]
    assert layouts == ["bullets", "bullets", "section"]


def test_a_total_row_flag_without_a_total_row_is_dropped() -> None:
    flagged = Table(
        columns=["Item", "Cost"], rows=[["Rent", "$2"], ["Staff", "$3"]], total_row=True
    )
    real = Table(columns=["Item", "Cost"], rows=[["Rent", "$2"], ["Total", "$5"]], total_row=True)
    spec = _doc(Block(type="table", table=flagged), Block(type="table", table=real))
    first, second = repaired(spec).tables()
    assert not first.total_row
    assert second.total_row


def test_a_spec_with_no_title_takes_its_first_heading() -> None:
    spec = DocumentSpec(format="docx", blocks=[Block(type="heading", text="Budget 2026")])
    assert repaired(spec).title == "Budget 2026"


# --- charts, text, colour ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "values", "expected"),
    [
        ("$M", [4.2, 1.9], '"$"#,##0.0"M"'),
        ("%", [36, 64], '#,##0"%"'),
        ("", [1200, 3400], "#,##0"),
        (" t", [1720.5, 380], '#,##0" t"'),
        ("units", [3, 4], '#,##0" units"'),
    ],
)
def test_number_formats_carry_the_unit(unit: str, values: list[float], expected: str) -> None:
    chart = Chart(categories=["a", "b"], series=[Series(values=values)], unit=unit)
    assert number_format(chart) == expected


def test_longer_text_gets_a_smaller_size_and_text_that_cannot_fit_says_so() -> None:
    short = fit(["Short line"], 6, 1, family="Segoe UI", largest=28, smallest=10)
    long = fit(["word " * 60], 6, 1, family="Segoe UI", largest=28, smallest=10)
    huge = fit(["word " * 600], 6, 1, family="Segoe UI", largest=28, smallest=10)
    assert short.fits and short.size == 28
    assert long.fits and long.size < 28
    assert not huge.fits and huge.size == 10


def test_text_on_a_fill_is_white_on_dark_and_dark_on_light() -> None:
    assert on("1F4E79") == "FFFFFF"
    assert on("F2A541") != "FFFFFF"


# --- drawing ----------------------------------------------------------------------------


def _every_layout() -> DocumentSpec:
    return _deck(
        Slide(layout="agenda", title="Agenda", bullets=["One", "Two", "Three"]),
        Slide(layout="section", title="Part one", subtitle="Where we are"),
        Slide(layout="bullets", title="Points", bullets=["a", "b", "c", "d", "e"], note="So"),
        Slide(layout="bullets", title="Cards", bullets=["Short one", "Short two"]),
        Slide(
            layout="two_column",
            title="Two",
            columns=[{"heading": "Left", "bullets": ["x"]}, {"heading": "Right", "bullets": ["y"]}],
        ),  # type: ignore[list-item]
        Slide(layout="chart", title="Chart", chart=COLUMNS, note="Up", bullets=["p"]),
        Slide(
            layout="kpis",
            title="KPIs",
            kpis=[
                {"value": "$14.2M", "label": "Revenue", "change": "+22%"},
                {"value": "$41", "label": "Cost", "change": "-6%"},
            ],
        ),  # type: ignore[list-item]
        Slide(
            layout="table",
            title="Table",
            table=Table(
                columns=["Item", "Cost"], rows=[["Rent", "$2"], ["Total", "$2"]], total_row=True
            ),
        ),
        Slide(
            layout="timeline",
            title="When",
            events=[
                {"date": "Apr", "title": "Start"},
                {"date": "Jul", "title": "Open"},
                {"date": "Oct", "title": "Review"},
            ],
        ),  # type: ignore[list-item]
        Slide(
            layout="process",
            title="How",
            steps=[
                {"title": "In", "text": "a"},
                {"title": "Sort"},
                {"title": "Out"},
            ],
        ),  # type: ignore[list-item]
        Slide(
            layout="comparison",
            title="Options",
            recommended=1,
            columns=[
                {"heading": "A", "bullets": ["x"]},
                {"heading": "B", "bullets": ["y"]},
            ],
        ),  # type: ignore[list-item]
        Slide(layout="quote", quote="We deliver tomorrow.", attribution="COO"),
        Slide(layout="closing", title="Asks", bullets=["Approve"]),
        organization="Cedar",
        author="Maya",
        date="March 2026",
        subtitle="Board",
    )


def test_every_slide_layout_is_drawn_with_a_native_chart(tmp_path: Path) -> None:
    done = render(_every_layout(), tmp_path / "deck")
    assert done.path.suffix == ".pptx"
    assert done.slides == 14  # the cover and thirteen slides
    assert done.charts == 1 and done.tables == 1
    assert done.warnings == []
    with zipfile.ZipFile(done.path) as package:
        names = package.namelist()
    assert any(n.startswith("ppt/charts/chart") for n in names)
    assert any(n.startswith("ppt/embeddings/") for n in names)


def test_text_too_long_for_its_box_is_reported(tmp_path: Path) -> None:
    spec = _deck(Slide(layout="bullets", title="Too much", bullets=["word " * 1500]))
    done = render(spec, tmp_path / "deck")
    assert any("does not fit" in w for w in done.warnings)


def test_a_word_document_holds_its_chart_as_an_editable_chart(tmp_path: Path) -> None:
    spec = _doc(
        Block(type="heading", text="Summary"),
        Block(type="paragraph", text="Revenue was **$14.2M**."),
        Block(type="kpis", kpis=[{"value": "$14.2M", "label": "Revenue"}]),  # type: ignore[list-item]
        Block(type="chart", chart=COLUMNS, caption="Revenue by region"),
        Block(type="table", table=Table(columns=["A", "B"], rows=[["1", "2"]]), caption="T"),
        Block(type="callout", title="Decision", text="Approve.", tone="warning"),
        Block(type="timeline", events=[{"date": "Apr", "title": "Start"}]),  # type: ignore[list-item]
        Block(type="key_values", pairs=[{"label": "To", "value": "Board"}]),  # type: ignore[list-item]
        Block(type="columns", columns=[{"heading": "A", "bullets": ["x"]}]),  # type: ignore[list-item]
        Block(type="quote", text="Fast.", attribution="COO"),
        Block(type="bullets", items=["one", "two"], ordered=True),
        Block(type="signatures", pairs=[{"label": "Chair", "value": "G. Aoun"}]),  # type: ignore[list-item]
        organization="Green Valley",
        date="2026",
    )
    done = render(spec, tmp_path / "report")
    assert done.path.suffix == ".docx"
    assert done.charts == 1 and done.tables == 1
    with zipfile.ZipFile(done.path) as package:
        names = package.namelist()
        body = package.read("word/document.xml").decode("utf-8")
        rels = package.read("word/_rels/document.xml.rels").decode("utf-8")
    assert "word/charts/chart1.xml" in names
    assert any(n.startswith("word/embeddings/") for n in names)
    assert "charts/chart1.xml" in rels
    assert "drawingml/2006/chart" in body
    assert "Figure 1." in body and "Table 1." in body
    assert "1.  Summary" in body  # report headings are numbered


@pytest.mark.parametrize("kind", ["memo", "letter", "minutes", "invoice", "one_pager"])
def test_each_kind_of_word_document_opens_its_own_way(tmp_path: Path, kind: str) -> None:
    spec = _doc(
        Block(type="paragraph", text="Body."),
        kind=kind,  # type: ignore[arg-type]
        recipient="All staff",
        author="Karim",
        date="3 March",
    )
    done = render(spec, tmp_path / kind)
    with zipfile.ZipFile(done.path) as package:
        body = package.read("word/document.xml").decode("utf-8")
    assert "Report" in body
    if kind == "memo":
        assert "MEMO" in body and "All staff" in body


def test_arabic_is_written_right_to_left(tmp_path: Path) -> None:
    spec = _doc(
        Block(type="paragraph", text="مرحبا"),
        Block(type="chart", chart=COLUMNS, caption="المدارس"),
        language="ar",
        kind="one_pager",
    )
    done = render(spec, tmp_path / "ar")
    with zipfile.ZipFile(done.path) as package:
        body = package.read("word/document.xml").decode("utf-8")
    assert "<w:bidi/>" in body and "<w:rtl/>" in body
    assert "الشكل 1." in body  # "Figure 1." in Arabic


def test_a_pdf_is_drawn_and_converted(tmp_path: Path) -> None:
    converted: list[tuple[Path, Path]] = []

    class _Converter:
        def to_pdf(self, source: Path, target: Path) -> None:
            assert source.suffix == ".docx" and source.exists()
            converted.append((source, target))
            target.write_bytes(b"%PDF-1.4")

    spec = _doc(Block(type="paragraph", text="One page."), kind="one_pager")
    spec = spec.model_copy(update={"format": "pdf"})
    done = render(spec, tmp_path / "sheet", converter=_Converter())
    assert done.path == tmp_path / "sheet.pdf" and done.path.exists()
    assert len(converted) == 1


def test_a_callout_with_only_a_title_says_its_title_and_an_empty_one_goes() -> None:
    spec = _doc(
        Block(type="callout", title="Risk: battery import delays"),
        Block(type="callout"),
        Block(type="callout", title="Decision", text="Approve the budget."),
    )
    assert any("nothing in it" in p for p in problems(spec))
    fixed = repaired(spec).blocks
    assert [(b.title, b.text) for b in fixed] == [
        ("", "Risk: battery import delays"),
        ("Decision", "Approve the budget."),
    ]


def test_page_breaks_never_leave_an_empty_page() -> None:
    spec = _doc(
        Block(type="page_break"),
        Block(type="paragraph", text="One"),
        Block(type="page_break"),
        Block(type="page_break"),
        Block(type="paragraph", text="Two"),
        Block(type="page_break"),
    )
    assert [b.type for b in repaired(spec).blocks] == [
        "paragraph",
        "page_break",
        "paragraph",
    ]


def test_arabic_headings_are_in_a_font_with_arabic_letters() -> None:
    from offline_analyzer.authoring.themes import theme

    assert theme("sand").heading_font == "Georgia"
    assert theme("sand", rtl=True).heading_font == "Segoe UI Semibold"


def test_a_chart_of_many_series_over_few_categories_is_turned_round() -> None:
    from offline_analyzer.authoring.spec import Chart, DocumentSpec, Series, Slide, repaired

    budget = Chart(
        type="bar",
        categories=["2025", "2026"],
        series=[
            Series(name=item, values=[a, b])
            for item, a, b in [
                ("Travel", 7, 8),
                ("Licences", 9, 9),
                ("Prizes", 8, 10),
                ("Kits", 21, 26),
            ]
        ],
    )
    deck = DocumentSpec(format="pptx", slides=[Slide(layout="chart", title="Budget", chart=budget)])
    chart = repaired(deck).slides[0].chart
    assert chart is not None
    assert chart.categories == ["Travel", "Licences", "Prizes", "Kits"]
    assert [(s.name, s.values) for s in chart.series] == [
        ("2025", [7, 9, 8, 21]),
        ("2026", [8, 9, 10, 26]),
    ]
    stacked = budget.model_copy(update={"type": "stacked_bar"})
    deck = DocumentSpec(
        format="pptx", slides=[Slide(layout="chart", title="Budget", chart=stacked)]
    )
    assert repaired(deck).slides[0].chart.categories == ["2025", "2026"]  # type: ignore[union-attr]


def test_a_callout_does_not_say_its_title_twice() -> None:
    from offline_analyzer.authoring.spec import Block, DocumentSpec, repaired

    box = Block(
        type="callout",
        title="Decision for the Board",
        text="Decision for the Board: Approve Rewards 2.0 at $1.24M.",
    )
    doc = DocumentSpec(
        format="docx", blocks=[box, box.model_copy(update={"text": "Decision for the Board"})]
    )
    fixed = repaired(doc).blocks
    assert fixed[0].text == "Approve Rewards 2.0 at $1.24M."
    assert fixed[1].text == "Decision for the Board"


def test_a_chart_keeps_one_unit_on_its_axis() -> None:
    from offline_analyzer.authoring.spec import Chart, DocumentSpec, Series, Slide, repaired

    mixed = Chart(
        type="bar",
        categories=["Beirut", "North"],
        series=[
            Series(name="Sales (M$)", values=[38.6, 15.9]),
            Series(name="Shrink (%)", values=[1.4, 2.1]),
        ],
        unit="M$ / %",
    )
    deck = DocumentSpec(format="pptx", slides=[Slide(layout="chart", title="YTD", chart=mixed)])
    chart = repaired(deck).slides[0].chart
    assert chart is not None
    assert [s.name for s in chart.series] == ["Sales (M$)"]
    assert chart.unit == "M$"
    places = mixed.model_copy(
        update={
            "series": [
                Series(name="Sales (Beirut)", values=[1, 2]),
                Series(name="Sales (2025)", values=[3, 4]),
            ]
        }
    )
    deck = DocumentSpec(format="pptx", slides=[Slide(layout="chart", title="YTD", chart=places)])
    assert len(repaired(deck).slides[0].chart.series) == 2  # type: ignore[union-attr]


def test_a_chart_keeps_the_unit_most_of_its_series_share() -> None:
    from offline_analyzer.authoring.spec import Chart, DocumentSpec, Series, Slide, repaired

    names = [
        "Door to doctor (min)",
        "Time in ED (h)",
        "Left unseen (%)",
        "No-shows (%)",
        "Would recommend (%)",
    ]
    flow = Chart(
        type="line",
        categories=["2024", "2026"],
        series=[Series(name=n, values=[1, 2]) for n in names],
        unit="min / %",
    )
    deck = DocumentSpec(format="pptx", slides=[Slide(layout="chart", title="Flow", chart=flow)])
    chart = repaired(deck).slides[0].chart
    assert chart is not None
    assert [s.name for s in chart.series] == names[2:]
    assert chart.unit == "%"


def test_a_series_too_small_to_see_beside_another_is_left_out() -> None:
    from offline_analyzer.authoring.spec import Chart, DocumentSpec, Series, Slide, repaired

    reach = Chart(
        type="column",
        categories=["2016", "2025"],
        series=[
            Series(name="Cafes", values=[1, 12]),
            Series(name="Daily customers", values=[500, 5000]),
        ],
    )
    deck = DocumentSpec(format="pptx", slides=[Slide(layout="chart", title="Reach", chart=reach)])
    chart = repaired(deck).slides[0].chart
    assert chart is not None
    assert [s.name for s in chart.series] == ["Daily customers"]


def test_a_report_ending_on_a_table_ends_on_a_one_point_line(tmp_path: Path) -> None:
    from docx import Document
    from docx.shared import Pt

    from offline_analyzer.authoring.render import render
    from offline_analyzer.authoring.spec import Block, DocumentSpec, Pair

    spec = DocumentSpec(
        format="docx",
        kind="policy",
        title="Credit policy",
        blocks=[
            Block(type="paragraph", text="Approved by the board."),
            Block(type="signatures", pairs=[Pair(label="Joelle Rizk", value="CRO")]),
        ],
    )
    out = tmp_path / "policy.docx"
    render(spec, out)
    last = Document(str(out)).paragraphs[-1]
    assert last.text == ""
    assert last.paragraph_format.line_spacing == Pt(1)


def test_a_dated_timeline_is_put_in_date_order_and_a_phased_one_is_not() -> None:
    from offline_analyzer.authoring.spec import Event, in_date_order

    dated = [
        Event(date="14 Sep 2026", title="Tripoli opens"),
        Event(date="Jan 2027", title="Saida opens"),
        Event(date="24 Aug 2026", title="Tripoli induction"),
        Event(date="Q3 2026", title="Batch 2"),
        Event(date="12 تشرين الأول 2026", title="Zahle opens"),
    ]
    assert [e.title for e in in_date_order(dated)] == [
        "Batch 2",
        "Tripoli induction",
        "Tripoli opens",
        "Zahle opens",
        "Saida opens",
    ]
    phased = [Event(date="Phase 2", title="b"), Event(date="Phase 1", title="a")]
    assert in_date_order(phased) == phased


@pytest.mark.parametrize(
    ("change", "way"),
    [
        ("+12% vs 2025", "up"),
        ("-0.6 pts", "down"),
        ("19% vs H1 2025", "up"),
        ("down 3 days", "down"),
        ("of 64 total", ""),
        ("absorbed in fit-out", ""),
    ],
)
def test_a_cards_change_gets_an_arrow_only_when_it_is_a_rise_or_a_fall(
    change: str, way: str
) -> None:
    from offline_analyzer.authoring.spec import Kpi

    assert Kpi(value="1", change=change).trend()[0] == way


def test_a_memo_shows_who_it_goes_to_and_who_is_copied_in(tmp_path: Path) -> None:
    from docx import Document

    from offline_analyzer.authoring.render import render
    from offline_analyzer.authoring.spec import Block, DocumentSpec

    spec = DocumentSpec(
        format="docx",
        kind="memo",
        title="Tripoli opens 14 September",
        author="Karim Mansour",
        recipient="Maya Haddad, COO\ncc: Elie Karam and Lina Sfeir",
        blocks=[Block(type="paragraph", text="The power connection slipped.")],
    )
    done = render(spec, tmp_path / "memo")
    cells = [c.text for t in Document(str(done.path)).tables for r in t.rows for c in r.cells]
    assert cells[:4] == ["To", "Maya Haddad, COO", "Cc", "Elie Karam and Lina Sfeir"]
