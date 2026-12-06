"""Write approved values into a copy of a DOCX template (TF12).

The template is opened read-only and never written: the filled document is a new
file. Every place a value goes comes from the field reader (docx_fields.py), whose
paths the filler resolves against the same XML before changing any of it -- cloning
a table row or a bullet shifts every index after it.

How each kind of place is filled:

- {{placeholder}}, [Bracket], and the blank of "Label: ____": the marker's characters
  are replaced in the runs they are in. The value takes the formatting of the run the
  marker starts in -- the cover letter's bold, dark-blue recipient stays so -- and a
  marker Word split over several runs becomes one value in the first.
- «MergeField»: the field is unwrapped -- simple or complex -- and its result run holds
  the value, so Word has no field left to update back to «Name».
- A content control: its grey prompt is replaced by the value, and it no longer shows
  as a placeholder.
- An empty cell beside a label: the value goes in the cell.
- A list: one bullet per item, the template's bullets reused, extra ones cloned from
  the last, unused ones removed.
- Table rows: a placeholder row is cloned once per item and the original removed; a
  header over empty rows has those rows filled in order, more cloned if needed, and
  the ones left unused removed.

A value with several lines becomes several paragraphs in the marker's style when the
marker is a paragraph of its own, and one line otherwise. Paragraph properties are
never touched, so right-to-left paragraphs stay right to left. A line signed by hand
is left as it is.
"""

from __future__ import annotations

import copy
import re
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from offline_analyzer.core.models import (
    FieldContent,
    FieldLocation,
    FillReport,
    MarkerStyle,
    TemplateField,
)
from offline_analyzer.templates.docx_fields import (
    BLANK,
    MERGEFIELD,
    W,
    paragraph_text,
    slug,
    text_segments,
)

if TYPE_CHECKING:
    from lxml import etree

_PARTS = re.compile(r"word/(document|header\d+|footer\d+)\.xml")
_PARAGRAPH = re.compile(r"p\[(\d+)\]@(\d+):(\d+)")
_CELL = re.compile(r"tbl\[(\d+)\]/tr\[(\d+)\]/tc\[(\d+)\]")
_CONTROL = re.compile(r"sdt\[(\d+)\]")
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_INLINE = (MarkerStyle.PLACEHOLDER, MarkerStyle.BRACKET, MarkerStyle.BLANK_LINE)


def _q(tag: str) -> str:
    return f"{{{W}}}{tag}"


class _Part:
    """One XML part, with its elements listed as the reader numbered them."""

    def __init__(self, root: etree._Element) -> None:
        self.root = root
        self.paragraphs = list(root.iter(_q("p")))
        self.tables = list(root.iter(_q("tbl")))
        self.controls = list(root.iter(_q("sdt")))

    def row(self, table: int, row: int) -> etree._Element:
        return self.tables[table].findall(_q("tr"))[row]


class DocxFiller:
    """Implements the TemplateFiller port for .docx files."""

    def fill(
        self,
        template: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
        out: Path,
    ) -> FillReport:
        from lxml import etree

        report = FillReport()
        with zipfile.ZipFile(template) as archive:  # read, never written
            names = archive.namelist()
            raw = {name: archive.read(name) for name in names}
        parts = {
            name: _Part(etree.fromstring(raw[name])) for name in names if _PARTS.fullmatch(name)
        }

        inline: list[tuple[_Part, etree._Element, int, int, str, MarkerStyle]] = []
        later: list[tuple[TemplateField, Any]] = []
        for item in fields:
            if item.leave_blank:
                report.left_blank.append(item.key)
                continue
            value = values.get(item.key)
            if _empty(value):
                report.left_empty.append(item.key)
            else:
                report.written.append(item.key)
            if item.kind.value in ("list", "table_row"):
                later.append((item, value))
                continue
            for location in item.locations:
                part = parts.get(location.xml_part)
                if part is None:
                    continue
                found = _PARAGRAPH.fullmatch(location.path)
                if location.style in _INLINE and found:
                    index, start, end = (int(g) for g in found.groups())
                    paragraph = part.paragraphs[index]
                    inline.append((part, paragraph, start, end, _text(value), location.style))
                elif location.style is MarkerStyle.MERGE_FIELD:
                    later.append((item.model_copy(update={"locations": [location]}), value))
                elif location.style is MarkerStyle.CONTENT_CONTROL:
                    _fill_control(part, location, _text(value))
                elif location.style is MarkerStyle.EMPTY_CELL and not _empty(value):
                    _fill_empty_cell(part, location, _text(value))

        # Last characters first within a paragraph, so earlier offsets stay right.
        for _part, paragraph, start, end, text, style in sorted(
            inline, key=lambda entry: (id(entry[1]), -entry[2])
        ):
            if style is MarkerStyle.BLANK_LINE:
                if text:
                    _fill_blank(paragraph, start, end, text)
            else:
                _put(paragraph, start, end, text)

        for item, value in later:
            for location in item.locations:
                part = parts.get(location.xml_part)
                if part is not None and location.style is MarkerStyle.MERGE_FIELD:
                    _fill_merge_field(part, item.key, _text(value))
            if item.kind.value == "list":
                _fill_list(parts, item, value)
            elif item.kind.value == "table_row":
                _fill_rows(parts, item, value)

        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            for name in names:
                data = raw[name]
                if name in parts:
                    data = etree.tostring(
                        parts[name].root, xml_declaration=True, encoding="UTF-8", standalone=True
                    )
                target.writestr(name, data)
        return report


# --- values -----------------------------------------------------------------------


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def _text(value: Any) -> str:
    """One value as text: a list read inline is its items joined."""
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value if isinstance(v, str))
    return str(value)


# --- writing text into runs ----------------------------------------------------------


def _set(element: etree._Element, text: str) -> None:
    element.text = text
    if text != text.strip() or "  " in text:
        element.set(_XML_SPACE, "preserve")


def _put(paragraph: etree._Element, start: int, end: int, value: str) -> None:
    """Replace the characters [start, end) of a paragraph's text with `value`.

    The value goes into the first run the range touches, keeping that run's
    formatting; the rest of the range is cut from the runs after it. A value of
    several lines fills a paragraph of its own one line per paragraph."""
    lines = value.split("\n") if value else [""]
    whole = paragraph_text(paragraph).strip() == paragraph_text(paragraph)[start:end].strip()
    if len(lines) > 1 and not whole:
        lines = [" ".join(line.strip() for line in lines if line.strip())]
    _replace(paragraph, start, end, lines[0])
    after = paragraph
    for line in lines[1:]:
        clone = copy.deepcopy(paragraph)
        texts = [el for el, _t in text_segments(clone) if el.tag == _q("t")]
        for i, element in enumerate(texts):
            _set(element, line if i == 0 else "")
        after.addnext(clone)
        after = clone


def _replace(paragraph: etree._Element, start: int, end: int, value: str) -> None:
    position, written = 0, False
    for element, text in text_segments(paragraph):
        begin, finish = position, position + len(text)
        position = finish
        if finish <= start or begin >= end:
            continue
        if element.tag != _q("t"):  # a tab or break inside the marker goes with it
            element.getparent().remove(element)
            continue
        raw = element.text or ""
        a, b = max(start, begin) - begin, min(end, finish) - begin
        _set(element, raw[:a] + ("" if written else value) + raw[b:])
        written = True


def _fill_blank(paragraph: etree._Element, start: int, end: int, value: str) -> None:
    """Only the blank of "Label: ____" is replaced: the label stays."""
    text = paragraph_text(paragraph)
    match = BLANK.match(text, start)
    if match is None or match.end("blank") > end + 1:
        return
    blank_start, blank_end = match.start("blank"), match.end("blank")
    gap = "" if blank_start > 0 and text[blank_start - 1].isspace() else " "
    _replace(paragraph, blank_start, blank_end, gap + value)


def _run(text: str, like: etree._Element | None = None) -> etree._Element:
    """A new run holding `text`, formatted like the run `like` if given -- minus the
    grey and the style a placeholder prompt is drawn in."""
    from lxml import etree

    run = etree.Element(_q("r"))
    if like is not None:
        properties = like.find(_q("rPr"))
        if properties is not None:
            kept = copy.deepcopy(properties)
            for tag in ("color", "rStyle"):
                for unwanted in kept.findall(_q(tag)):
                    kept.remove(unwanted)
            if len(kept):
                run.append(kept)
    element = etree.SubElement(run, _q("t"))
    _set(element, text)
    return run


# --- content controls and cells ----------------------------------------------------------


def _fill_control(part: _Part, location: FieldLocation, value: str) -> None:
    found = _CONTROL.fullmatch(location.path)
    if found is None:
        return
    control = part.controls[int(found.group(1))]
    properties = control.find(_q("sdtPr"))
    if properties is not None:
        for prompt in properties.findall(_q("showingPlcHdr")):
            properties.remove(prompt)
    content = control.find(_q("sdtContent"))
    if content is None:
        return
    paragraphs = content.findall(_q("p"))
    holder = paragraphs[0] if paragraphs else content  # a block control holds paragraphs
    runs = holder.findall(_q("r"))
    like = runs[0] if runs else None
    for run in runs:
        holder.remove(run)
    holder.append(_run(value, like))


def _fill_empty_cell(part: _Part, location: FieldLocation, value: str) -> None:
    found = _CELL.fullmatch(location.path)
    if found is None:
        return
    table, row, column = (int(g) for g in found.groups())
    cell = _cells_by_column(part.row(table, row)).get(column)
    if cell is not None:
        _write_cell(cell, value)


def _write_cell(cell: etree._Element, value: str) -> None:
    """Put `value` in a cell, one paragraph per line, after any text already there."""
    paragraph = cell.find(_q("p"))
    if paragraph is None:
        return
    lines = value.split("\n") if value else [""]
    paragraph.append(_run(lines[0]))
    after = paragraph
    for line in lines[1:]:
        clone = copy.deepcopy(paragraph)
        for run in clone.findall(_q("r")):
            clone.remove(run)
        clone.append(_run(line))
        after.addnext(clone)
        after = clone


def _cells_by_column(row: etree._Element) -> dict[int, etree._Element]:
    cells, column = {}, 0
    for cell in row.findall(_q("tc")):
        cells[column] = cell
        span = cell.find(f"{_q('tcPr')}/{_q('gridSpan')}")
        column += int(span.get(_q("val"), "1")) if span is not None else 1
    return cells


# --- merge fields ------------------------------------------------------------------------


def _fill_merge_field(part: _Part, key: str, value: str) -> None:
    """Unwrap every MERGEFIELD whose name is `key` in this part, leaving one plain run
    with the value where the field's result was."""
    for simple in list(part.root.iter(_q("fldSimple"))):
        found = MERGEFIELD.search(simple.get(_q("instr"), ""))
        if found is None or slug(found.group(1)) != key:
            continue
        runs = simple.findall(_q("r"))
        simple.addprevious(_run(value, runs[0] if runs else None))
        simple.getparent().remove(simple)
    for paragraph in part.paragraphs:
        _unwrap_complex(paragraph, key, value)


def _unwrap_complex(paragraph: etree._Element, key: str, value: str) -> None:
    runs = paragraph.findall(_q("r"))
    i = 0
    while i < len(runs):
        mark = runs[i].find(_q("fldChar"))
        if mark is None or mark.get(_q("fldCharType")) != "begin":
            i += 1
            continue
        code, j, separate = "", i + 1, None
        while j < len(runs):
            inner = runs[j].find(_q("fldChar"))
            kind = inner.get(_q("fldCharType")) if inner is not None else None
            if kind == "separate":
                separate = j
            elif kind == "end":
                break
            elif separate is None:
                code += "".join(t.text or "" for t in runs[j].findall(_q("instrText")))
            j += 1
        found = MERGEFIELD.search(code)
        if found is None or slug(found.group(1)) != key or j >= len(runs):
            i = j + 1
            continue
        result = runs[separate + 1 : j] if separate is not None else []
        like = result[0] if result else None
        runs[i].addprevious(_run(value, like))
        for run in runs[i : j + 1]:
            paragraph.remove(run)
        runs = paragraph.findall(_q("r"))
        i += 1


# --- repeating paragraphs and rows ----------------------------------------------------------


def _fill_list(parts: Mapping[str, _Part], item: TemplateField, value: Any) -> None:
    """One bullet per item: the template's own bullets first, then clones of the last
    one, and any left unused removed."""
    items = [str(v) for v in value] if isinstance(value, list) else ([str(value)] if value else [])
    places = []
    for location in item.locations:
        part = parts.get(location.xml_part)
        found = _PARAGRAPH.fullmatch(location.path)
        if part is not None and found:
            places.append((part, part.paragraphs[int(found.group(1))], location.marker))
    if not places:
        return
    model = copy.deepcopy(places[-1][1])
    marker = places[-1][2]
    last = places[-1][1]
    for n, text in enumerate(items):
        if n < len(places):
            _part, paragraph, shown = places[n]
        else:
            paragraph, shown = copy.deepcopy(model), marker
            last.addnext(paragraph)
        _swap_marker(paragraph, shown, text)
        last = paragraph
    for _part, paragraph, shown in places[len(items) :]:
        if items:
            paragraph.getparent().remove(paragraph)
        else:
            _swap_marker(paragraph, shown, "")


def _fill_rows(parts: Mapping[str, _Part], item: TemplateField, value: Any) -> None:
    rows = [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []
    first = item.locations[0] if item.locations else None
    part = parts.get(first.xml_part) if first else None
    found = _CELL.fullmatch(first.path) if first else None
    if part is None or found is None or first is None:
        return
    table, row_index = int(found.group(1)), int(found.group(2))
    if first.style is MarkerStyle.PLACEHOLDER_ROW:
        _fill_placeholder_rows(part.row(table, row_index), item, rows)
    else:
        _fill_empty_rows(part, table, item, rows)


def _fill_placeholder_rows(
    template_row: etree._Element, item: TemplateField, rows: list[dict[str, str]]
) -> None:
    markers = [location.marker for location in item.locations]
    if not rows:
        for marker in markers:
            _swap_in_row(template_row, marker, "")
        return
    for data in rows:
        clone = copy.deepcopy(template_row)
        for column, marker in zip(item.columns, markers, strict=False):
            _swap_in_row(clone, marker, data.get(column, ""))
        template_row.addprevious(clone)
    template_row.getparent().remove(template_row)


def _fill_empty_rows(
    part: _Part, table: int, item: TemplateField, rows: list[dict[str, str]]
) -> None:
    all_rows = part.tables[table].findall(_q("tr"))
    empty = []
    for row in all_rows[1:]:  # the empty rows right under the header
        if "".join(t.text or "" for t in row.iter(_q("t"))).strip():
            break
        empty.append(row)
    if not rows or not empty:
        return
    columns = [
        int(_CELL.fullmatch(location.path).group(3))  # type: ignore[union-attr]
        for location in item.locations
    ]
    model = copy.deepcopy(empty[-1])
    last = empty[-1]
    for n, data in enumerate(rows):
        if n < len(empty):
            row = empty[n]
        else:
            row = copy.deepcopy(model)
            last.addnext(row)
        cells = _cells_by_column(row)
        for key, column in zip(item.columns, columns, strict=False):
            cell = cells.get(column)
            if cell is not None and data.get(key):
                _write_cell(cell, data[key])
        last = row
    for row in empty[len(rows) :]:
        row.getparent().remove(row)


def _swap_marker(paragraph: etree._Element, marker: str, text: str) -> None:
    start = paragraph_text(paragraph).find(marker)
    if start >= 0:
        _replace(paragraph, start, start + len(marker), text)


def _swap_in_row(row: etree._Element, marker: str, text: str) -> None:
    for paragraph in row.iter(_q("p")):
        _swap_marker(paragraph, marker, text)
