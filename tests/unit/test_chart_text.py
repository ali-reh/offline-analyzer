"""A chart's numbers are read with the slide or the page they sit on."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")

from offline_analyzer.authoring.render import render
from offline_analyzer.authoring.spec import Block, Chart, DocumentSpec, Series, Slide
from offline_analyzer.ingestion.extractors.docx import DocxExtractor
from offline_analyzer.ingestion.extractors.pptx import PptxExtractor

REVENUE = Chart(
    type="column",
    title="Revenue by region",
    categories=["Beirut", "North"],
    series=[Series(name="2024", values=[5.1, 1.4]), Series(name="2025", values=[6.25, 1.9])],
    unit="$M",
)
SHARE = Chart(type="pie", categories=["Parcels", "Cold chain"], series=[Series(values=[60, 40])])


def test_a_slides_chart_is_read_as_its_series_and_values(tmp_path: Path) -> None:
    spec = DocumentSpec(
        format="pptx",
        title="Plan",
        slides=[
            Slide(layout="chart", title="Beirut leads", chart=REVENUE),
            Slide(layout="chart", title="Mix", chart=SHARE),
        ],
    )
    path = render(spec, tmp_path / "deck").path
    pages = PptxExtractor().extract(path).pages
    slide = pages[1].text
    assert "Beirut leads" in slide
    assert "Chart: Revenue by region" in slide
    assert "2024: Beirut $5.1M, North $1.4M" in slide
    assert "2025: Beirut $6.25M, North $1.9M" in slide
    assert "Parcels 60, Cold chain 40" in pages[2].text


def test_a_word_documents_chart_is_read_where_it_stands(tmp_path: Path) -> None:
    spec = DocumentSpec(
        format="docx",
        title="Report",
        blocks=[
            Block(type="paragraph", text="Before the chart."),
            Block(type="chart", chart=REVENUE, caption="Revenue"),
            Block(type="paragraph", text="After the chart."),
        ],
    )
    path = render(spec, tmp_path / "report").path
    text = DocxExtractor().extract(path).pages[0].text
    before = text.index("Before the chart.")
    chart = text.index("2025: Beirut $6.25M, North $1.9M")
    after = text.index("After the chart.")
    assert before < chart < after
