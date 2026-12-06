"""The looks a generated document can take: a palette and a pair of fonts each.

Every colour a document uses comes from its theme: titles and chart series, table
headers, card fills. A chart's series run through `series` in order, so the first
series of every chart in a document is the same colour.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from offline_analyzer.authoring.spec import ThemeName


@dataclass(frozen=True)
class Theme:
    name: str
    #: Titles, cover and section backgrounds, table headers.
    primary: str
    #: Sub-headings, the second colour of a cover.
    secondary: str
    #: The one thing to look at: a highlighted column, a number's arrow, rules.
    accent: str
    #: Body text.
    dark: str
    #: Captions, footers, labels.
    muted: str
    #: Card and zebra-row fills.
    light: str
    #: Chart series, in order.
    series: tuple[str, ...]
    heading_font: str = "Segoe UI Semibold"
    body_font: str = "Segoe UI"
    #: Rises and falls in a KPI's change.
    good: str = "1E8449"
    bad: str = "C0392B"
    grid: str = "D5D8DC"


THEMES: dict[str, Theme] = {
    "ocean": Theme(
        "ocean",
        "1F4E79",
        "2E75B6",
        "F2A541",
        "1B2631",
        "5D6D7E",
        "EAF2F8",
        ("1F4E79", "2E86C1", "F2A541", "48C9B0", "8E44AD", "E74C3C"),
    ),
    "forest": Theme(
        "forest",
        "1E5631",
        "4C9A2A",
        "E9B44C",
        "1C2833",
        "566573",
        "EEF6EA",
        ("1E5631", "4C9A2A", "E9B44C", "7FB77E", "2E86AB", "C0392B"),
    ),
    "sunset": Theme(
        "sunset",
        "A93226",
        "E67E22",
        "2E4053",
        "1C2833",
        "616A6B",
        "FDF2E9",
        ("A93226", "E67E22", "F4D03F", "2E4053", "1ABC9C", "8E44AD"),
    ),
    "graphite": Theme(
        "graphite",
        "2C3E50",
        "16A085",
        "F39C12",
        "17202A",
        "5F6A6A",
        "EEF1F4",
        ("2C3E50", "16A085", "F39C12", "8E44AD", "2980B9", "C0392B"),
    ),
    "royal": Theme(
        "royal",
        "3D2C8D",
        "6C5CE7",
        "F5B041",
        "1B1B3A",
        "5B5B7A",
        "F0EEFC",
        ("3D2C8D", "6C5CE7", "00B894", "F5B041", "E17055", "0984E3"),
    ),
    "teal": Theme(
        "teal",
        "0E6E6E",
        "17A2B8",
        "F6AE2D",
        "17202A",
        "566573",
        "E8F6F6",
        ("0E6E6E", "17A2B8", "F6AE2D", "F26419", "33658A", "86BBD8"),
    ),
    "berry": Theme(
        "berry",
        "7B1E4B",
        "C2185B",
        "00897B",
        "211A1E",
        "6D5D66",
        "FBEAF1",
        ("7B1E4B", "C2185B", "F48FB1", "00897B", "FFB300", "5E35B1"),
        heading_font="Georgia",
    ),
    "sand": Theme(
        "sand",
        "5D4524",
        "A47148",
        "2F6F8F",
        "2B2118",
        "6E6259",
        "F7F1E8",
        ("5D4524", "A47148", "2F6F8F", "D9A441", "7A9E7E", "B5523B"),
        heading_font="Georgia",
    ),
}


def theme(name: ThemeName | str, *, rtl: bool = False) -> Theme:
    """The theme; for Arabic, headings in Segoe UI: Georgia has no Arabic letters."""
    chosen = THEMES.get(name, THEMES["ocean"])
    if rtl and chosen.heading_font == "Georgia":
        return replace(chosen, heading_font="Segoe UI Semibold")
    return chosen


def series_color(theme: Theme, index: int) -> str:
    return theme.series[index % len(theme.series)]


def rgb(value: str) -> Any:
    """A hex colour ("1F4E79") as python-pptx's colour value."""
    from pptx.dml.color import RGBColor

    return RGBColor.from_string(value)  # type: ignore[no-untyped-call]


def on(fill: str) -> str:
    """Text colour that reads on `fill`: white on dark, near-black on light."""
    red, green, blue = (int(fill[i : i + 2], 16) / 255 for i in (0, 2, 4))
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return "FFFFFF" if luminance < 0.55 else "1B1B1B"
