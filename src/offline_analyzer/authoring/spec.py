"""What a generated document is made of: the spec the design engine draws.

A deck is a list of slides, each one layout ("chart", "kpis", "timeline" ...) with the
fields that layout uses; a Word or PDF document is a list of blocks ("heading",
"chart", "callout" ...). Every object is flat -- one type with optional fields rather
than a union of types -- so the local model can be held to it with a JSON schema, and
so a spec written by hand reads the same as one written by the model.

The models accept what is close enough and leave judging to `problems` (what is wrong
with a spec) and `repaired` (the same spec with what can be fixed, fixed): a chart
with one value too many is a chart worth drawing, not a reason to fail the document.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Format = Literal["pptx", "docx", "pdf"]
Kind = Literal[
    "deck",
    "report",
    "proposal",
    "policy",
    "memo",
    "letter",
    "minutes",
    "contract",
    "invoice",
    "one_pager",
    "brochure",
]
ThemeName = Literal["ocean", "forest", "sunset", "graphite", "royal", "teal", "berry", "sand"]
ChartType = Literal[
    "column", "bar", "stacked_column", "stacked_bar", "line", "area", "pie", "doughnut"
]
SlideLayout = Literal[
    "section",
    "agenda",
    "bullets",
    "two_column",
    "chart",
    "kpis",
    "table",
    "timeline",
    "process",
    "comparison",
    "quote",
    "closing",
]
BlockType = Literal[
    "heading",
    "paragraph",
    "bullets",
    "callout",
    "kpis",
    "chart",
    "table",
    "quote",
    "timeline",
    "key_values",
    "columns",
    "signatures",
    "page_break",
]
Tone = Literal["info", "success", "warning", "danger"]

#: Most bullets one slide holds before it reads as a wall of text.
MAX_BULLETS = 6
#: Most points a chart category axis holds before its labels collide.
MAX_CATEGORIES = 12
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
#: Signs and words that make a KPI's change a fall or a rise (English and Arabic).
_FALL_MARKS = ("-", chr(0x2212), chr(0x25BC))
_RISE_MARKS = ("+", chr(0x25B2))
_FALLING = re.compile(
    r"\b(?:down|fell|fall|lower|decreas\w*|drop\w*|declin\w*|less)\b"
    "|انخفاض|تراجع|هبوط"
)
_RISING = re.compile(
    r"\b(?:up|rose|rise|grew|growth|higher|increas\w*|more)\b"
    "|زيادة|ارتفاع|نمو"
)


class _Spec(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Series(_Spec):
    name: str = ""
    values: list[float] = Field(default_factory=list)

    @field_validator("values", mode="before")
    @classmethod
    def _numbers(cls, raw: object) -> object:
        """ "4.2M", "36%", "1,200" -> numbers; what is not a number becomes 0."""
        if not isinstance(raw, list):
            return raw
        return [as_number(value) for value in raw]


class Chart(_Spec):
    type: ChartType = "column"
    title: str = ""
    categories: list[str] = Field(default_factory=list)
    series: list[Series] = Field(default_factory=list)
    #: Shown with the values: "$", "€", "£" before them; "%", "M", "k", " t" after.
    unit: str = ""
    #: Decimals shown; None: as many as the values need, at most one.
    decimals: int | None = None

    @field_validator("categories", mode="before")
    @classmethod
    def _labels(cls, raw: object) -> object:
        return [str(item) for item in raw] if isinstance(raw, list) else raw


class Kpi(_Spec):
    value: str = ""
    label: str = ""
    #: "+12% vs 2025", "-3 pts": its sign sets the arrow and colour.
    change: str = ""

    def trend(self) -> tuple[str, str]:
        """("up" | "down" | "", the change without its sign): a sign, an arrow, a figure
        first or a word of direction makes a trend; "of 64 total" or "absorbed in
        fit-out" is context and gets no arrow."""
        text = self.change.strip()
        if text.startswith(_FALL_MARKS):
            return "down", text.lstrip("".join(_FALL_MARKS) + " ").strip()
        if text.startswith(_RISE_MARKS):
            return "up", text.lstrip("".join(_RISE_MARKS) + " ").strip()
        lower = text.lower()
        if _FALLING.search(lower):
            return "down", text
        if text[:1].isdigit() or _RISING.search(lower):
            return "up", text
        return "", text


class Table(_Spec):
    columns: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    #: The last row is a total: drawn bold, with a line above it.
    total_row: bool = False

    @field_validator("rows", mode="before")
    @classmethod
    def _cells(cls, raw: object) -> object:
        if not isinstance(raw, list):
            return raw
        return [[_cell(c) for c in row] if isinstance(row, list) else [_cell(row)] for row in raw]


class Event(_Spec):
    date: str = ""
    title: str = ""
    text: str = ""


class Step(_Spec):
    title: str = ""
    text: str = ""


class Column(_Spec):
    heading: str = ""
    bullets: list[str] = Field(default_factory=list)


class Pair(_Spec):
    label: str = ""
    value: str = ""


class Slide(_Spec):
    layout: SlideLayout = "bullets"
    title: str = ""
    subtitle: str = ""
    bullets: list[str] = Field(default_factory=list)
    #: The one line to take away: under a chart, a table, the cards.
    note: str = ""
    chart: Chart | None = None
    kpis: list[Kpi] = Field(default_factory=list)
    table: Table | None = None
    events: list[Event] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    #: two_column: two; comparison: two or three.
    columns: list[Column] = Field(default_factory=list)
    #: comparison: the column recommended (0-based), drawn in the accent colour.
    recommended: int | None = None
    quote: str = ""
    attribution: str = ""
    speaker_notes: str = ""


class Block(_Spec):
    type: BlockType = "paragraph"
    text: str = ""
    #: heading: 1-3.
    level: int = 1
    items: list[str] = Field(default_factory=list)
    ordered: bool = False
    title: str = ""
    tone: Tone = "info"
    chart: Chart | None = None
    caption: str = ""
    table: Table | None = None
    kpis: list[Kpi] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    pairs: list[Pair] = Field(default_factory=list)
    columns: list[Column] = Field(default_factory=list)
    attribution: str = ""


class DocumentSpec(_Spec):
    format: Format = "docx"
    kind: Kind = "report"
    language: Literal["en", "ar"] = "en"
    theme: ThemeName = "ocean"
    title: str = ""
    subtitle: str = ""
    organization: str = ""
    author: str = ""
    date: str = ""
    #: memo / letter: who it goes to.
    recipient: str = ""
    slides: list[Slide] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)

    @property
    def is_deck(self) -> bool:
        """Drawn as slides: a PowerPoint, or a PDF made of slides."""
        return self.format == "pptx" or (self.format == "pdf" and bool(self.slides))

    @property
    def rtl(self) -> bool:
        return self.language == "ar"

    def charts(self) -> list[Chart]:
        found = [s.chart for s in self.slides if s.chart is not None]
        return found + [b.chart for b in self.blocks if b.chart is not None]

    def tables(self) -> list[Table]:
        found = [s.table for s in self.slides if s.table is not None]
        return found + [b.table for b in self.blocks if b.table is not None]


def as_number(value: object) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float):
        return float(value)
    match = _NUMBER.search(str(value))
    if match is None:
        return 0.0
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return 0.0


def _cell(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return "" if value is None else str(value)


# --- what is wrong, and what can be fixed --------------------------------------------


def chart_problems(chart: Chart, where: str) -> list[str]:
    found: list[str] = []
    if not chart.categories or not chart.series:
        return [f"{where}: the chart has no data"]
    for series in chart.series:
        if len(series.values) != len(chart.categories):
            found.append(
                f"{where}: series {series.name!r} has {len(series.values)} values for "
                f"{len(chart.categories)} categories"
            )
    if chart.type in ("pie", "doughnut") and len(chart.series) > 1:
        found.append(f"{where}: a {chart.type} chart shows one series, not {len(chart.series)}")
    if chart.type in ("pie", "doughnut") and any(v < 0 for v in chart.series[0].values):
        found.append(f"{where}: a {chart.type} chart cannot show negative values")
    if len(chart.categories) > MAX_CATEGORIES:
        found.append(f"{where}: {len(chart.categories)} categories is too many to read")
    return found


def problems(spec: DocumentSpec) -> list[str]:
    """What keeps this spec from making a good document, one line each."""
    found: list[str] = []
    if not spec.title.strip():
        found.append("the document has no title")
    if spec.format == "pptx" and not spec.slides:
        found.append("a presentation needs slides")
    if spec.format == "docx" and not spec.blocks:
        found.append("a Word document needs blocks")
    if spec.format == "pdf" and not (spec.slides or spec.blocks):
        found.append("a PDF needs slides or blocks")
    for n, slide in enumerate(spec.slides, 1):
        where = f"slide {n} ({slide.layout})"
        found.extend(_slide_problems(slide, where))
    for n, block in enumerate(spec.blocks, 1):
        where = f"block {n} ({block.type})"
        if block.type == "chart":
            if block.chart is None:
                found.append(f"{where}: no chart")
            else:
                found.extend(chart_problems(block.chart, where))
        if block.type == "table" and (block.table is None or not block.table.rows):
            found.append(f"{where}: no rows")
        if block.type in ("paragraph", "heading", "quote") and not block.text.strip():
            found.append(f"{where}: no text")
        if block.type == "bullets" and not block.items:
            found.append(f"{where}: no items")
        if block.type == "callout" and not (block.text.strip() or block.items):
            found.append(f"{where}: a callout with nothing in it")
    return found


def _slide_problems(slide: Slide, where: str) -> list[str]:
    found: list[str] = []
    needs = {
        "chart": slide.chart is not None,
        "kpis": bool(slide.kpis),
        "table": slide.table is not None and bool(slide.table.rows),
        "timeline": bool(slide.events),
        "process": bool(slide.steps),
        "comparison": len(slide.columns) >= 2,
        "two_column": len(slide.columns) >= 2 or len(slide.bullets) >= 2,
        "quote": bool(slide.quote.strip()),
        "agenda": bool(slide.bullets),
        "bullets": bool(slide.bullets),
    }
    if slide.layout in needs and not needs[slide.layout]:
        found.append(f"{where}: nothing to show")
    if slide.layout not in ("quote", "section", "closing") and not slide.title.strip():
        found.append(f"{where}: no title")
    if len(slide.bullets) > MAX_BULLETS + 2:
        found.append(f"{where}: {len(slide.bullets)} bullets")
    if slide.chart is not None:
        found.extend(chart_problems(slide.chart, where))
    return found


def repaired(spec: DocumentSpec) -> DocumentSpec:
    """The spec with what can be fixed without guessing, fixed: chart values cut or
    padded to their categories, a pie with one series, empty slides and blocks
    dropped, too many bullets cut, a layout that lacks its content turned into one
    that has it, a card's change that says nothing ("+", "+0") cleared, a callout's
    title not said twice."""
    fixed = spec.model_copy(deep=True)
    for chart in fixed.charts():
        _repair_chart(chart)
    for table in fixed.tables():
        _repair_table(table)
    for kpi in [k for s in fixed.slides for k in s.kpis] + [
        k for b in fixed.blocks for k in b.kpis
    ]:
        # "+0", "0%", "+" say nothing changed: the card shows no arrow. Words stay
        # ("New measure", "target").
        if kpi.change and not re.search(r"[1-9]|[^\W\d_]", kpi.change):
            kpi.change = ""
    for slide in fixed.slides:
        slide.events = in_date_order(slide.events)
    for block in fixed.blocks:
        block.events = in_date_order(block.events)
    slides = [kept for slide in fixed.slides if (kept := _repair_slide(slide)) is not None]
    fixed.slides = slides
    blocks = []
    for block in fixed.blocks:
        if block.type == "chart" and (block.chart is None or not block.chart.series):
            continue
        if block.type == "table" and (block.table is None or not block.table.rows):
            continue
        if block.type in ("paragraph", "heading", "quote") and not block.text.strip():
            continue
        if block.type == "bullets" and not block.items:
            continue
        if block.type == "callout" and not (block.text.strip() or block.items):
            # The model names the box and leaves it empty: its name is what it says.
            if not block.title.strip():
                continue
            block.text, block.title = block.title, ""
        if block.type == "callout" and block.title.strip():
            # "Decision for the Board" over "Decision for the Board: Approve ...".
            said = re.match(
                re.escape(block.title.strip()) + r"\s*[:.\-\u2013\u2014]\s*", block.text
            )
            if said and block.text[said.end() :].strip():
                block.text = block.text[said.end() :]
        blocks.append(block)
    # A page break at the end makes an empty last page; two in a row, an empty page.
    while blocks and blocks[-1].type == "page_break":
        blocks.pop()
    fixed.blocks = [
        b
        for n, b in enumerate(blocks)
        if not (b.type == "page_break" and (n == 0 or blocks[n - 1].type == "page_break"))
    ]
    if not fixed.title.strip():
        first = next((s.title for s in fixed.slides if s.title.strip()), "")
        first = first or next((b.text for b in fixed.blocks if b.type == "heading"), "")
        fixed.title = first or "Untitled"
    return fixed


_TOTAL = re.compile(r"total|sum|overall|grand|المجموع|إجمالي", re.IGNORECASE)


def _repair_table(table: Table) -> None:
    """A table marked as ending in a total whose last row is not one is not drawn as
    one: the model sets the flag and leaves the total out."""
    if table.total_row and table.rows:
        first = table.rows[-1][0] if table.rows[-1] else ""
        table.total_row = bool(_TOTAL.search(first))


_MONTH_WORDS = [
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
]  # fmt: skip
#: Arabic month names, Levantine and Egyptian, the two-word ones first.
_ARABIC_MONTHS = [
    ("تشرين الأول", 10),
    ("تشرين الثاني", 11),
    ("كانون الأول", 12),
    ("كانون الثاني", 1),
    ("شباط", 2),
    ("آذار", 3),
    ("نيسان", 4),
    ("أيار", 5),
    ("حزيران", 6),
    ("تموز", 7),
    ("آب", 8),
    ("أيلول", 9),
    ("يناير", 1),
    ("فبراير", 2),
    ("مارس", 3),
    ("أبريل", 4),
    ("مايو", 5),
    ("يونيو", 6),
    ("يوليو", 7),
    ("أغسطس", 8),
    ("سبتمبر", 9),
    ("أكتوبر", 10),
    ("نوفمبر", 11),
    ("ديسمبر", 12),
]


def _event_date(text: str) -> tuple[int, int, int] | None:
    """(year, month, day) of "14 Sep 2026", "Jan 2027", "Q3 2026", "2026-03-10" or
    "14 أيلول 2026"; None without a year and a month."""
    lower = text.lower()
    iso = re.search(r"\b((?:19|20)\d\d)-(\d\d)(?:-(\d\d))?\b", lower)
    if iso:
        return int(iso.group(1)), int(iso.group(2)), int(iso.group(3) or 0)
    year = re.search(r"\b(?:19|20)\d\d\b", lower)
    if year is None:
        return None
    month = next(
        (n + 1 for w in re.findall(r"[a-z]{3,}", lower) for n, m in enumerate(_MONTH_WORDS)
         if w.startswith(m) and (len(w) == 3 or w in _FULL_MONTHS or w == "sept")),
        None,
    )  # fmt: skip
    if month is None:
        month = next((n for name, n in _ARABIC_MONTHS if name in text), None)
    quarter = re.search(r"\bq([1-4])\b", lower)
    if month is None and quarter is not None:
        month = (int(quarter.group(1)) - 1) * 3 + 1
    if month is None:
        return None
    day = re.search(r"(?<!\w)([0-3]?\d)(?!\d)", re.sub(r"(?:19|20)\d\d", " ", lower))
    return int(year.group(0)), month, int(day.group(1)) if day else 0


_FULL_MONTHS = {
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december",
}  # fmt: skip


def in_date_order(events: list[Event]) -> list[Event]:
    """A timeline oldest first, when every event's date has a year and a month (the
    model listed hub openings, then the inductions three weeks before them); left as
    written otherwise ("Phase 1", "Week 3")."""
    dates = [_event_date(e.date) for e in events]
    if len(events) < 2 or any(d is None for d in dates):
        return events
    order = sorted(range(len(events)), key=lambda n: dates[n] or (0, 0, 0))
    return [events[n] for n in order]


def _repair_chart(chart: Chart) -> None:
    chart.categories = [c for c in chart.categories][:MAX_CATEGORIES]
    count = len(chart.categories)
    chart.series = [s for s in chart.series if s.values]
    for series in chart.series:
        values = series.values[:count]
        series.values = values + [0.0] * (count - len(values))
    if chart.type in ("pie", "doughnut"):
        chart.series = chart.series[:1]
        if chart.series and any(v < 0 for v in chart.series[0].values):
            chart.type = "column"
    kinds = [_unit_kind(s.name) for s in chart.series]
    named = [k for k in kinds if k]
    if len(set(named)) > 1:
        # "Sales ($M)" and "Shrink (%)" on one axis: the shrink bars are slivers and the
        # axis means neither. The measure most series share stays (the first on a tie),
        # and the series that name no unit.
        kept = max(dict.fromkeys(named), key=named.count)
        chart.series = [s for s, k in zip(chart.series, kinds, strict=True) if k in (kept, "")]
        if "/" in chart.unit:
            parts = [p.strip() for p in chart.unit.split("/")]
            chart.unit = next((p for p in parts if _unit_kind(f"({p})") == kept), parts[0])
    if chart.type in ("bar", "column", "line") and len(chart.series) > 1:
        # "Cafes" (1, 12) beside "Daily customers" (500, 5,000): bars no one can see,
        # on an axis that is not theirs.
        tops = [max((abs(v) for v in s.values), default=0.0) for s in chart.series]
        chart.series = [
            s for s, top in zip(chart.series, tops, strict=True) if top * 50 >= max(tops)
        ]
    many, few = len(chart.series), len(chart.categories)
    if chart.type in ("bar", "column") and few and few <= 3 and many >= 4 and many > few:
        # Seven cost items as series over two years: seven colours in two clumps.
        # Turned round, the items are the bars and the years the colours.
        chart.series, chart.categories = (
            [
                Series(name=c, values=[s.values[n] for s in chart.series])
                for n, c in enumerate(chart.categories)
            ],
            [s.name for s in chart.series],
        )


#: The unit a series name gives in brackets at its end: "Sales ($M)", "Shrink (%)".
_UNIT_IN_NAME = re.compile(r"\(([^()]*)\)\s*$")
_MONEY = re.compile(r"[$\u20ac\u00a3]|\b(?:usd|lbp|eur|gbp)\b", re.IGNORECASE)


def _unit_kind(name: str) -> str:
    """What a series measures, by the unit in its name: "percent", "money", a plain unit
    word ("t", "days"), or "" when the name gives none ("Sales (Beirut)", "(2025)")."""
    found = _UNIT_IN_NAME.search(name)
    if found is None:
        return ""
    unit = found.group(1).strip().lower()
    if "%" in unit:
        return "percent"
    if _MONEY.search(unit):
        return "money"
    if unit in ("t", "tonnes", "kg", "days", "hours", "h", "min", "minutes", "pts", "people"):
        return unit
    return ""


def _repair_slide(slide: Slide) -> Slide | None:
    if slide.layout == "chart" and (slide.chart is None or not slide.chart.series):
        slide.layout = "bullets"
    if slide.layout == "table" and (slide.table is None or not slide.table.rows):
        slide.layout = "bullets"
    if slide.layout == "kpis" and not slide.kpis:
        slide.layout = "bullets"
    if slide.layout == "timeline" and not slide.events:
        slide.layout = "bullets"
    if slide.layout == "process" and not slide.steps:
        slide.layout = "bullets"
    if slide.layout == "comparison" and len(slide.columns) < 2:
        slide.layout = "two_column" if len(slide.columns) == 1 else "bullets"
        if len(slide.columns) == 1:
            slide.bullets = slide.bullets or slide.columns[0].bullets
            slide.columns = []
    if slide.layout == "two_column" and len(slide.columns) < 2 and len(slide.bullets) < 2:
        slide.layout = "bullets"
    if slide.layout == "quote" and not slide.quote.strip():
        slide.layout = "bullets"
    if slide.layout in ("bullets", "agenda") and not slide.bullets:
        if not slide.title.strip():
            return None
        slide.layout = "section"
    slide.bullets = slide.bullets[: MAX_BULLETS + 2]
    slide.kpis = slide.kpis[:6]
    slide.events = slide.events[:7]
    slide.steps = slide.steps[:6]
    slide.columns = slide.columns[:3]
    return slide
