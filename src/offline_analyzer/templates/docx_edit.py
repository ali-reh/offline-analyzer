"""Fields added to, removed from or renamed in a Word template the person brought,
in place: the rest of the file -- its fonts, colours, logo, layout -- stays as it is.

The template designer rebuilds the templates it made from their structure; a template
that came as a file has none, so "remove the photo field" and "add a LinkedIn field
under Contact" are done on the DOCX itself (Ali, 2026-11-05: "every template is
available for modifications as I tell the model to remove / add fields").

Text is cut and written at the level of Word's text pieces (w:t), so a marker split
over several runs ("{{pho" + "ne}}") is still found, and the formatting around it is
kept. A field in a table -- a row of placeholders, an empty cell beside a label -- is
not changed here: its columns are the table's design, and the report says so.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import FieldKind, MarkerStyle, TemplateField
from offline_analyzer.templates.docx_fields import slug

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
#: What parts one field from the next on a line: "Phone: {{phone}} | Email: {{email}}".
_SEPARATORS = "|·•\t;,"
#: Styles of fields in a table: their columns are the table's, not changed here.
_IN_TABLES = {
    MarkerStyle.EMPTY_CELL,
    MarkerStyle.PLACEHOLDER_ROW,
    MarkerStyle.EMPTY_ROWS,
    MarkerStyle.FORM_WIDGET,
}
#: A label is a few words and a colon: "Email:", "Date of birth:".
_LABEL_WORDS = 6
_BLANK = re.compile(r"[_.…\s]+$")
_EN_DASH = chr(0x2013)


@dataclass(frozen=True)
class NewField:
    label: str
    kind: FieldKind = FieldKind.TEXT
    #: A heading or a field's key it goes under or after; "" for the end.
    after: str = ""


@dataclass
class Edits:
    add: list[NewField] = field(default_factory=list)
    remove: list[str] = field(default_factory=list)
    #: (key, new label)
    rename: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class EditReport:
    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def edit_template(
    source: Path, out: Path, fields: Sequence[TemplateField], edits: Edits
) -> EditReport:
    """`source` with `edits` made, written to `out` (`source` is only read). `fields`
    are the template's, as the field reader found them."""
    from docx import Document

    document = Document(str(source))
    by_key = {f.key: f for f in fields}
    report = EditReport()
    # Added first: "replace the email with LinkedIn" puts LinkedIn where the email was.
    taken = {f.key for f in fields}
    brackets = _uses_brackets(fields)
    for new in edits.add:
        label = " ".join(new.label.split())
        if not label:
            continue
        key = _unique(slug(label), taken)
        taken.add(key)
        _add(document, new, label, key, by_key, brackets=brackets)
        report.done.append(f"added {label}")
    for key, label in edits.rename:
        found = by_key.get(key)
        if found is not None and label.strip() and _rename(document, found, label.strip()):
            report.done.append(f"renamed {found.label} to {label.strip()}")
        else:
            report.skipped.append(f"could not rename {key!r}")
    for key in edits.remove:
        found = by_key.get(key)
        if found is None:
            report.skipped.append(f"no field {key!r} to remove")
        elif (said := _remove(document, found)) is not None:
            report.done.append(said)
        else:
            report.skipped.append(f"{found.label} is in a table: change its columns in Word")
    out.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(out))
    return report


# --- removing -------------------------------------------------------------------------


def _remove(document: Any, found: TemplateField) -> str | None:
    """Every place of `found` taken out: what the report says, or None when it is in
    a table (left as it is)."""
    if any(location.style in _IN_TABLES for location in found.locations):
        return None
    removed, in_sentence = False, False
    for location in found.locations:
        if location.style is MarkerStyle.CONTENT_CONTROL:
            removed |= _remove_control(document, location.marker, found.label)
            continue
        for paragraph in list(_paragraphs(document)):
            if location.marker in _text(paragraph):
                in_sentence |= _cut_field(paragraph, location.marker, found.label)
                removed = True
    if not removed:
        return None
    if in_sentence:
        return f"removed {found.label} (reword the sentence it was in)"
    return f"removed {found.label}"


def _cut_field(paragraph: Any, marker: str, label: str) -> bool:
    """The marker and its label out of the paragraph -- the whole paragraph when
    nothing else is left in it. In a sentence ("advertised on {{job_source}}.") the
    marker alone goes: True then, for the sentence may want rewording."""
    text = _text(paragraph)
    start = text.index(marker)
    end = start + len(marker)
    # The label before it, back to the field before ("Email: " in "a | Email: {{email}}").
    left = max((text.rfind(s, 0, start) for s in _SEPARATORS), default=-1)
    begin = left + 1 if left >= 0 else 0
    head = text[begin:start].strip()
    if head and not (head.endswith(":") and len(head.split()) <= _LABEL_WORDS):
        # Words of a sentence, not a label: the cover letter's "apply for the
        # {{position}} position advertised on {{job_source}}" lost its position too.
        space = 1 if start > 0 and text[start - 1] == " " else 0
        _cut(paragraph, start - space, end)
        return True
    # "Label: ____" lines: the blank after the label goes too.
    tail = re.match(r"[ \t]*[_.…]+", text[end:])
    if tail:
        end += tail.end()
    if left >= 0:  # not the first on its line: the separator before it goes
        begin = left
    else:  # the first: the separator after it goes
        after = re.match(rf"\s*[{re.escape(_SEPARATORS)}]\s*", text[end:])
        if after:
            end += after.end()
    _cut(paragraph, begin, end)
    if _only_a_label(_text(paragraph), label):
        _drop(paragraph)
    return False


def _remove_control(document: Any, tag: str, label: str) -> bool:
    removed = False
    for part in _parts(document):
        for sdt in list(part.iter(f"{_W}sdt")):
            tags = sdt.findall(f"{_W}sdtPr/{_W}tag")
            if not any(t.get(f"{_W}val") == tag for t in tags):
                continue
            paragraph = _ancestor(sdt, "p")
            sdt.getparent().remove(sdt)
            removed = True
            if paragraph is not None and _only_a_label(_xml_text(paragraph), label):
                _drop_element(paragraph)
    return removed


def _only_a_label(text: str, label: str) -> bool:
    rest = text.strip().strip(_SEPARATORS + " :-" + _EN_DASH)
    if not rest or _BLANK.fullmatch(rest):
        return True
    words = rest.split()
    return rest.casefold() == label.casefold() or (text.strip().endswith(":") and len(words) <= 5)


# --- renaming -------------------------------------------------------------------------


def _rename(document: Any, found: TemplateField, label: str) -> bool:
    """The label shown before the marker, and the marker itself ({{old}} -> {{new}},
    [Old] -> [New]): the reader names a field by its marker."""
    renamed = False
    new_key = slug(label)
    for location in found.locations:
        marker = location.marker
        if location.style is MarkerStyle.PLACEHOLDER:
            replacement = "{{" + new_key + "}}"
        elif location.style is MarkerStyle.BRACKET:
            replacement = f"[{label}]"
        else:
            continue
        for paragraph in _paragraphs(document):
            text = _text(paragraph)
            if marker not in text:
                continue
            start = text.index(marker)
            left = max((text.rfind(s, 0, start) for s in _SEPARATORS), default=-1)
            head = text[left + 1 : start]
            _replace(paragraph, start, start + len(marker), replacement)
            if head.strip().endswith(":"):
                lead = len(head) - len(head.lstrip())
                _replace(paragraph, left + 1 + lead, start, f"{label}: ")
            renamed = True
    return renamed


# --- adding ---------------------------------------------------------------------------


def _add(
    document: Any,
    new: NewField,
    label: str,
    key: str,
    by_key: dict[str, TemplateField],
    *,
    brackets: bool,
) -> None:
    marker = f"[{label}]" if brackets else "{{" + key + "}}"
    after = _anchor(document, new.after, by_key)
    model = _model_paragraph(document, after, list_item=new.kind is FieldKind.LIST)
    if new.kind is FieldKind.PARAGRAPH:
        texts = [f"{label}:", marker]
    elif new.kind is FieldKind.LIST:
        texts = [marker]
    else:
        texts = [f"{label}: {marker}"]
    for text in texts:
        paragraph = _new_paragraph(model, text)
        after.addnext(paragraph)
        after = paragraph


def _anchor(document: Any, after: str, by_key: dict[str, TemplateField]) -> Any:
    """The paragraph a new field goes after: the one holding the field `after` names,
    the last of the section under the heading `after` names, or the last paragraph
    holding a field (the end of the body when there is none)."""
    body = document.element.body
    paragraphs = [p for p in body if p.tag == f"{_W}p"]
    named = by_key.get(after) or by_key.get(slug(after))
    if named is not None:
        for location in named.locations:
            if location.style is MarkerStyle.CONTENT_CONTROL:  # found by its tag
                for sdt in body.iter(f"{_W}sdt"):
                    tags = sdt.findall(f"{_W}sdtPr/{_W}tag")
                    if any(t.get(f"{_W}val") == location.marker for t in tags):
                        paragraph = _ancestor(sdt, "p")
                        return _top(sdt if paragraph is None else paragraph, body)
            for p in body.iter(f"{_W}p"):
                if location.marker in _xml_text(p):
                    return _top(p, body)
    wanted = after.strip().casefold().rstrip(":")
    for n, p in enumerate(paragraphs):
        if wanted and _xml_text(p).strip().casefold().rstrip(":") == wanted:
            style = _style_of(p)
            last = p
            for later in paragraphs[n + 1 :]:
                if _heading_like(later, style):
                    break
                last = later
            return last
    holding = [p for p in paragraphs if any(_holds(p, f) for f in by_key.values())]
    return holding[-1] if holding else paragraphs[-1]


def _holds(paragraph: Any, found: TemplateField) -> bool:
    text = _xml_text(paragraph)
    return any(location.marker and location.marker in text for location in found.locations)


def _heading_like(paragraph: Any, anchor_style: str) -> bool:
    style = _style_of(paragraph)
    return style.startswith(("Heading", "Title")) or (
        anchor_style not in ("", "Normal") and style == anchor_style
    )


def _model_paragraph(document: Any, after: Any, *, list_item: bool) -> Any:
    """A paragraph to take the look from: a list item for a list, else the paragraph
    the new one follows -- or the one after it, when that is a heading."""
    body = document.element.body
    if list_item:
        for p in body.iter(f"{_W}p"):
            if "List" in _style_of(p):
                return p
    if _heading_like(after, ""):
        sibling = after.getnext()
        while sibling is not None and sibling.tag != f"{_W}p":
            sibling = sibling.getnext()
        if sibling is not None and not _heading_like(sibling, ""):
            return sibling
    return after


def _new_paragraph(model: Any, text: str) -> Any:
    """A paragraph shaped like `model` -- its paragraph and first run's formatting --
    holding `text` alone."""
    from docx.oxml import OxmlElement

    paragraph = OxmlElement("w:p")
    properties = model.find(f"{_W}pPr")
    if properties is not None:
        paragraph.append(copy.deepcopy(properties))
    run = OxmlElement("w:r")
    first = next(model.iter(f"{_W}r"), None)
    if first is not None and first.find(f"{_W}rPr") is not None:
        run.append(copy.deepcopy(first.find(f"{_W}rPr")))
    piece = OxmlElement("w:t")
    piece.text = text
    piece.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    run.append(piece)
    paragraph.append(run)
    return paragraph


# --- text, cut and written across Word's runs ----------------------------------------


def _pieces(paragraph: Any) -> list[Any]:
    return (
        list(paragraph._p.iter(f"{_W}t"))
        if hasattr(paragraph, "_p")
        else list(paragraph.iter(f"{_W}t"))
    )


def _text(paragraph: Any) -> str:
    return "".join(t.text or "" for t in _pieces(paragraph))


def _xml_text(element: Any) -> str:
    return "".join(t.text or "" for t in element.iter(f"{_W}t"))


def _cut(paragraph: Any, start: int, end: int) -> None:
    _replace(paragraph, start, end, "")


def _replace(paragraph: Any, start: int, end: int, new: str) -> None:
    """Characters `start` to `end` of the paragraph's text replaced by `new`, which
    goes in the first piece the span touches; each piece keeps its run."""
    at = 0
    placed = False
    for piece in _pieces(paragraph):
        text = piece.text or ""
        lo, hi = at, at + len(text)
        at = hi
        if hi <= start or lo >= end:
            if lo == start == end and not placed:  # an insertion at a piece's start
                piece.text = new + text
                placed = True
            continue
        a, b = max(start, lo) - lo, min(end, hi) - lo
        piece.text = text[:a] + ("" if placed else new) + text[b:]
        placed = True
        piece.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _drop(paragraph: Any) -> None:
    _drop_element(paragraph._p if hasattr(paragraph, "_p") else paragraph)


def _drop_element(p: Any) -> None:
    parent = p.getparent()
    if parent is None:
        return
    # A table cell keeps one paragraph: Word cannot open a cell without one.
    if parent.tag == f"{_W}tc" and len(parent.findall(f"{_W}p")) <= 1:
        for piece in p.iter(f"{_W}t"):
            piece.text = ""
        return
    parent.remove(p)


# --- where -----------------------------------------------------------------------------


def _parts(document: Any) -> Iterator[Any]:
    """The body, then every header and footer, as XML elements."""
    yield document.element.body
    seen = set()
    for section in document.sections:
        for part in (
            section.header,
            section.footer,
            section.first_page_header,
            section.first_page_footer,
            section.even_page_header,
            section.even_page_footer,
        ):
            if part.is_linked_to_previous:  # asking for its element would add one
                continue
            element = part._element
            if id(element) not in seen:
                seen.add(id(element))
                yield element


def _paragraphs(document: Any) -> Iterator[Any]:
    """Every paragraph element, in the body (tables too), the headers and footers."""
    for part in _parts(document):
        yield from part.iter(f"{_W}p")


def _style_of(p: Any) -> str:
    style = p.find(f"{_W}pPr/{_W}pStyle")
    return str(style.get(f"{_W}val")) if style is not None else ""


def _top(p: Any, body: Any) -> Any:
    """The body-level element holding `p` (a table, when `p` is in a cell)."""
    while p.getparent() is not None and p.getparent() is not body:
        p = p.getparent()
    return p


def _ancestor(element: Any, tag: str) -> Any:
    while element is not None and element.tag != f"{_W}{tag}":
        element = element.getparent()
    return element


def _uses_brackets(fields: Sequence[TemplateField]) -> bool:
    styles = [location.style for f in fields for location in f.locations]
    return styles.count(MarkerStyle.BRACKET) > styles.count(MarkerStyle.PLACEHOLDER)


def _unique(key: str, taken: set[str]) -> str:
    key = key or "field"
    if key not in taken:
        return key
    n = 2
    while f"{key}_{n}" in taken:
        n += 1
    return f"{key}_{n}"
