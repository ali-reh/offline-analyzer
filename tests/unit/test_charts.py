"""Charts in generated documents: a bar chart drawn under each chart-data table
(Ali asked for bar charts in a population report and got only a description)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind, TemplateField
from offline_analyzer.services.template_generation import clean
from offline_analyzer.templates.charts import bar_chart, is_chart, number, series
from offline_analyzer.templates.docx_builder import DocxBuilder
from offline_analyzer.templates.docx_fields import slug

CHART = "بيانات الرسم البياني"  # chart data
REGIONS = "توزيع السكان"  # population by region
COLUMNS = ["المنطقة", "عدد السكان", "النسبة"]
ROWS = [
    ("Beirut", "2,500,000", "36.8%"),
    ("Mount Lebanon", "1,800,000", "26.5%"),
    ("South Lebanon", "1,200,000", "17.6%"),
]


def test_numbers_as_reports_write_them() -> None:
    assert number("2,500,000") == 2_500_000 and number("36.8%") == 36.8 and number("Beirut") is None


def test_a_chart_table_is_known_by_its_heading() -> None:
    assert is_chart(TemplateField(key="x", label=CHART, kind=FieldKind.TABLE_ROW))
    assert is_chart(TemplateField(key="x", label="Chart data: sales", kind=FieldKind.TABLE_ROW))
    assert not is_chart(TemplateField(key="x", label=REGIONS, kind=FieldKind.TABLE_ROW))
    assert not is_chart(TemplateField(key="x", label="Chart notes", kind=FieldKind.TEXT))


def test_the_bars_come_from_the_name_and_the_first_number_column() -> None:
    item = TemplateField(
        key="c", label=CHART, kind=FieldKind.TABLE_ROW, columns=["region", "people", "share"]
    )
    rows = [{"region": r, "people": p, "share": s} for r, p, s in ROWS]

    value_label, bars = series(item, rows)

    assert value_label == "people" and bars[0] == ("Beirut", 2_500_000.0) and len(bars) == 3
    assert bar_chart(CHART, value_label, bars)[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def app(settings: Settings, tmp_path: Path) -> Container:
    container = build_container(settings)
    table = {"label": "", "columns": COLUMNS, "rows": 1}
    structure = clean(
        {
            "title": "تقرير",
            "language": "ar",
            "sections": [
                {"heading": "A", "tables": [{**table, "label": REGIONS}]},
                {"heading": "B", "tables": [{**table, "label": CHART}]},
            ],
        },
        slug,
    )
    path = DocxBuilder().build(structure, tmp_path / "report.docx")
    container.templates.add(path, name="Report")
    return container


def test_a_generated_report_has_its_bar_chart_under_the_chart_table(
    app: Container, tmp_path: Path
) -> None:
    from docx import Document

    project = app.projects.start("Report").project
    for item in app.projects.fields(project):
        rows = [dict(zip(item.columns, row, strict=False)) for row in ROWS]
        app.projects.set_value(project.id, item.key, rows)
    app.projects.approve(project.id)

    version = app.projects.generate(project.id)

    out = app.settings.paths.data / version.path
    with zipfile.ZipFile(out) as archive:
        images = [n for n in archive.namelist() if n.startswith("word/media/")]
    assert len(images) == 1  # one chart: only the chart-data table gets one
    body = list(Document(str(out)).element.body.iterchildren())
    kinds = [e.tag.rsplit("}", 1)[-1] + ("+pic" if e.xpath(".//pic:pic") else "") for e in body]
    tables = [i for i, k in enumerate(kinds) if k == "tbl"]
    assert kinds[tables[1] + 1] == "p+pic"  # right under the second table, the chart data
    (tmp_path / "chart.png").write_bytes(
        zipfile.ZipFile(out).read(images[0])
    )  # kept for a look when debugging
