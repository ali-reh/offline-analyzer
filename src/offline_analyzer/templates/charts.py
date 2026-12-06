"""Charts in a generated document: a bar chart drawn from a chart-data table.

A template field holds text, a list or table rows, never a picture. So a chart is
made from data: a table whose heading says it is chart data ("Chart data", "Graph",
"رسم بياني", "مخطط") gets a bar chart drawn from its rows, placed right under it,
when the document is generated. The first column that is not a number names the
bars; the first column of numbers sizes them ("2,500,000", "36.8%", "1.2 M" read as
numbers).

Drawn with Pillow (no plotting library needed); Arabic labels are shaped and laid
right to left with arabic_reshaper and python-bidi, in a Windows font that has
Arabic letters.
"""

from __future__ import annotations

import io
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import FieldContent, FieldKind, TemplateField

#: Words in a table's heading that mark its rows as a chart's data.
CHART_WORDS = re.compile(
    r"chart|graph|plot|\u0631\u0633\u0645 \u0628\u064a\u0627\u0646\u064a|"
    r"\u0627\u0644\u0631\u0633\u0645 \u0627\u0644\u0628\u064a\u0627\u0646\u064a|"
    r"\u0645\u062e\u0637\u0637|\u0631\u0633\u0648\u0645 \u0628\u064a\u0627\u0646\u064a\u0629",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"-?\d[\d,\u066c]*(?:[.\u066b]\d+)?")
_FONTS = (
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
)
WIDTH, HEIGHT = 1200, 700
_BAR = (43, 108, 176)
_TEXT = (33, 37, 41)
_GRID = (222, 226, 230)


def is_chart(item: TemplateField) -> bool:
    return item.kind is FieldKind.TABLE_ROW and bool(
        CHART_WORDS.search(f"{item.label} {item.key.replace('_', ' ')}")
    )


def number(text: object) -> float | None:
    """A cell as a number: "2,500,000" -> 2500000, "36.8%" -> 36.8; None when it is
    not one."""
    match = _NUMBER.search(str(text))
    if match is None:
        return None
    digits = match.group(0).replace(",", "").replace("\u066c", "").replace("\u066b", ".")
    try:
        return float(digits)
    except ValueError:
        return None


def series(
    item: TemplateField, rows: Sequence[Mapping[str, Any]]
) -> tuple[str, list[tuple[str, float]]]:
    """(what the values are, [(bar name, value)]) from a chart-data table's rows."""
    columns = item.columns or (list(rows[0]) if rows else [])
    numeric = [c for c in columns if rows and all(number(r.get(c)) is not None for r in rows)]
    names = [c for c in columns if c not in numeric]
    if not numeric or not names:
        return "", []
    name_column, value_column = names[0], numeric[0]
    return value_column.replace("_", " "), [
        (str(r.get(name_column, "")).strip(), number(r.get(value_column)) or 0.0) for r in rows
    ]


def _shaped(text: str) -> str:
    """Arabic letters joined and laid right to left, so Pillow draws them readable."""
    if not re.search("[\u0600-\u06ff]", text):
        return text
    import arabic_reshaper
    from bidi.algorithm import get_display

    return str(get_display(arabic_reshaper.reshape(text)))


def _font(size: int) -> Any:
    from PIL import ImageFont

    for path in _FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def bar_chart(title: str, value_label: str, bars: Sequence[tuple[str, float]]) -> bytes:
    """A bar chart as PNG bytes: a bar per row, its value over it, its name under it."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    draw = ImageDraw.Draw(image)
    title_font, label_font, small = _font(34), _font(24), _font(20)
    draw.text((WIDTH / 2, 30), _shaped(title), fill=_TEXT, font=title_font, anchor="mt")
    left, right, top, bottom = 110, WIDTH - 50, 110, HEIGHT - 110
    top_value = max((v for _n, v in bars), default=0) or 1
    for step in range(5):  # a light grid with its values
        y = bottom - (bottom - top) * step / 4
        draw.line([(left, y), (right, y)], fill=_GRID, width=2)
        draw.text((left - 12, y), _short(top_value * step / 4), fill=_TEXT, font=small, anchor="rm")
    slot = (right - left) / max(len(bars), 1)
    for index, (name, value) in enumerate(bars):
        x0 = left + slot * index + slot * 0.18
        x1 = left + slot * (index + 1) - slot * 0.18
        y0 = bottom - (bottom - top) * (value / top_value)
        draw.rectangle([(x0, y0), (x1, bottom)], fill=_BAR)
        draw.text(((x0 + x1) / 2, y0 - 8), _short(value), fill=_TEXT, font=small, anchor="mb")
        draw.text(
            ((x0 + x1) / 2, bottom + 14), _shaped(name), fill=_TEXT, font=label_font, anchor="mt"
        )
    draw.text((WIDTH / 2, HEIGHT - 30), _shaped(value_label), fill=_TEXT, font=small, anchor="mb")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _short(value: float) -> str:
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.1f}M".replace(".0M", "M")
    if abs(value) >= 1_000:
        return f"{value / 1_000:.0f}K"
    return f"{value:g}"


class ChartMaker:
    """Adds a bar chart under each chart-data table of a generated DOCX."""

    def add(
        self,
        document: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
    ) -> list[str]:
        """Returns the keys a chart was drawn for."""
        from docx import Document
        from docx.shared import Inches

        charts = [
            (item, rows)
            for item in fields
            if is_chart(item) and isinstance(rows := values.get(item.key), list) and rows
        ]
        if not charts or document.suffix.lower() != ".docx":
            return []
        doc = Document(str(document))
        drawn = []
        for item, rows in charts:
            value_label, bars = series(item, [r for r in rows if isinstance(r, dict)])
            if not bars:
                continue
            table = _table_under(doc, item.label) or _table_holding(doc, bars[0][0])
            png = bar_chart(item.label, value_label, bars)
            paragraph = doc.add_paragraph()
            paragraph.add_run().add_picture(io.BytesIO(png), width=Inches(6))
            if table is not None:  # right under its data; at the end otherwise
                table._element.addnext(paragraph._p)
            drawn.append(item.key)
        doc.save(str(document))
        return drawn


def _table_under(doc: Any, heading: str) -> Any:
    """The table right under the heading `heading` (the reader names a table field
    after the heading over it)."""
    from docx.table import Table

    wanted = " ".join(heading.split())
    last = ""
    for element in doc.element.body.iterchildren():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = " ".join(
                "".join(t.text or "" for t in element.iter() if t.tag.endswith("}t")).split()
            )
            if text:
                last = text
        elif tag == "tbl" and last == wanted:
            return Table(element, doc)
    return None


def _table_holding(doc: Any, text: str) -> Any:
    for table in doc.tables:
        for row in table.rows:
            if any(cell.text.strip() == text for cell in row.cells):
                return table
    return None
