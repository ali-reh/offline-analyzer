"""Edits as small operations, applied by code.

A small local model rewriting a whole document drifts: it drops sections, renames
things, changes what it was not asked to. So an edit is a short list of operations --
`{"op": "set_size", "scope": "body", "delta": 1}` -- read by rules or written by the
model, checked here, and applied to the state by code. What is not asked for cannot
change.

`apply_ops` returns the changed state and one plain line per operation done ("Body
text 10.5 -> 11.5 pt"), and the operations it could not do, with why. `fit_pages`,
`undo`, `rewrite` and `condense` need more than the state (the page count, the history,
the model): `apply_ops` leaves them to the builder (builder/service.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from offline_analyzer.builder.state import (
    LINE_HEIGHT_RANGE,
    MARGIN_RANGE,
    PLACEHOLDER,
    SIZE_RANGE,
    Align,
    BulletStyle,
    DocState,
    Entry,
    Pair,
    Section,
    SectionKind,
    TableChart,
    find_section,
    get_text,
    set_text,
    slug,
    walk_texts,
)

OpName = Literal[
    "set_font",
    "set_size",
    "set_emphasis",
    "set_spacing",
    "set_margins",
    "set_page",
    "set_columns",
    "set_align",
    "set_bullets",
    "set_dividers",
    "set_accent",
    "add_section",
    "remove_section",
    "rename_section",
    "move_section",
    "set_section_column",
    "set_inline",
    "set_text",
    "replace_text",
    "add_item",
    "remove_item",
    "add_entry",
    "remove_entry",
    "update_entry",
    "set_header",
    "set_field",
    "set_name",
    "fit_pages",
    "undo",
    "rewrite",
    "condense",
    "rewrite_section",
    "translate",
    "format",
    "remove_line",
    "fill_page",
    "note",
    "add_chart",
    "remove_chart",
]
OP_NAMES: tuple[str, ...] = OpName.__args__  # type: ignore[attr-defined]
#: Done by the builder, not by apply_ops.
META_OPS = frozenset(
    {"fit_pages", "undo", "rewrite", "condense", "rewrite_section", "translate", "fill_page"}
)


class Op(BaseModel):
    """One operation. Flat -- one type with optional fields -- so a small model can be
    held to it with a JSON schema."""

    model_config = ConfigDict(extra="ignore")

    op: OpName
    #: "all", "body", "headings", "title", or a section's id or title.
    scope: str | None = None
    #: The section an operation works on, by id or title.
    section: str | None = None
    family: str | None = None
    size: float | None = None
    #: Points (sizes, spacing) or centimetres (margins) to add; negative to take away.
    delta: float | None = None
    bold: bool | None = None
    italic: bool | None = None
    upper: bool | None = None
    #: set_spacing: "line", "paragraph", "section", or "all".
    what: str | None = None
    value: float | None = None
    #: set_margins: "all", "top", "bottom", "left", "right", "sides" (left and right).
    side: str | None = None
    page_size: str | None = None
    orientation: str | None = None
    columns: int | None = None
    align: str | None = None
    bullet: str | None = None
    on: bool | None = None
    color: str | None = None
    title: str | None = None
    kind: str | None = None
    text: str | None = None
    items: list[str] | None = None
    entry: dict[str, Any] | None = None
    index: int | None = None
    #: The item or entry meant, by some of its words.
    match: str | None = None
    #: move_section: "top", "bottom", "before", "after"; with before/after, `target`.
    position: str | None = None
    target: str | None = None
    find: str | None = None
    replace: str | None = None
    #: set_field: the placeholder's name ("full_name").
    field: str | None = None
    #: set_header: "title", "subtitle", "details".
    part: str | None = None
    pages: int | None = None
    steps: int | None = None
    instruction: str | None = None
    #: set_section_column: "main" or "side".
    column: str | None = None
    #: format: Word formatting rules (templates/word_format.py): {target, name, prop, value}.
    rules: list[dict[str, Any]] | None = None


@dataclass
class Applied:
    state: DocState
    #: One line per operation done.
    done: list[str] = field(default_factory=list)
    #: One line per operation that could not be done, with why.
    failed: list[str] = field(default_factory=list)
    #: fit_pages / undo / rewrite / condense: for the builder.
    meta: list[Op] = field(default_factory=list)


def parse_ops(raw: object) -> tuple[list[Op], list[str]]:
    """The operations in a model's reply (`{"ops": [...]}` or a bare list), each checked;
    and why each one that is not an operation was dropped."""
    if isinstance(raw, dict):
        raw = raw.get("ops", raw.get("operations", [raw] if "op" in raw else []))
    if not isinstance(raw, list):
        return [], ["the reply had no list of operations"]
    ops: list[Op] = []
    dropped: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            dropped.append(f"not an operation: {item!r}"[:120])
            continue
        if isinstance(item.get("op"), str):
            item = {**item, "op": _OP_ALIASES.get(item["op"].strip(), item["op"].strip())}
        if (
            item.get("op") == "remove_entry"
            and item.get("match") is None
            and item.get("index") is None
            and isinstance(item.get("entry"), dict)
        ):
            # The entry named by its own fields: {"entry": {"org": "Byblos Bank"}}.
            named = item["entry"].get("org") or item["entry"].get("title")
            if isinstance(named, str) and named.strip():
                item = {**item, "match": named}
        if item.get("op") in ("set_header", "set_name") and item.get("text") is None:
            for other in ("title", "subtitle", "headline", "name"):
                if isinstance(item.get(other), str):
                    item = {**item, "text": item[other]}
                    break
        if item.get("text") is None:
            # The new words under another name: "value", "new_text", "content".
            for other in ("new_text", "content", "value_text", "new_value", "words"):
                if isinstance(item.get(other), str):
                    item = {**item, "text": item[other]}
                    break
            else:
                if isinstance(item.get("value"), str):
                    item = {**item, "text": item["value"], "value": None}
        if item.get("op") == "set_text" and item.get("text") is None:
            # No new words given: what it meant is a rewrite of the section.
            item = {
                "op": "rewrite_section",
                "section": item.get("section"),
                "instruction": item.get("instruction"),
            }
        try:
            ops.append(Op.model_validate(item))
        except ValidationError as exc:
            dropped.append(f"{item.get('op', '?')}: {exc.errors()[0]['msg']}"[:160])
    return ops, dropped


#: What models call the operations instead.
_OP_ALIASES = {
    "change_font": "set_font",
    "font": "set_font",
    "font_size": "set_size",
    "change_size": "set_size",
    "resize": "set_size",
    "spacing": "set_spacing",
    "margins": "set_margins",
    "delete_section": "remove_section",
    "add_bullet": "add_item",
    "remove_bullet": "remove_item",
    "delete_item": "remove_item",
    "edit_text": "set_text",
    "replace": "replace_text",
    "fit": "fit_pages",
    "fit_to_pages": "fit_pages",
    "set_color": "set_accent",
    "accent": "set_accent",
    "fill": "set_field",
    "rewrite_text": "rewrite_section",
    "reword": "rewrite_section",
    "rephrase": "rewrite_section",
    "improve_text": "rewrite_section",
}


def apply_ops(state: DocState, ops: list[Op]) -> Applied:
    """`state` with `ops` applied in order, each on what the one before left. The state
    given is not changed."""
    current = state.model_copy(deep=True)
    result = Applied(current)
    for op in ops:
        if op.op in META_OPS:
            result.meta.append(op)
            continue
        try:
            line = _APPLY[op.op](current, op)
        except _Refused as why:
            result.failed.append(f"{op.op}: {why}")
            continue
        except (ValueError, ValidationError) as exc:
            result.failed.append(f"{op.op}: {_short(exc)}")
            continue
        if line:
            result.done.append(line)
    current.with_ids()
    return result


class _Refused(Exception):
    """An operation that cannot be done as asked; the message says why."""


def _short(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return str(exc.errors()[0]["msg"])
    return str(exc)[:160]


# --- typography and layout ---------------------------------------------------------

_SCOPES_ALL = {"all", "everything", "document", "whole", "text_all", None, ""}


def _clamp(value: float, low: float, high: float) -> float:
    return round(min(max(value, low), high), 2)


def _scope(state: DocState, scope: str | None) -> str:
    """ "all" | "body" | "headings" | "title" | a section id."""
    said = (scope or "all").strip().casefold()
    if said in _SCOPES_ALL:
        return "all"
    if said in ("body", "text", "body text", "paragraphs", "content"):
        return "body"
    if said in ("headings", "heading", "headers", "header titles", "section titles", "titles"):
        return "headings"
    if said in ("title", "name", "the name", "document title", "main title"):
        return "title"
    index = find_section(state, said)
    if index is None:
        raise _Refused(f"there is no section called {scope!r}")
    return state.sections[index].id


def _set_font(state: DocState, op: Op) -> str:
    family = (op.family or "").strip()
    if not family:
        raise _Refused("no font named")
    where = _scope(state, op.scope)
    t = state.typography
    if where == "all":
        before = t.body_font
        t.body_font, t.heading_font = family, None
        for section in state.sections:
            section.style.font = None
        return f"Font {before} -> {family} (everywhere)"
    if where == "body":
        before = t.body_font
        heading = t.headings
        t.body_font = family
        t.heading_font = heading if heading != family else None
        return f"Body font {before} -> {family}"
    if where in ("headings", "title"):
        before = t.headings
        t.heading_font = family
        return f"Heading font {before} -> {family}"
    section = _section_by_id(state, where)
    before = section.style.font or t.body_font
    section.style.font = family
    return f"{section.title or section.id} font {before} -> {family}"


def _new_size(before: float, op: Op) -> float:
    if op.size is not None:
        return _clamp(op.size, *SIZE_RANGE)
    if op.delta is not None:
        return _clamp(before + op.delta, *SIZE_RANGE)
    raise _Refused("no size or change of size given")


def _set_size(state: DocState, op: Op) -> str:
    where = _scope(state, op.scope)
    t = state.typography
    if where == "all":
        if op.size is not None:
            body = _clamp(op.size, *SIZE_RANGE)
            step = body - t.body_size
        else:
            step = op.delta if op.delta is not None else 0.0
            if not step:
                raise _Refused("no size or change of size given")
            body = _clamp(t.body_size + step, *SIZE_RANGE)
            step = body - t.body_size
        before = t.body_size
        t.body_size = body
        t.heading_size = _clamp(t.heading_size + step, *SIZE_RANGE)
        t.title_size = _clamp(t.title_size + step * 1.5, *SIZE_RANGE)
        for section in state.sections:
            if section.style.size is not None:
                section.style.size = _clamp(section.style.size + step, *SIZE_RANGE)
        return f"Font size {before:g} -> {body:g} pt (headings and title with it)"
    if where == "body":
        before = t.body_size
        t.body_size = _new_size(before, op)
        return f"Body text {before:g} -> {t.body_size:g} pt"
    if where == "headings":
        before = t.heading_size
        t.heading_size = _new_size(before, op)
        return f"Headings {before:g} -> {t.heading_size:g} pt"
    if where == "title":
        before = t.title_size
        t.title_size = _new_size(before, op)
        return f"Title {before:g} -> {t.title_size:g} pt"
    section = _section_by_id(state, where)
    before = section.style.size or t.body_size
    section.style.size = _new_size(before, op)
    return f"{section.title or section.id} text {before:g} -> {section.style.size:g} pt"


def _set_emphasis(state: DocState, op: Op) -> str:
    if op.bold is None and op.italic is None and op.upper is None:
        raise _Refused("neither bold, italic nor capitals said")
    where = _scope(state, op.scope)
    t = state.typography
    said = _emphasis_words(op)
    if where in ("headings",):
        if op.bold is not None:
            t.heading_bold = op.bold
        if op.italic is not None:
            t.heading_italic = op.italic
        if op.upper is not None:
            t.heading_upper = op.upper
        return f"Headings: {said}"
    if where == "title":
        if op.bold is not None:
            t.title_bold = op.bold
        return f"Title: {said}"
    if where in ("all", "body"):
        if op.bold is not None:
            t.body_bold = op.bold
        if op.italic is not None:
            t.body_italic = op.italic
        if op.upper is not None:
            t.heading_upper = op.upper
        return f"Body text: {said}"
    section = _section_by_id(state, where)
    if op.bold is not None:
        section.style.bold = op.bold
    if op.italic is not None:
        section.style.italic = op.italic
    return f"{section.title or section.id}: {said}"


def _emphasis_words(op: Op) -> str:
    words = []
    if op.bold is not None:
        words.append("bold" if op.bold else "not bold")
    if op.italic is not None:
        words.append("italic" if op.italic else "not italic")
    if op.upper is not None:
        words.append("capitals" if op.upper else "as written")
    return ", ".join(words)


def _set_spacing(state: DocState, op: Op) -> str:
    what = (op.what or "all").strip().casefold()
    t = state.typography
    done = []
    if what in ("line", "lines", "line_height", "line spacing", "all"):
        before = t.line_height
        if op.value is not None and what != "all":
            t.line_height = _clamp(op.value, *LINE_HEIGHT_RANGE)
        elif op.delta is not None:
            t.line_height = _clamp(
                before + op.delta * (0.03 if what == "all" else 1), *LINE_HEIGHT_RANGE
            )
        else:
            raise _Refused("no spacing value or change given")
        done.append(f"line height {before:g} -> {t.line_height:g}")
    if what in ("paragraph", "paragraphs", "all"):
        before = t.paragraph_spacing
        if op.value is not None and what != "all":
            t.paragraph_spacing = _clamp(op.value, 0, 48)
        elif op.delta is not None:
            t.paragraph_spacing = _clamp(before + op.delta, 0, 48)
        else:
            raise _Refused("no spacing value or change given")
        done.append(f"space after paragraphs {before:g} -> {t.paragraph_spacing:g} pt")
    if what in ("section", "sections", "all"):
        before = t.section_spacing
        if op.value is not None and what != "all":
            t.section_spacing = _clamp(op.value, 0, 72)
        elif op.delta is not None:
            t.section_spacing = _clamp(before + op.delta * (2 if what == "all" else 1), 0, 72)
        else:
            raise _Refused("no spacing value or change given")
        done.append(f"space before sections {before:g} -> {t.section_spacing:g} pt")
    if not done:
        raise _Refused(f"unknown spacing {op.what!r}")
    return "Spacing: " + "; ".join(done)


_SIDES = {
    "all": ("top", "bottom", "left", "right"),
    "sides": ("left", "right"),
    "left": ("left",),
    "right": ("right",),
    "top": ("top",),
    "bottom": ("bottom",),
    "vertical": ("top", "bottom"),
}


def _set_margins(state: DocState, op: Op) -> str:
    sides = _SIDES.get((op.side or "all").strip().casefold())
    if sides is None:
        raise _Refused(f"unknown side {op.side!r}")
    if op.value is None and op.delta is None:
        raise _Refused("no margin value or change given")
    layout = state.layout
    before = getattr(layout, f"margin_{sides[0]}")
    for side in sides:
        now = getattr(layout, f"margin_{side}")
        new = op.value if op.value is not None else now + (op.delta or 0)
        setattr(layout, f"margin_{side}", _clamp(new, *MARGIN_RANGE))
    after = getattr(layout, f"margin_{sides[0]}")
    which = "Margins" if sides == _SIDES["all"] else f"{' and '.join(sides).capitalize()} margin"
    return f"{which} {before:g} -> {after:g} cm"


def _set_page(state: DocState, op: Op) -> str:
    layout = state.layout
    done = []
    if op.page_size:
        size = {"a4": "A4", "letter": "Letter", "us letter": "Letter"}.get(
            op.page_size.strip().casefold()
        )
        if size is None:
            raise _Refused(f"only A4 and Letter pages, not {op.page_size!r}")
        layout.page_size = size  # type: ignore[assignment]
        done.append(f"page {size}")
    if op.orientation:
        turned = op.orientation.strip().casefold()
        if turned not in ("portrait", "landscape"):
            raise _Refused(f"unknown orientation {op.orientation!r}")
        layout.orientation = turned  # type: ignore[assignment]
        done.append(turned)
    if not done:
        raise _Refused("no page size or orientation given")
    return "Page: " + ", ".join(done)


#: In two columns, the sections that go to the side column by default.
SIDE_SECTIONS = (
    "contact",
    "skills",
    "languages",
    "certifications",
    "interests",
    "hobbies",
    "tools",
    "links",
    "awards",
)


def _set_columns(state: DocState, op: Op) -> str:
    count = op.columns or (int(op.value) if op.value else None)
    if count not in (1, 2):
        raise _Refused("one or two columns")
    before = state.layout.columns
    state.layout.columns = count  # type: ignore[assignment]
    if count == 2 and not any(s.column == "side" for s in state.sections):
        for section in state.sections:
            words = set(re.findall(r"[a-z]+", f"{section.id} {section.title}".casefold()))
            if words & set(SIDE_SECTIONS) or (section.kind == "pairs" and len(section.pairs) <= 6):
                section.column = "side"
        if not any(s.column == "side" for s in state.sections) and state.sections:
            state.sections[-1].column = "side"
    return f"Columns {before} -> {count}"


def _format(state: DocState, op: Op) -> str:
    """Any formatting Word has -- a page break after a section, Heading 1's look,
    underline, highlight, indents, spacing, page numbers, a footer's words -- kept with
    the document and put on its Word file each time it is drawn (render.write_docx)."""
    from offline_analyzer.templates import word_format

    titles = [s.title for s in state.sections]
    rules = word_format.from_model({"rules": op.rules or []}, titles)
    if not rules:
        raise _Refused("no formatting I could put on it")
    state.formats = word_format.merged(state.formats, rules)
    return "; ".join(word_format.describe(r) for r in rules)


_CHART_KINDS = {
    "bar": "bar", "bars": "bar", "column": "column", "columns": "column", "pie": "pie", "pi": "pie",
    "doughnut": "doughnut", "donut": "doughnut", "line": "line", "lines": "line",
}  # fmt: skip


#: Arabic-Indic digits, decimal and thousands marks, as their Latin ones.
_ARABIC_DIGITS = str.maketrans(
    {chr(0x0660 + n): str(n) for n in range(10)} | {chr(0x066B): ".", chr(0x066C): ","}
)


def chart_numbers(cells: list[str]) -> list[float | None]:
    """The number in each cell ("1,200,000", "25%", Arabic-Indic digits too), None where
    none."""
    out: list[float | None] = []
    for cell in cells:
        text = cell.translate(_ARABIC_DIGITS)
        found = re.search(r"-?\d[\d,]*(?:\.\d+)?", text)
        if found is None:
            out.append(None)
            continue
        value = float(found.group(0).replace(",", ""))
        if re.search(r"\b(?:million|m)\b|مليون", text, re.IGNORECASE):
            value *= 1_000_000
        out.append(value)
    return out


def chart_column(section: Section, kind: str) -> int | None:
    """The column a chart of `kind` is drawn from: one holding numbers in most rows -- for
    a pie, one of shares (%) when there is one."""
    table = section.table
    if table is None or not table.rows or len(table.columns) < 2:
        return None
    usable = []
    for index in range(1, len(table.columns)):
        cells = [row[index] if index < len(row) else "" for row in table.rows]
        numbers = [n for n in chart_numbers(cells) if n is not None]
        if len(numbers) >= max(2, len(cells) // 2):
            usable.append((index, any("%" in c for c in cells) or "%" in table.columns[index]))
    if not usable:
        return None
    if kind in ("pie", "doughnut"):
        shares = [i for i, percent in usable if percent]
        if shares:
            return shares[0]
    plain = [i for i, percent in usable if not percent]
    return (plain or [usable[0][0]])[0]


def shares_overflow(section: Section, column: int) -> float | None:
    """The total of a column of shares in % when it is more than one whole (a pie of
    "Muslims 60%, Christians 40%, Sunni 50%, Shia 25%" would be 175%), else None."""
    table = section.table
    if table is None:
        return None
    cells = [row[column] if column < len(row) else "" for row in table.rows]
    if not any("%" in c for c in cells):
        return None
    total = sum(n for n in chart_numbers(cells) if n is not None)
    return total if total > 105 else None


def _add_chart(state: DocState, op: Op) -> str:
    kind = _CHART_KINDS.get((op.kind or "column").casefold().strip(), "column")
    tables = [s for s in state.sections if s.kind == "table" and s.table is not None]
    if op.section:
        tables = [_section(state, op.section)]
    added, already = [], []
    for section in tables:
        column = chart_column(section, kind)
        if column is not None and any(
            c.type == kind and c.column == column for c in section.charts
        ):
            already.append(section.title or section.id)
            continue
        if column is None:
            continue
        if kind in ("pie", "doughnut") and (total := shares_overflow(section, column)):
            raise _Refused(
                f"the shares in {section.title!r} add up to {total:g}%, not one whole -- a pie "
                "would show them wrong (a bar chart shows them as they are)"
            )
        title = op.title or f"{section.title}"
        section.charts.append(TableChart(type=kind, title=title, column=column))  # type: ignore[arg-type]
        added.append(section.title or section.id)
    word = {"pie": "pie chart", "doughnut": "doughnut chart", "line": "line chart"}.get(
        kind, "bar chart"
    )
    if not added and already:
        # Nothing new: "make graphs" when every table has them (2026-11-09: said as "its
        # tables hold no column of numbers").
        return f"Every table already has a {word}"
    if not added:
        if not tables:
            raise _Refused(
                "a chart is drawn from a table of numbers, and this document has none -- "
                "ask me to add a table of the figures first"
            )
        raise _Refused("its tables hold no column of numbers to draw")
    word = {"pie": "pie chart", "doughnut": "doughnut chart", "line": "line chart"}.get(
        kind, "bar chart"
    )
    return f"Added a {word} of " + ", ".join(repr(a) for a in added)


def _remove_chart(state: DocState, op: Op) -> str:
    kind = _CHART_KINDS.get((op.kind or "").casefold().strip(), "")
    removed = 0
    for section in state.sections:
        if op.section and section is not _section(state, op.section):
            continue
        kept = [c for c in section.charts if kind and c.type != kind]
        removed += len(section.charts) - len(kept)
        section.charts = kept
    if not removed:
        raise _Refused("there is no chart to remove")
    return f"Removed {removed} chart{'s' if removed != 1 else ''}"


def _remove_line(state: DocState, op: Op) -> str:
    """ "remove the "Beirut" line": the one line that says it -- a line of the header, a
    paragraph, an item -- and nothing else. A line that only holds it among other words
    ("Azadea Street, Beirut") is not taken: said, so the person can say what they meant."""
    wanted = " ".join((op.match or "").split()).strip(" .,:;\"'“”").casefold()
    if not wanted:
        raise _Refused("which line? give its words")

    def same(text: str) -> bool:
        plain = re.sub(r"[*_]", "", " ".join(text.split())).strip(" .,:;").casefold()
        return plain == wanted

    header = state.header
    for n, detail in enumerate(header.details):
        if same(detail):
            header.details = header.details[:n] + header.details[n + 1 :]
            return f"Removed the line {detail!r}"
    if same(header.subtitle):
        removed, header.subtitle = header.subtitle, ""
        return f"Removed the line {removed!r}"
    for section in state.sections:
        for field_name in ("paragraphs", "items", "signers"):
            values = list(getattr(section, field_name))
            for n, value in enumerate(values):
                if same(value):
                    setattr(section, field_name, values[:n] + values[n + 1 :])
                    return f"Removed the line {value!r}"
    holding = [
        t
        for t in [*header.details, *(x for s in state.sections for x in [*s.paragraphs, *s.items])]
        if wanted in t.casefold() and len(t) < 120
    ]
    if holding:
        raise _Refused(
            f"no line is just {op.match!r}; it is part of {holding[0]!r} -- say what that line "
            "should say instead"
        )
    raise _Refused(f"no line says {op.match!r}")


def _set_inline(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    if section.kind != "list":
        raise _Refused(f"{section.title or section.id} is not a list")
    section.inline = True if op.on is None else op.on
    return f"{section.title or section.id}: " + (
        "on one line" if section.inline else "one item per line"
    )


def _set_section_column(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    column = (op.column or "side").strip().casefold()
    if column in ("side", "sidebar", "left", "right", "narrow"):
        section.column = "side"
    elif column in ("main", "wide", "body"):
        section.column = "main"
    else:
        raise _Refused(f"unknown column {op.column!r}")
    note = "" if state.layout.columns == 2 else " (shown when the layout has two columns)"
    return f"{section.title or section.id} -> {section.column} column{note}"


_ALIGNS = {"left": "left", "center": "center", "centre": "center", "middle": "center",
           "right": "right", "justify": "justify", "justified": "justify"}  # fmt: skip


def _set_align(state: DocState, op: Op) -> str:
    align = _ALIGNS.get((op.align or "").strip().casefold())
    if align is None:
        raise _Refused(f"unknown alignment {op.align!r}")
    where = _scope(state, op.scope)
    value: Align = align  # type: ignore[assignment]
    if where == "title":
        state.typography.title_align = value
        return f"Title aligned {align}"
    if where in ("all", "body"):
        state.typography.align = value
        if where == "all" and align != "justify":
            state.typography.title_align = value
        return f"Text aligned {align}"
    if where == "headings":
        for section in state.sections:
            section.style.align = value
        return f"Sections aligned {align}"
    section = _section_by_id(state, where)
    section.style.align = value
    return f"{section.title or section.id} aligned {align}"


_BULLET_WORDS = {
    "disc": "disc", "dot": "disc", "dots": "disc", "round": "disc", "bullet": "disc",
    "dash": "dash", "dashes": "dash", "hyphen": "dash", "hyphens": "dash",
    "circle": "circle", "circles": "circle", "hollow": "circle",
    "square": "square", "squares": "square",
    "arrow": "arrow", "arrows": "arrow",
    "check": "check", "checks": "check", "tick": "check", "ticks": "check", "checkmark": "check",
    "number": "number", "numbers": "number", "numbered": "number",
    "none": "none", "no": "none", "plain": "none",
}  # fmt: skip


def _set_bullets(state: DocState, op: Op) -> str:
    style = _BULLET_WORDS.get((op.bullet or "").strip().casefold())
    if style is None:
        raise _Refused(f"unknown bullet style {op.bullet!r}")
    before = state.typography.bullet
    chosen: BulletStyle = style  # type: ignore[assignment]
    state.typography.bullet = chosen
    return f"Bullets {before} -> {style}"


def _set_dividers(state: DocState, op: Op) -> str:
    on = True if op.on is None else op.on
    state.typography.dividers = on
    return "Lines under section headings " + ("on" if on else "off")


#: Colour words, as plain, quiet tones that print well.
COLORS = {
    "black": "#000000", "dark grey": "#404040", "dark gray": "#404040", "grey": "#595959",
    "gray": "#595959", "navy": "#1F3864", "dark blue": "#1F3864", "blue": "#2F5597",
    "light blue": "#5B9BD5", "teal": "#0E7C7B", "green": "#2E7D32", "dark green": "#1B5E20",
    "red": "#C00000", "dark red": "#8B0000", "maroon": "#800000", "burgundy": "#800020",
    "orange": "#C55A11", "purple": "#5B2C83", "violet": "#5B2C83", "brown": "#6D4C41",
    "gold": "#B8860B", "pink": "#AD1457",
    # Light ones, for behind a table's headings ("table header light grey").
    "light grey": "#D9D9D9", "light gray": "#D9D9D9", "light green": "#E2EFDA",
    "light yellow": "#FFF2CC", "light orange": "#FBE5D6", "light purple": "#E4DFEC",
    "pale blue": "#DEEAF6",
}  # fmt: skip


def colour(text: str | None) -> str | None:
    """A hex colour from a word ("navy") or a hex ("#1f3864"); None for none."""
    if text is None:
        return None
    said = text.strip().casefold()
    # Black is the plain look itself: an accent of black is no accent.
    if said in ("", "none", "no", "off", "black and white", "remove", "null", "black", "#000000"):
        return None
    if said in COLORS:
        return COLORS[said]
    found = re.fullmatch(r"#?([0-9a-f]{6})", said)
    if found:
        return f"#{found.group(1).upper()}"
    raise _Refused(f"not a colour I know: {text!r}")


def _set_accent(state: DocState, op: Op) -> str:
    scope = (op.scope or "").casefold()
    if scope in ("table", "table header", "tables"):
        # "table header light grey": behind the tables' rows of headings.
        was = state.typography.table_header_color
        state.typography.table_header_color = colour(op.color)
        return f"Table header {was or 'none'} -> {state.typography.table_header_color or 'none'}"
    if scope and scope not in ("all", "body", "text", "paragraphs", "headings", "title"):
        # "make the Terms section red": that section's text.
        section = _section(state, op.scope)
        section.style.color = colour(op.color)
        return f"{section.title or section.id}: colour {section.style.color or 'black'}"
    if scope in ("body", "text", "paragraphs"):
        # The body text's own colour: "text color grey", «النص رمادي».
        was = state.typography.text_color
        state.typography.text_color = colour(op.color)
        now = state.typography.text_color
        return f"Text colour {was or 'black'} -> {now or 'black'}"
    before = state.typography.accent
    state.typography.accent = colour(op.color)
    after = state.typography.accent
    if after is None:
        return "Colour removed: black text" if before else "No colour (already black)"
    return f"Accent colour {before or 'none'} -> {after}"


# --- structure ---------------------------------------------------------------------


def _section(state: DocState, ref: str | None) -> Section:
    if not ref:
        raise _Refused("no section named")
    index = find_section(state, ref)
    if index is None:
        raise _Refused(f"there is no section called {ref!r}")
    return state.sections[index]


def _section_by_id(state: DocState, section_id: str) -> Section:
    for section in state.sections:
        if section.id == section_id:
            return section
    raise _Refused(f"there is no section {section_id!r}")


_KINDS: dict[str, SectionKind] = {
    "text": "text", "paragraph": "text", "paragraphs": "text",
    "list": "list", "bullets": "list", "items": "list",
    "entries": "entries", "entry": "entries", "jobs": "entries", "timeline": "entries",
    "pairs": "pairs", "key_values": "pairs", "details": "pairs",
    "table": "table", "signature": "signature", "signatures": "signature",
}  # fmt: skip


def _unfilled_only(section: Section) -> bool:
    """A section holding nothing but placeholders never filled."""
    texts = [t for t in section.texts()[1:] if t.strip()]
    return all(
        PLACEHOLDER.fullmatch(t.strip()) or not PLACEHOLDER.sub("", t).strip() for t in texts
    )


def _add_section(state: DocState, op: Op) -> str:
    title = (op.title or op.section or "").strip()
    if not title:
        raise _Refused("the new section has no title")
    there = find_section(state, title)
    if there is not None and _same_title(state, title) and _unfilled_only(state.sections[there]):
        # The template's own section, never filled (a CV with no projects yet): the new one
        # takes its place.
        state.sections.pop(there)
    elif there is not None and _same_title(state, title):
        if op.items or op.text:
            # "add a Certifications section with PMP": the items go to the one there.
            return _add_item(state, op.model_copy(update={"section": title}))
        raise _Refused(f"there is already a section called {title!r}")
    kind = _KINDS.get((op.kind or "").strip().casefold(), "list" if op.items else "text")
    section = Section(id=slug(title), title=title, kind=kind)
    if op.items:
        if kind == "list":
            section.items = [i for i in op.items if i.strip()]
        else:
            section.paragraphs = [i for i in op.items if i.strip()]
    if op.text:
        if kind == "list":
            section.items.append(op.text)
        else:
            section.paragraphs.append(op.text)
    if op.entry and kind == "entries":
        section.entries.append(Entry.model_validate(op.entry))
    if re.search(
        r"--|^(?:it|this|that)\b|\b(?:to|in)\s+the\s+doc(?:ument)?\b", title, re.IGNORECASE
    ):
        # "add it to the doc -- add a new section" made a section called "It to the doc --
        # add a new" (2026-11-09).
        raise _Refused(f"{title!r} is no section title -- say what the section is about")
    if state.role == "template" and section.is_empty():
        placeholder = "{{" + (slug(title) or "details") + "}}"
        if kind == "list":
            section.items = [placeholder]
        elif kind == "text":
            section.paragraphs = [placeholder]
    _insert(state, section, op.position, op.target)
    return f"Added the section {title!r}"


def _same_title(state: DocState, title: str) -> bool:
    return any(s.title.strip().casefold() == title.strip().casefold() for s in state.sections)


def _insert(state: DocState, section: Section, position: str | None, target: str | None) -> None:
    where = (position or "bottom").strip().casefold()
    if where in ("top", "first", "start", "beginning"):
        state.sections.insert(0, section)
        return
    if where in ("before", "above", "after", "below") and target:
        index = find_section(state, target)
        if index is None:
            raise _Refused(f"there is no section called {target!r} to put it next to")
        state.sections.insert(index if where in ("before", "above") else index + 1, section)
        return
    state.sections.append(section)


def _remove_section(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.title or op.scope)
    state.sections.remove(section)
    return f"Removed the section {section.title or section.id!r}"


def _rename_section(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    new = (op.title or op.text or "").strip()
    if not new:
        raise _Refused("no new name given")
    before = section.title
    section.title = new
    return f"Renamed {before!r} -> {new!r}"


def _move_section(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    where = (op.position or "").strip().casefold()
    if where not in ("top", "bottom", "first", "last", "before", "above", "after", "below"):
        raise _Refused("say where: top, bottom, before or after a section")
    if where in ("before", "above", "after", "below"):
        if not op.target:
            raise _Refused("before or after which section?")
        target = _section(state, op.target)
        if target is section:
            raise _Refused("a section cannot move next to itself")
    state.sections.remove(section)
    _insert(state, section, {"first": "top", "last": "bottom"}.get(where, where), op.target)
    place = where if where not in ("before", "above", "after", "below") else f"{where} {op.target}"
    return f"Moved {section.title or section.id!r} {place}"


# --- words -------------------------------------------------------------------------


def _set_text(state: DocState, op: Op) -> str:
    """A section's text replaced: its paragraph `index` (the first by default), or the
    item / paragraph `match` names."""
    if op.text is None:
        raise _Refused("no new text given")
    section = _section(state, op.section or op.scope)
    field = "items" if section.kind == "list" else "paragraphs"
    values = list(getattr(section, field))
    index = _index(values, op)
    if index is None:
        if values and op.index is None and op.match is None and len(values) > 1:
            raise _Refused("which paragraph? the section has several")
        values = values or [""]
        index = 0
    before = values[index] if index < len(values) else ""
    if index >= len(values):
        values.append(op.text)
    else:
        values[index] = op.text
    setattr(section, field, values)
    return f"{section.title or section.id}: {_clip(before)!r} -> {_clip(op.text)!r}"


def _index(values: list[str], op: Op) -> int | None:
    if op.index is not None:
        index = op.index - 1 if op.index >= 1 else op.index
        if not -len(values) <= index < len(values) and values:
            raise _Refused(f"there is no number {op.index} (there are {len(values)})")
        return index % len(values) if values else 0
    if op.match:
        wanted = op.match.casefold().strip()
        for n, value in enumerate(values):
            if wanted in value.casefold():
                return n
        raise _Refused(f"nothing says {op.match!r} there")
    return None


def _clip(text: str, n: int = 50) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


_LITTLE_WORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "by",
        "is",
        "it",
        "as",
        "be",
    ]
)


def _replace_text(state: DocState, op: Op) -> str:
    find, new = op.find or "", op.replace if op.replace is not None else ""
    if not find.strip():
        raise _Refused("nothing to find")
    if len(find.strip()) < 2 or find.strip().casefold() in _LITTLE_WORDS:
        raise _Refused(f"{find!r} is too short to replace everywhere; say the whole phrase")
    written = found_as(state, find)
    if written is None:
        raise _Refused(f"{find!r} is not in the document")
    find = written
    pattern = re.compile(rf"(?<!\w){re.escape(find)}(?!\w)", re.IGNORECASE)
    only = _section(state, op.section).id if op.section else None
    count = 0
    for owner, name, index in walk_texts(state):
        if only is not None and not _inside(state, only, owner):
            continue
        text = get_text(owner, name, index)
        changed, n = pattern.subn(new, text)
        if n:
            set_text(owner, name, index, changed)
            count += n
    if not count:
        raise _Refused(f"{find!r} is not in the document")
    return f"Replaced {find!r} with {new!r} ({count} place{'s' if count != 1 else ''})"


_SMALL = frozenset({"and", "of", "the", "for", "in", "on", "at", "to", "a", "an", "&"})


def found_as(state: DocState, said: str) -> str | None:
    """`said` as the document writes it: the same words in any case ("computer science"
    -> "Computer Science"); an abbreviation by its initials ("cs" -> "Computer
    Science", "CCE" -> "Computer and Communication Engineering"); or the same words
    mistyped ("computer sciebnce"). None when the document does not have it."""
    import difflib

    words = said.strip(" .,'\"").split()
    if not words:
        return None
    texts = [get_text(o, n, i) for o, n, i in walk_texts(state)]
    exact = re.compile(rf"(?<!\w){re.escape(' '.join(words))}(?!\w)", re.IGNORECASE)
    for text in texts:
        hit = exact.search(text)
        if hit:
            return hit.group(0)
    if len(words) == 1 and 2 <= len(words[0]) <= 6 and words[0].isalpha():
        initials = words[0].casefold()
        for text in texts:
            tokens = re.findall(r"[^\W\d_]+|&", text)
            for start in range(len(tokens)):
                taken, letters = [], ""
                for token in tokens[start:]:
                    taken.append(token)
                    if token.casefold() not in _SMALL:
                        letters += token[0].casefold()
                    if len(letters) >= len(initials):
                        break
                if (
                    letters == initials
                    and tokens[start][:1].isupper()
                    and taken[-1].casefold() not in _SMALL
                ):
                    phrase = re.compile(r"\s+".join(re.escape(t) for t in taken))
                    hit = phrase.search(text)
                    if hit:
                        return hit.group(0)
    size = len(words)
    target = " ".join(words).casefold()
    best, best_ratio = None, 0.0
    for text in texts:
        tokens = text.split()
        for start in range(len(tokens) - size + 1):
            window = " ".join(tokens[start : start + size]).strip(".,;:")
            ratio = difflib.SequenceMatcher(None, window.casefold(), target).ratio()
            if ratio > best_ratio:
                best, best_ratio = window, ratio
    # Mistyped only: "computer sciebnce" (0.97), never another word ("senior" for
    # "junior" analyst is 0.86).
    return best if best is not None and best_ratio >= 0.9 and len(target) >= 5 else None


def _inside(state: DocState, section_id: str, owner: object) -> bool:
    for section in state.sections:
        if section.id != section_id:
            continue
        if owner is section or owner in section.entries or owner in section.pairs:
            return True
        if section.table is not None and (owner is section.table or owner in section.table.rows):
            return True
    return False


def _add_item(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    new = [i for i in (op.items or ([op.text] if op.text else [])) if i and i.strip()]
    if not new:
        raise _Refused("nothing to add")
    if section.kind == "entries":
        entry = (
            _entry_meant(section, op)
            if (op.match or op.index)
            else (section.entries[-1] if section.entries else None)
        )
        if entry is None:
            raise _Refused("which entry should get the point?")
        entry.bullets = [*entry.bullets, *new]
        return (
            f"{section.title}: added {', '.join(_clip(i, 30) for i in new)} "
            f"under {entry.title or entry.org}"
        )
    if section.kind == "pairs":
        for item in new:
            label, _, value = item.partition(":")
            section.pairs = [*section.pairs, Pair(label=label.strip(), value=value.strip())]
        return f"{section.title}: added {', '.join(_clip(i, 30) for i in new)}"
    field = "items" if section.kind in ("list",) else "paragraphs"
    if section.kind == "signature":
        field = "signers"
    values = list(getattr(section, field))
    if state.role == "document":
        # A list nobody filled ("{{certifications}}") gets its first real item: the gap
        # is closed, not kept beside it.
        gaps = [v for v in values if PLACEHOLDER.fullmatch(v.strip())]
        values = [v for v in values if v not in gaps]
        if state.fill is not None:
            names = {m.group(1) for g in gaps for m in PLACEHOLDER.finditer(g)}
            state.fill.missing = [m for m in state.fill.missing if m not in names]
    if op.position in ("top", "first"):
        values = new + values
    else:
        values.extend(new)
    setattr(section, field, values)
    return f"{section.title or section.id}: added {', '.join(_clip(i, 30) for i in new)}"


def _remove_item(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    if op.match is None and op.index is None and op.text:
        op = op.model_copy(update={"match": op.text})
    if section.kind == "entries":
        for entry in section.entries:
            for n, bullet in enumerate(entry.bullets):
                if op.match and op.match.casefold() in bullet.casefold():
                    entry.bullets = entry.bullets[:n] + entry.bullets[n + 1 :]
                    return f"{section.title}: removed {_clip(bullet)!r}"
        raise _Refused(f"nothing says {op.match!r} in {section.title}")
    if section.kind == "pairs":
        for pair in section.pairs:
            if op.match and op.match.casefold() in f"{pair.label} {pair.value}".casefold():
                section.pairs = [p for p in section.pairs if p is not pair]
                return f"{section.title}: removed {pair.label!r}"
        raise _Refused(f"nothing says {op.match!r} in {section.title}")
    field = (
        "items"
        if section.kind == "list"
        else "signers"
        if section.kind == "signature"
        else "paragraphs"
    )
    values = list(getattr(section, field))
    index = _index(values, op)
    if index is None:
        raise _Refused("which one? give its words or its number")
    gone = values.pop(index)
    setattr(section, field, values)
    return f"{section.title or section.id}: removed {_clip(gone)!r}"


def _entry_meant(section: Section, op: Op) -> Entry | None:
    if op.index is not None:
        n = op.index - 1 if op.index >= 1 else op.index
        if -len(section.entries) <= n < len(section.entries):
            return section.entries[n]
        return None
    wanted = (op.match or "").casefold().strip()
    for entry in section.entries:
        if wanted and wanted in " ".join(entry.texts()).casefold():
            return entry
    return None


def _add_entry(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    if op.entry is None:
        raise _Refused("no entry given")
    if section.kind != "entries":
        raise _Refused(f"{section.title} is not a list of entries")
    entry = Entry.model_validate(op.entry)
    if not any(t.strip() for t in entry.texts()):
        raise _Refused("the entry is empty")
    entries = list(section.entries)
    if op.position in ("top", "first"):
        entries.insert(0, entry)
    else:
        entries.append(entry)
    section.entries = entries
    return f"{section.title}: added {entry.title or entry.org}"


def _remove_entry(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    entry = _entry_meant(section, op)
    if entry is None:
        raise _Refused("which entry? give its title or number")
    section.entries = [e for e in section.entries if e is not entry]
    return f"{section.title}: removed {entry.title or entry.org}"


def _update_entry(state: DocState, op: Op) -> str:
    section = _section(state, op.section or op.scope)
    entry = _entry_meant(section, op)
    if entry is None:
        raise _Refused("which entry? give its title or number")
    if not op.entry:
        raise _Refused("nothing to change in it")
    changed = []
    for key, value in op.entry.items():
        if key in Entry.model_fields and value is not None:
            setattr(entry, key, value)
            changed.append(key)
    if not changed:
        raise _Refused("nothing to change in it")
    return f"{section.title}: {entry.title or entry.org} -- {', '.join(changed)} changed"


def _set_header(state: DocState, op: Op) -> str:
    part = (op.part or "title").strip().casefold()
    header = state.header
    if part in ("title", "name"):
        if op.text is None:
            raise _Refused("no text given")
        before, header.title = header.title, op.text
        return f"Title {_clip(before)!r} -> {_clip(op.text)!r}"
    if part in ("subtitle", "headline", "tagline"):
        if op.text is None:
            raise _Refused("no text given")
        before, header.subtitle = header.subtitle, op.text
        return f"Line under the title {_clip(before)!r} -> {_clip(op.text)!r}"
    if part in ("details", "contact", "contacts"):
        new = op.items if op.items is not None else ([op.text] if op.text else None)
        if new is None:
            raise _Refused("no details given")
        header.details = [d for d in new if d.strip()]
        return "Details: " + " | ".join(header.details)
    raise _Refused(f"unknown part {op.part!r}")


def _set_name(state: DocState, op: Op) -> str:
    new = (op.text or op.title or "").strip()
    if not new:
        raise _Refused("no name given")
    before, state.name = state.name, new
    return f"Document name {before!r} -> {new!r}"


def _set_field(state: DocState, op: Op) -> str:
    """A `{{field}}` given its value everywhere it is used."""
    name = (op.field or "").strip().strip("{} ")
    if not name:
        raise _Refused("no field named")
    value = op.text if op.text is not None else (op.replace or "")
    if not value.strip():
        raise _Refused(f"no value given for {{{{{name}}}}}")
    count = 0
    for owner, field_name, index in walk_texts(state):
        text = get_text(owner, field_name, index)
        changed, n = re.subn(r"\{\{\s*" + re.escape(name) + r"\s*\}\}", lambda _m: value, text)
        if n:
            set_text(owner, field_name, index, changed)
            count += n
    if not count:
        raise _Refused(f"there is no field {{{{{name}}}}}")
    if state.fill is not None:
        state.fill.missing = [m for m in state.fill.missing if m != name]
    return f"{{{{{name}}}}} = {_clip(value)!r}"


_APPLY = {
    "set_font": _set_font,
    "set_size": _set_size,
    "set_emphasis": _set_emphasis,
    "set_spacing": _set_spacing,
    "set_margins": _set_margins,
    "set_page": _set_page,
    "set_columns": _set_columns,
    "format": _format,
    "remove_line": _remove_line,
    "add_chart": _add_chart,
    "remove_chart": _remove_chart,
    "note": lambda state, op: op.text or "Nothing to change",
    "set_align": _set_align,
    "set_bullets": _set_bullets,
    "set_dividers": _set_dividers,
    "set_accent": _set_accent,
    "add_section": _add_section,
    "remove_section": _remove_section,
    "rename_section": _rename_section,
    "move_section": _move_section,
    "set_section_column": _set_section_column,
    "set_inline": _set_inline,
    "set_text": _set_text,
    "replace_text": _replace_text,
    "add_item": _add_item,
    "remove_item": _remove_item,
    "add_entry": _add_entry,
    "remove_entry": _remove_entry,
    "update_entry": _update_entry,
    "set_header": _set_header,
    "set_field": _set_field,
    "set_name": _set_name,
}


def unfilled(state: DocState) -> list[str]:
    """The placeholders still in a document's text."""
    return [m.group(1) for t in state.texts() for m in PLACEHOLDER.finditer(t)]
