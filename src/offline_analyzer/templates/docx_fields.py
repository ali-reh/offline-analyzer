"""Find the fields in a DOCX template, by its structure alone (TF7).

No model here. This reads the file's XML and returns every place a value is meant to
go, exactly enough for the filler (TF12) to find it again. Understanding what each
field means is the template profile's job (TF18).

What counts as a field, in the order each part is read:

- a Word content control (w:sdt), by its tag;
- a MERGEFIELD, written as w:fldSimple or as a complex field, shown as «Name»;
- a table that repeats: a header row over empty rows, or a row of placeholders under
  a header -- one field, a row per item;
- a run of list paragraphs that are each just a placeholder, like three
  "[Skill n]" bullets -- one field, a paragraph per item;
- {{placeholder}} and [Bracket] text, wherever it is;
- "Label: ____", with underscores, dots or underlined spaces as the blank;
- an empty table cell beside a label cell.

Word splits text into runs wherever formatting, spell-checking or an edit history
touched it, so "{{phone}}" is often three runs with a bookmark in between. Every
pattern is matched on a paragraph's whole text, never run by run, so a split
placeholder is found once and not as fragments.
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from offline_analyzer.core.models import (
    FieldKind,
    FieldLocation,
    FieldPart,
    MarkerStyle,
    TemplateField,
)

if TYPE_CHECKING:
    from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_PARTS = re.compile(r"word/(document|header\d+|footer\d+)\.xml")

PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
BRACKET = re.compile(r"\[([^\[\]{}]+)\]")
#: "Label: ____", "Label:____", "Label: ......" -- one match per blank, so two on a
#: line ("Nationality: ____   Gender: ____") are two fields.
BLANK = re.compile(
    r"(?P<label>[^\s:_.\u2026][^:_\u2026]*?)\s*:\s*(?P<blank>_{3,}|\.{4,}|\u2026{2,})"
)
MERGEFIELD = re.compile(r"MERGEFIELD\s+\"?([^\s\"\\]+)")
#: The words before a bracket that name it: "Date of birth: [DD/MM/YYYY]".
_LABEL_BEFORE = re.compile(r"([^\s:\[\]{}][^:\[\]{}]*?)\s*:\s*$")
_DATE_HINT = re.compile(r"^(?:dd|mm|yyyy|yy|d|m)(?:[/.\- ](?:dd|mm|yyyy|yy|d|m)){1,2}$", re.I)
_DATE_WORDS = re.compile(r"date|born|birth|dob|تاريخ", re.I)
_SIGNATURE = re.compile(r"signature|sign here|signed by|توقيع", re.I)
_NUMBERING = re.compile(r"^\s*(?:\d+[.)]|[ivx]+[.)])\s*", re.I)
_TRAILING_NUMBER = re.compile(r"[\s_]*\d+$")
_PATH_PARAGRAPH = re.compile(r"p\[(\d+)\]")
_PATH_CELL = re.compile(r"tbl\[(\d+)\]/tr\[(\d+)\]/tc\[(\d+)\]")
_PATH_CONTROL = re.compile(r"sdt\[(\d+)\]")
_BLANK_CHARS = set(" \t" + chr(0xA0) + chr(0x2007) + chr(0x202F))


def _q(tag: str) -> str:
    return f"{{{W}}}{tag}"


def slug(text: str) -> str:
    """A field key from what the template shows: "Full Name" -> "full_name". Any
    script's letters are kept, so an Arabic label keeps its own key."""
    text = _NUMBERING.sub("", unicodedata.normalize("NFKC", text)).casefold()
    return re.sub(r"[^\w]+", "_", text).strip("_")


def _readable(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


# --- reading the XML -------------------------------------------------------------


@dataclass
class _Paragraph:
    element: etree._Element
    index: int
    text: str
    style: str
    #: (table, row, grid column) of the innermost cell it is in, or None.
    cell: tuple[int, int, int] | None
    heading: str
    consumed: bool = False


@dataclass
class _Cell:
    element: etree._Element
    row: int
    column: int  # grid column, merges counted
    text: str
    #: A cell merged into the one above it (vMerge continue). Its text is the
    #: merge's, so a label merged down two rows labels both.
    continued: bool
    nested: bool
    paragraphs: list[_Paragraph] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.text.strip() and not self.nested and not self.continued


@dataclass
class _Table:
    index: int
    heading: str
    rows: list[list[_Cell]]

    def header(self) -> list[_Cell] | None:
        """The first row, when every cell of it has text and none is a blank: the
        columns' names."""
        first = self.rows[0] if self.rows else []
        if len(first) < 2 or any(not c.text.strip() or BLANK.search(c.text) for c in first):
            return None
        if any(
            PLACEHOLDER.fullmatch(c.text.strip()) or BRACKET.fullmatch(c.text.strip())
            for c in first
        ):
            return None
        return first

    def column_header(self, row: int, column: int) -> str:
        header = self.header()
        if header is None or row == 0:
            return ""
        return next((c.text.strip() for c in header if c.column == column), "")


@dataclass
class _Hit:
    """One place a field sits, before places with the same key are joined."""

    key: str
    label: str
    kind: FieldKind
    location: FieldLocation
    leave_blank: bool = False
    columns: list[str] = field(default_factory=list)
    #: What could tell this label apart from the same label elsewhere: its column's
    #: header, else the heading above its table. Used only if the label repeats.
    qualifier: str = ""


class _Part:
    def __init__(self, name: str, root: etree._Element) -> None:
        self.name = name
        self.root = root
        self.kind = (
            FieldPart.HEADER
            if "header" in name
            else FieldPart.FOOTER
            if "footer" in name
            else FieldPart.BODY
        )
        self.paragraphs: list[_Paragraph] = []
        self.tables: list[_Table] = []
        self._read()

    def where(self, paragraph: _Paragraph | None = None, in_table: bool = False) -> FieldPart:
        if self.kind is FieldPart.BODY and (in_table or (paragraph and paragraph.cell)):
            return FieldPart.TABLE
        return self.kind

    def position(self, path: str) -> int:
        """Which paragraph of this part a location's path points into, so fields can
        be listed in the order the template shows them."""
        if m := _PATH_PARAGRAPH.match(path):
            return int(m.group(1))
        if m := _PATH_CELL.match(path):
            t, r, c = (int(g) for g in m.groups())
            cell = next(cell for cell in self.tables[t].rows[r] if cell.column == c)
            return cell.paragraphs[0].index if cell.paragraphs else 0
        if m := _PATH_CONTROL.match(path):
            control = list(self.root.iter(_q("sdt")))[int(m.group(1))]
            owner = _owner(control)
            if owner is None:  # a block control, around paragraphs of its own
                owner = next(control.iter(_q("p")), None)
            return next((p.index for p in self.paragraphs if p.element is owner), 0)
        return 0

    def _read(self) -> None:
        tables = list(self.root.iter(_q("tbl")))
        table_index = {table: i for i, table in enumerate(tables)}
        cells: dict[etree._Element, tuple[int, int, int]] = {}
        for t, table in enumerate(tables):
            for r, row in enumerate(table.findall(_q("tr"))):
                column = 0
                for tc in row.findall(_q("tc")):
                    cells[tc] = (t, r, column)
                    span = tc.find(f"{_q('tcPr')}/{_q('gridSpan')}")
                    column += int(span.get(_q("val"), "1")) if span is not None else 1
        heading = ""
        for index, element in enumerate(self.root.iter(_q("p"))):
            style = _style(element)
            text = paragraph_text(element)
            if style.casefold().startswith("heading") and text.strip():
                heading = text.strip()
            cell = element.getparent()
            self.paragraphs.append(
                _Paragraph(
                    element,
                    index,
                    text,
                    style,
                    cells.get(cell) if cell is not None and cell.tag == _q("tc") else None,
                    heading,
                )
            )
        by_cell: dict[tuple[int, int, int], list[_Paragraph]] = {}
        for paragraph in self.paragraphs:
            if paragraph.cell is not None:
                by_cell.setdefault(paragraph.cell, []).append(paragraph)
        for t, table in enumerate(tables):
            first = next((p for p in self.paragraphs if p.cell and p.cell[0] == t), None)
            rows: list[list[_Cell]] = []
            above: dict[int, str] = {}
            for r, row in enumerate(table.findall(_q("tr"))):
                cells_in_row = []
                for tc in row.findall(_q("tc")):
                    _, _, column = cells[tc]
                    own = by_cell.get((t, r, column), [])
                    text = "\n".join(p.text for p in own).strip()
                    merge = tc.find(f"{_q('tcPr')}/{_q('vMerge')}")
                    continued = merge is not None and merge.get(_q("val"), "continue") != "restart"
                    if continued:
                        text = above.get(column, "")
                    else:
                        above[column] = text
                    cells_in_row.append(
                        _Cell(tc, r, column, text, continued, tc.find(_q("tbl")) is not None, own)
                    )
                rows.append(cells_in_row)
            self.tables.append(_Table(table_index[table], first.heading if first else "", rows))


def _style(paragraph: etree._Element) -> str:
    style = paragraph.find(f"{_q('pPr')}/{_q('pStyle')}")
    return style.get(_q("val"), "") if style is not None else ""


def _is_list(paragraph: _Paragraph) -> bool:
    return paragraph.style.casefold().startswith("list") or (
        paragraph.element.find(f"{_q('pPr')}/{_q('numPr')}") is not None
    )


def paragraph_text(paragraph: etree._Element) -> str:
    """A paragraph's text as the reader sees it, which every path's offsets count in.

    Left out: a content control's text (its grey prompt is not the template's own
    words; the control is a field of its own), and the text of any paragraph nested
    inside this one, such as a text box. An underlined run of spaces is a blank
    drawn by hand, so it reads as underscores.
    """
    return "".join(text for _element, text in text_segments(paragraph))


def text_segments(paragraph: etree._Element) -> list[tuple[etree._Element, str]]:
    """The pieces paragraph_text is made of, in order, each with the element it came
    from: a w:t with its text, or a w:tab / w:br with "\\t" / "\\n". The filler (TF12)
    edits the w:t elements at the offsets the reader recorded, so both must read a
    paragraph exactly alike -- which is why there is one function for it."""
    pieces: list[tuple[etree._Element, str]] = []
    for run in paragraph.iter(_q("r")):
        if _owner(run) is not paragraph or _inside_control(run, paragraph):
            continue
        underlined = run.find(f"{_q('rPr')}/{_q('u')}")
        is_underlined = underlined is not None and underlined.get(_q("val"), "single") != "none"
        for child in run:
            if child.tag == _q("t"):
                text = child.text or ""
                if is_underlined and text and set(text) <= _BLANK_CHARS:
                    text = "_" * len(text)
                pieces.append((child, text))
            elif child.tag == _q("tab"):
                pieces.append((child, "\t"))
            elif child.tag in (_q("br"), _q("cr")):
                pieces.append((child, "\n"))
    return pieces


def _owner(element: etree._Element) -> etree._Element | None:
    parent = element.getparent()
    while parent is not None and parent.tag != _q("p"):
        parent = parent.getparent()
    return parent


def _inside_control(element: etree._Element, stop: etree._Element) -> bool:
    parent = element.getparent()
    while parent is not None and parent is not stop:
        if parent.tag == _q("sdt"):
            return True
        parent = parent.getparent()
    return False


# --- finding the fields ------------------------------------------------------------


class DocxFieldReader:
    """Implements the TemplateFieldReader port for .docx files."""

    def read(self, path: Path) -> list[TemplateField]:
        if path.suffix.lower() != ".docx":
            return []
        hits: list[_Hit] = []
        for part in _parts(path):
            # Repeating tables and paragraphs first: the placeholders they take are
            # then not read again as fields of their own.
            found = _controls(part) + _merge_fields(part) + _repeating_tables(part)
            found += _repeating_paragraphs(part)
            found += _markers(part) + _blank_lines(part) + _empty_cells(part)
            hits += sorted(found, key=lambda hit: part.position(hit.location.path))
        return _fields(_qualified(hits))

    def outline(self, path: Path) -> str:
        return template_text(path)

    def headings(self, path: Path, fields: Sequence[TemplateField]) -> dict[str, str]:
        return field_headings(path, fields)


def _parts(path: Path) -> Iterator[_Part]:
    """The body first, then headers and footers, each in file order."""
    from lxml import etree

    with zipfile.ZipFile(path) as archive:
        names = sorted(
            (n for n in archive.namelist() if _PARTS.fullmatch(n)),
            key=lambda n: (0 if "document" in n else 1 if "header" in n else 2, n),
        )
        for name in names:
            yield _Part(name, etree.fromstring(archive.read(name)))


def _location(
    part: _Part, style: MarkerStyle, marker: str, path: str, where: FieldPart, context: str = ""
) -> FieldLocation:
    return FieldLocation(
        part=where, style=style, marker=marker, xml_part=part.name, path=path, context=context
    )


def _paragraph_path(paragraph: _Paragraph, start: int, end: int) -> str:
    return f"p[{paragraph.index}]@{start}:{end}"


def _controls(part: _Part) -> list[_Hit]:
    hits = []
    paragraphs = {p.element: p for p in part.paragraphs}
    for index, sdt in enumerate(part.root.iter(_q("sdt"))):
        properties = sdt.find(_q("sdtPr"))
        if properties is None:
            continue
        tag = properties.find(_q("tag"))
        alias = properties.find(_q("alias"))
        name = tag if tag is not None else alias
        marker = name.get(_q("val"), "") if name is not None else f"control_{index}"
        label = alias.get(_q("val"), "") if alias is not None else _readable(slug(marker))
        kind = FieldKind.DATE if properties.find(_q("date")) is not None else FieldKind.TEXT
        owner = _owner(sdt)
        paragraph = paragraphs.get(owner) if owner is not None else None
        hits.append(
            _Hit(
                slug(marker),
                label,
                kind,
                _location(
                    part,
                    MarkerStyle.CONTENT_CONTROL,
                    marker,
                    f"sdt[{index}]",
                    part.where(paragraph),
                ),
            )
        )
    return hits


def _merge_fields(part: _Part) -> list[_Hit]:
    hits = []
    for paragraph in part.paragraphs:
        names = [
            m.group(1)
            for simple in paragraph.element.iter(_q("fldSimple"))
            if _owner(simple) is paragraph.element
            and (m := MERGEFIELD.search(simple.get(_q("instr"), "")))
        ]
        names += _complex_merge_fields(paragraph.element)
        for name in names:
            marker = f"\u00ab{name}\u00bb"
            start = paragraph.text.find(marker)
            path = (
                _paragraph_path(paragraph, start, start + len(marker))
                if start >= 0
                else f"p[{paragraph.index}]"
            )
            key = slug(name)
            kind = FieldKind.DATE if _DATE_WORDS.search(name) else FieldKind.TEXT
            hits.append(
                _Hit(
                    key,
                    _readable(key),
                    kind,
                    _location(part, MarkerStyle.MERGE_FIELD, marker, path, part.where(paragraph)),
                )
            )
    return hits


def _complex_merge_fields(paragraph: etree._Element) -> list[str]:
    """MERGEFIELD names written as begin / instrText / separate / end runs. The
    instruction can itself be split over several instrText runs."""
    names, code, collecting = [], "", False
    for run in paragraph.iter(_q("r")):
        if _owner(run) is not paragraph:
            continue
        mark = run.find(_q("fldChar"))
        if mark is not None:
            kind = mark.get(_q("fldCharType"))
            if kind == "begin":
                code, collecting = "", True
            elif kind in ("separate", "end") and collecting:
                collecting = False
                if m := MERGEFIELD.search(code):
                    names.append(m.group(1))
            continue
        if collecting:
            code += "".join(t.text or "" for t in run.findall(_q("instrText")))
    return names


def _single_marker(text: str) -> re.Match[str] | None:
    stripped = text.strip()
    return PLACEHOLDER.fullmatch(stripped) or BRACKET.fullmatch(stripped)


def _marker_key(match: re.Match[str]) -> str:
    return slug(match.group(1))


def _repeating_tables(part: _Part) -> list[_Hit]:
    """A header over empty rows, or a row of placeholders under a header: one field
    whose items are rows. Its places are the header cells (empty rows) or the
    placeholder cells; the rows the filler repeats or drops are under them."""
    hits = []
    for table in part.tables:
        header = table.header()
        if header is None or len(table.rows) < 2:
            continue
        key = slug(table.heading) or "_".join(slug(c.text) for c in header)
        label = table.heading or ", ".join(c.text for c in header)
        second = table.rows[1]
        where = part.where(in_table=True)
        if all(c.empty for c in second):
            columns = [slug(c.text) for c in header]
            locations = [
                _location(
                    part,
                    MarkerStyle.EMPTY_ROWS,
                    c.text.strip(),
                    f"tbl[{table.index}]/tr[0]/tc[{c.column}]",
                    where,
                )
                for c in header
            ]
        elif len(second) >= 2 and all(_single_marker(c.text) for c in second):
            matches = [_single_marker(c.text) for c in second]
            columns = [_marker_key(m) for m in matches if m]
            locations = [
                _location(
                    part,
                    MarkerStyle.PLACEHOLDER_ROW,
                    m.group(0),
                    f"tbl[{table.index}]/tr[1]/tc[{c.column}]",
                    where,
                )
                for c, m in zip(second, matches, strict=True)
                if m
            ]
            for cell in second:
                for paragraph in cell.paragraphs:
                    paragraph.consumed = True
        else:
            continue
        for i, location in enumerate(locations):
            hits.append(
                _Hit(key, label, FieldKind.TABLE_ROW, location, columns=columns if i == 0 else [])
            )
    return hits


def _repeating_paragraphs(part: _Part) -> list[_Hit]:
    """List paragraphs in a row that are each one placeholder: "[Skill 1]",
    "[Skill 2]", "[Skill 3]" is one field of three items, "{{attendee}}" one field
    repeated once per attendee."""
    hits: list[_Hit] = []
    run: list[tuple[_Paragraph, re.Match[str]]] = []

    def close() -> None:
        if run:
            key = _TRAILING_NUMBER.sub("", _marker_key(run[0][1])) or _marker_key(run[0][1])
            for paragraph, match in run:
                paragraph.consumed = True
                start = paragraph.text.find(match.group(0))
                hits.append(
                    _Hit(
                        key,
                        _readable(key),
                        FieldKind.LIST,
                        _location(
                            part,
                            MarkerStyle.REPEAT_PARAGRAPH,
                            match.group(0),
                            _paragraph_path(paragraph, start, start + len(match.group(0))),
                            part.where(paragraph),
                        ),
                    )
                )
            run.clear()

    for paragraph in part.paragraphs:
        match = _single_marker(paragraph.text) if _is_list(paragraph) else None
        if match and (
            not run
            or _TRAILING_NUMBER.sub("", _marker_key(match))
            == _TRAILING_NUMBER.sub("", _marker_key(run[0][1]))
        ):
            run.append((paragraph, match))
            continue
        close()
        if match:
            run.append((paragraph, match))
    close()
    return hits


def _markers(part: _Part) -> list[_Hit]:
    hits = []
    for paragraph in part.paragraphs:
        if paragraph.consumed:
            continue
        where = part.where(paragraph)
        for match in PLACEHOLDER.finditer(paragraph.text):
            key = _marker_key(match)
            kind = FieldKind.DATE if _DATE_WORDS.search(key) else FieldKind.TEXT
            path = _paragraph_path(paragraph, match.start(), match.end())
            hits.append(
                _Hit(
                    key,
                    _readable(key),
                    kind,
                    _location(part, MarkerStyle.PLACEHOLDER, match.group(0), path, where),
                )
            )
        for match in BRACKET.finditer(paragraph.text):
            inner = match.group(1).strip()
            if not inner or inner.isdigit():
                continue
            path = _paragraph_path(paragraph, match.start(), match.end())
            location = _location(part, MarkerStyle.BRACKET, match.group(0), path, where)
            before = _LABEL_BEFORE.search(paragraph.text[: match.start()])
            if len(inner.split()) >= 4 or inner.endswith("."):
                # An instruction, "[Write one or two sentences about the role you
                # want.]": prose to write, named after the section it sits in.
                key = slug(paragraph.heading) or slug(" ".join(inner.split()[:4]))
                hits.append(_Hit(key, paragraph.heading or inner, FieldKind.PARAGRAPH, location))
                continue
            label = before.group(1).strip() if before else inner
            kind = (
                FieldKind.DATE
                if _DATE_HINT.match(inner) or _DATE_WORDS.search(label)
                else FieldKind.TEXT
            )
            hits.append(_Hit(slug(label), label, kind, location))
    return hits


def _blank_lines(part: _Part) -> list[_Hit]:
    hits = []
    for paragraph in part.paragraphs:
        if paragraph.consumed:
            continue
        signed = bool(_SIGNATURE.search(paragraph.text))
        qualifier = ""
        if paragraph.cell is not None:
            t, r, column = paragraph.cell
            table = part.tables[t]
            qualifier = table.column_header(r, column) or table.heading
        else:
            qualifier = paragraph.heading
        for match in BLANK.finditer(paragraph.text):
            label = match.group("label").strip()
            marker = f"{label}:"
            start, end = match.start("label"), match.end("blank")
            kind = FieldKind.DATE if _DATE_WORDS.search(label) else FieldKind.TEXT
            hits.append(
                _Hit(
                    slug(label),
                    label,
                    kind,
                    _location(
                        part,
                        MarkerStyle.BLANK_LINE,
                        marker,
                        _paragraph_path(paragraph, start, end),
                        part.where(paragraph),
                    ),
                    leave_blank=signed,
                    qualifier=qualifier,
                )
            )
    return hits


def _empty_cells(part: _Part) -> list[_Hit]:
    """An empty cell with a label cell to its left. A label merged down over several
    rows ("Contact person" over Name and Email) goes with each of them."""
    hits = []
    for table in part.tables:
        header = table.header()
        skip_rows = set()
        if header is not None and len(table.rows) > 1 and all(c.empty for c in table.rows[1]):
            # A header over empty rows is one repeating field, not empty cells.
            for r, row in enumerate(table.rows[1:], start=1):
                if not all(c.empty for c in row):
                    break
                skip_rows.add(r)
        for row in table.rows:
            if row and row[0].row in skip_rows:
                continue
            for i, cell in enumerate(row):
                if not cell.empty:
                    continue
                labels = [c for c in row[:i] if c.text.strip()]
                if not labels:
                    continue
                label = labels[-1].text.strip()
                context = labels[-2].text.strip() if len(labels) > 1 else ""
                key = slug(f"{context} {label}") if context else slug(label)
                hits.append(
                    _Hit(
                        key,
                        f"{context} {label}".strip(),
                        FieldKind.DATE if _DATE_WORDS.search(label) else FieldKind.TEXT,
                        _location(
                            part,
                            MarkerStyle.EMPTY_CELL,
                            label,
                            f"tbl[{table.index}]/tr[{cell.row}]/tc[{cell.column}]",
                            part.where(in_table=True),
                            context=context,
                        ),
                        qualifier=table.column_header(cell.row, labels[-1].column) or table.heading,
                    )
                )
    return hits


def _qualified(hits: list[_Hit]) -> list[_Hit]:
    """A label used for different things -- "Name:" under For the Provider and under
    For the Client, "Phone" on the form and again under Emergency contact -- is
    told apart by its column or heading. Placeholders, brackets, merge fields and
    content controls with one name are one field on purpose, and are left as they
    are; so is a label that only ever appears in one context."""
    labelled = (MarkerStyle.BLANK_LINE, MarkerStyle.EMPTY_CELL)
    groups: dict[str, list[_Hit]] = {}
    for hit in hits:
        if hit.location.style in labelled and not hit.location.context:
            groups.setdefault(hit.key, []).append(hit)
    for group in groups.values():
        if len({hit.qualifier for hit in group}) < 2:
            continue
        for hit in group:
            if hit.qualifier:
                hit.key = slug(f"{hit.qualifier} {hit.label}")
                hit.label = f"{hit.qualifier} {hit.label}"
                hit.location = hit.location.model_copy(update={"context": hit.qualifier})
    return hits


_SPECIFIC = (FieldKind.TABLE_ROW, FieldKind.LIST, FieldKind.PARAGRAPH, FieldKind.DATE)


def _fields(hits: list[_Hit]) -> list[TemplateField]:
    """Places with one key are one field, in the order the first of them appears."""
    fields: dict[str, TemplateField] = {}
    for hit in hits:
        existing = fields.get(hit.key)
        if existing is None:
            fields[hit.key] = TemplateField(
                key=hit.key,
                label=hit.label,
                kind=hit.kind,
                locations=[hit.location],
                columns=hit.columns,
                leave_blank=hit.leave_blank,
            )
            continue
        existing.locations.append(hit.location)
        existing.columns = existing.columns or hit.columns
        existing.leave_blank = existing.leave_blank or hit.leave_blank
        if hit.kind in _SPECIFIC and existing.kind not in _SPECIFIC:
            existing.kind = hit.kind
    return list(fields.values())


def template_text(path: Path) -> str:
    """A template's words as an outline, for the model to understand it (TF18):
    headings marked "##", table cells "|", headers and footers named. Empty lines
    are left out; the fields' markers stay in, so the model sees where each sits."""
    if path.suffix.lower() != ".docx":
        return ""
    lines = []
    for part in _parts(path):
        if part.kind is not FieldPart.BODY:
            lines.append(f"[{part.kind.value}]")
        for paragraph in part.paragraphs:
            text = " ".join(paragraph.text.split())
            if not text:
                continue
            if paragraph.style.lower().startswith(("heading", "title")):
                lines.append(f"## {text}")
            elif paragraph.cell is not None:
                lines.append(f"| {text}")
            else:
                lines.append(text)
    return "\n".join(lines)


def field_headings(path: Path, fields: Sequence[TemplateField]) -> dict[str, str]:
    """The heading each field sits under, by where the reader found it: the nearest
    "Heading" paragraph above it, or "Header" / "Footer". "" when there is none."""
    if path.suffix.lower() != ".docx":
        return {}
    parts = list(_parts(path))
    headings: dict[str, str] = {}
    for item in fields:
        if not item.locations:
            continue
        location = item.locations[0]
        part = next((p for p in parts if p.name == location.xml_part), None)
        if part is None:
            continue
        if part.kind in (FieldPart.HEADER, FieldPart.FOOTER):
            headings[item.key] = part.kind.value.capitalize()
            continue
        index = part.position(location.path)
        paragraph = next((p for p in part.paragraphs if p.index == index), None)
        headings[item.key] = paragraph.heading if paragraph else ""
    return headings
