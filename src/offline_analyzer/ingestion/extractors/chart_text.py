"""A chart read as text: its title, then each series with its values by category.

PowerPoint and Word keep a chart's numbers in the chart's own part, not on the slide
or the page, so a reader that takes only text boxes and tables misses the figures a
deck is often built around. The chart part caches every category and value it shows
(c:strCache / c:numCache), in the same DrawingML in both formats, so one reader serves
both: "Chart: Revenue by region | 2025: Beirut $6.0M, North $1.9M".
"""

from __future__ import annotations

import re
from typing import Any

_C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_QUOTED = re.compile(r'"([^"]*)"')


def chart_lines(chart_space: Any) -> list[str]:
    """The chart's text, one line for the title and one per series."""
    lines: list[str] = []
    title = chart_space.find(f".//{_C}chart/{_C}title")
    if title is not None:
        text = "".join(t.text or "" for t in title.iter(f"{_A}t")).strip()
        if text:
            lines.append(f"Chart: {text}")
    plot = chart_space.find(f".//{_C}plotArea")
    if plot is None:
        return lines
    for series in plot.iter(f"{_C}ser"):
        name = _texts(series.find(f"{_C}tx"))
        categories = _points(series.find(f"{_C}cat")) or _points(series.find(f"{_C}xVal"))
        value_node = series.find(f"{_C}val")
        if value_node is None:
            value_node = series.find(f"{_C}yVal")
        values = _points(value_node)
        before, after = _affixes(series, value_node, chart_space)
        pairs = []
        for index in sorted(values):
            label = categories.get(index, "")
            shown = f"{before}{_number(values[index])}{after}"
            pairs.append(f"{label} {shown}".strip())
        if pairs:
            head = f"{name[0]}: " if name else ""
            lines.append(f"{head}{', '.join(pairs)}")
    if lines and not lines[0].startswith("Chart:"):
        lines.insert(0, "Chart:")
    return lines


def _texts(node: Any) -> list[str]:
    if node is None:
        return []
    return [v.text for v in node.iter(f"{_C}v") if v.text]


def _points(node: Any) -> dict[int, str]:
    """The cached points of a category or value reference, by index."""
    if node is None:
        return {}
    found: dict[int, str] = {}
    for point in node.iter(f"{_C}pt"):
        value = point.find(f"{_C}v")
        if value is not None and value.text is not None:
            found[int(point.get("idx", len(found)))] = value.text
    return found


def _affixes(series: Any, values: Any, chart_space: Any) -> tuple[str, str]:
    """What the chart writes before and after a value ("$", "M"), read from the data
    labels' number format or the values' own."""
    for node in (series, chart_space):
        labels = node.find(f".//{_C}dLbls")
        if labels is None:
            continue
        percent = labels.find(f"{_C}showPercent")
        if percent is not None and percent.get("val") in ("1", "true"):
            break  # a pie's labels show shares of the whole, not the values
        fmt = labels.find(f"{_C}numFmt")
        if fmt is not None:
            return _quoted(fmt.get("formatCode", ""))
    code = values.find(f".//{_C}formatCode") if values is not None else None
    if code is not None and code.text:
        return _quoted(code.text)
    return "", ""


def _quoted(code: str) -> tuple[str, str]:
    """'"$"#,##0.0"M"' -> ("$", "M"); a format that ends in % keeps it."""
    parts = _QUOTED.findall(code)
    stripped = code.strip()
    before = parts[0] if parts and stripped.startswith('"') else ""
    after = parts[-1] if parts and stripped.endswith('"') else ""
    if not after and stripped.endswith("%"):
        after = "%"
    return before, after


def _number(raw: str) -> str:
    try:
        value = float(raw)
    except ValueError:
        return raw
    if value.is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")
