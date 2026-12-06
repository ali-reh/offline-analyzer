"""Charts, drawn natively: PowerPoint's own chart objects, editable in the file.

A chart is made and styled once, with python-pptx's chart API, on a slide. A deck keeps
it where it is; a Word document takes the same chart part (its XML and the workbook
holding its numbers) and refers to it from the page -- python-docx has no chart API,
but a Word chart is the very same DrawingML part. LibreOffice draws both when the PDF
is made, and the person can edit the numbers in Word or PowerPoint afterwards.

Styling follows the theme: series colours in order, quiet axes, values written on
the bars when there are few enough of them to read (and then no gridlines or value
axis to read them from instead), a legend only when there is more than one series.
"""

from __future__ import annotations

import re
from typing import Any

from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_TICK_MARK
from pptx.oxml.ns import qn
from pptx.util import Pt

from offline_analyzer.authoring.spec import Chart
from offline_analyzer.authoring.themes import Theme, rgb, series_color

_TYPES = {
    "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "bar": XL_CHART_TYPE.BAR_CLUSTERED,
    "stacked_column": XL_CHART_TYPE.COLUMN_STACKED,
    "stacked_bar": XL_CHART_TYPE.BAR_STACKED,
    "line": XL_CHART_TYPE.LINE_MARKERS,
    "area": XL_CHART_TYPE.AREA,
    "pie": XL_CHART_TYPE.PIE,
    "doughnut": XL_CHART_TYPE.DOUGHNUT,
}
_CURRENCY = ("$", "€", "£", "¥", "USD", "EUR", "LBP")
_UNIT = re.compile(r"(?:\$|\u20ac|\u00a3|\u00a5|USD|EUR|LBP)?\s?(?:%|[A-Za-z]{1,10}\.?)?")
#: Most values written on a chart before they crowd each other.
MAX_LABELS = 16


def number_format(chart: Chart) -> str:
    """An Excel number format for the chart's values: thousands separated, its unit
    before ($) or after (%, M, k, units) them, and as many decimals as they need."""
    values = [v for s in chart.series for v in s.values]
    decimals = chart.decimals
    if decimals is None:
        whole = all(float(v).is_integer() for v in values)
        decimals = 0 if whole or max((abs(v) for v in values), default=0) >= 100 else 1
    digits = "#,##0" + ("." + "0" * decimals if decimals > 0 else "")
    unit = chart.unit.strip()
    # A unit is a currency, a percent or one short word; "/ visits / $" (a chart of
    # several measures) would be printed on every label, so the labels go without.
    if unit and not _UNIT.fullmatch(unit):
        unit = ""
    prefix = next((c for c in _CURRENCY if unit.startswith(c)), "")
    suffix = unit[len(prefix) :].strip()
    # " t" and "units" are written apart from the number; "%", "M" and "k" are not.
    if suffix and (chart.unit.startswith(" ") or (len(suffix) > 1 and suffix.isalpha())):
        suffix = " " + suffix
    head = f'"{prefix}"' if prefix else ""
    tail = f'"{suffix}"' if suffix else ""
    return f"{head}{digits}{tail}"


def chart_data(chart: Chart) -> Any:
    data = CategoryChartData()  # type: ignore[no-untyped-call]
    data.categories = chart.categories or [""]
    for n, series in enumerate(chart.series):
        data.add_series(series.name or f"Series {n + 1}", series.values)  # type: ignore[no-untyped-call]
    return data


def add_chart(
    shapes: Any,
    chart: Chart,
    theme: Theme,
    box: tuple[int, int, int, int],
    *,
    font_pt: float,
) -> Any:
    """The chart, styled, in `box` (x, y, cx, cy in EMU) on a slide's shapes."""
    x, y, cx, cy = box
    frame = shapes.add_chart(_TYPES[chart.type], x, y, cx, cy, chart_data(chart))
    style(frame.chart, chart, theme, font_pt=font_pt)
    return frame


def style(target: Any, chart: Chart, theme: Theme, *, font_pt: float) -> None:
    round_kind = chart.type in ("pie", "doughnut")
    points = len(chart.categories) * len(chart.series)
    target.font.size = Pt(font_pt)
    target.font.name = theme.body_font
    target.font.color.rgb = rgb(theme.dark)

    target.has_title = bool(chart.title.strip())
    if target.has_title:
        title = target.chart_title.text_frame
        title.text = chart.title
        run = title.paragraphs[0].runs[0]
        run.font.size = Pt(font_pt + 1)
        run.font.bold = True
        run.font.name = theme.heading_font
        run.font.color.rgb = rgb(theme.dark)

    target.has_legend = round_kind or len(chart.series) > 1
    if target.has_legend:
        target.legend.position = XL_LEGEND_POSITION.BOTTOM
        target.legend.include_in_layout = False
        target.legend.font.size = Pt(font_pt)
        target.legend.font.color.rgb = rgb(theme.muted)

    plot = target.plots[0]
    fmt = number_format(chart)
    if round_kind:
        _style_round(target, plot, chart, theme, font_pt)
        return
    labels = points <= MAX_LABELS and not (chart.type in ("line", "area") and points > 8)
    if chart.type in ("column", "bar", "stacked_column", "stacked_bar"):
        plot.gap_width = 70 if len(chart.series) > 1 else 90
        plot.overlap = 100 if chart.type.startswith("stacked") else -10
    for n, series in enumerate(plot.series):
        color = rgb(series_color(theme, n))
        if chart.type == "line":
            series.format.line.color.rgb = color
            series.format.line.width = Pt(2.5)
            series.smooth = False
            series.marker.size = 7
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = color
            series.marker.format.line.color.rgb = rgb("FFFFFF")
        else:
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = color
            series.format.line.fill.background()
    if labels:
        plot.has_data_labels = True
        data_labels = plot.data_labels
        # A stacked segment of 0 is not drawn; neither is its label.
        stacked = chart.type.startswith("stacked")
        data_labels.number_format = f"{fmt};-{fmt};;" if stacked else fmt
        data_labels.number_format_is_linked = False
        data_labels.font.size = Pt(max(font_pt - 1, 7))
        data_labels.font.color.rgb = rgb(
            "FFFFFF" if chart.type.startswith("stacked") else theme.dark
        )
        if chart.type in ("column", "bar"):
            data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
        elif chart.type.startswith("stacked"):
            data_labels.position = XL_LABEL_POSITION.CENTER
        elif chart.type == "line":
            data_labels.position = XL_LABEL_POSITION.ABOVE

    value_axis = target.value_axis
    value_axis.tick_labels.number_format = fmt
    value_axis.tick_labels.number_format_is_linked = False
    value_axis.tick_labels.font.size = Pt(max(font_pt - 1, 7))
    value_axis.tick_labels.font.color.rgb = rgb(theme.muted)
    value_axis.format.line.fill.background()
    value_axis.major_tick_mark = XL_TICK_MARK.NONE
    clean = labels and chart.type in ("column", "bar", "stacked_column", "stacked_bar")
    value_axis.has_major_gridlines = not clean
    if not clean:
        gridlines = value_axis.major_gridlines.format.line
        gridlines.color.rgb = rgb(theme.grid)
        gridlines.width = Pt(0.75)
    value_axis.visible = not clean

    category_axis = target.category_axis
    category_axis.tick_labels.font.size = Pt(font_pt)
    category_axis.tick_labels.font.color.rgb = rgb(theme.dark)
    category_axis.major_tick_mark = XL_TICK_MARK.NONE
    category_axis.format.line.color.rgb = rgb(theme.grid)
    if chart.type in ("bar", "stacked_bar") and clean:
        # Read top to bottom in the order given, not bottom to top.
        scaling = category_axis._element.find(qn("c:scaling"))
        orientation = scaling.find(qn("c:orientation"))
        orientation.set("val", "maxMin")


def _style_round(target: Any, plot: Any, chart: Chart, theme: Theme, font_pt: float) -> None:
    series = plot.series[0]
    for n, point in enumerate(series.points):
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = rgb(series_color(theme, n))
        point.format.line.color.rgb = rgb("FFFFFF")
        point.format.line.width = Pt(1.5)
    plot.has_data_labels = True
    labels = plot.data_labels
    given = chart.unit.strip() == "%"
    # Shares given in % are shown as given: 17.6% says what the table says, where the
    # share of the slices drawn read 26% (2026-11-09, a table's shares not summing to 100).
    labels.show_percentage = not given
    labels.show_value = given
    labels.show_category_name = False
    labels.number_format = '0.#"%"' if given else "0%"
    labels.number_format_is_linked = False
    labels.font.size = Pt(font_pt + 1)
    labels.font.bold = True
    labels.font.color.rgb = rgb("FFFFFF")
    if chart.type == "doughnut":
        hole = target._chartSpace.find(".//" + qn("c:holeSize"))
        if hole is not None:
            hole.set("val", "58")


def chart_part_blobs(
    chart: Chart, theme: Theme, width_emu: int, height_emu: int, *, font_pt: float
) -> tuple[bytes, bytes]:
    """The chart's own XML and the workbook holding its numbers, as a Word document
    takes them: drawn on a slide that is then thrown away. The XML's external data
    still names the slide's relationship id; the caller points it at its own."""
    from pptx import Presentation

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    frame = add_chart(slide.shapes, chart, theme, (0, 0, width_emu, height_emu), font_pt=font_pt)
    part = frame.chart.part
    workbook = part.chart_workbook.xlsx_part
    return part.blob, workbook.blob
