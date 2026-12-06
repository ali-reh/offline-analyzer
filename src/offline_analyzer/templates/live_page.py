"""The live page beside the fill chat: the template drawn as a document, with the
values given so far filled in. It is redrawn after every answer.

It is drawn from a real fill, not from the template's text, because the filler
(docx_filler.py) already handles every way a template marks a place: {{placeholders}},
[brackets], merge fields, content controls, blank lines, empty cells, repeated rows
and bullets. Drawing its output puts each value exactly where the generated document
will have it. Each value goes to the filler wrapped in private-use characters that
carry the field's key. A temporary copy is filled, and the copy's XML is walked in
body order and written out as HTML, with the private-use marks turned into
highlighted spans. The template file itself is only read.

The HTML stays inside what a Qt QTextBrowser can draw (QTextDocument): headings,
paragraphs, runs in bold or italic, bordered tables, lists, and inline styles only,
with no CSS classes.

What the GUI can rely on:

- A filled value is ``<span style="background-color:#e6f6ea;">value</span>``.
- An empty place shows its label in brackets,
  ``<span style="background-color:#fff3c4;color:#7a5a00;">[Label]</span>``. A blank
  line or an empty cell shows the value when there is one, else the bracketed label.
- A line signed by hand after printing stays a line of underscores.
- ``<a name="f-KEY"></a>`` (see anchor_name) comes right before the first place each
  field shows: in the body if it is there, else in the page header or footer. So
  ``QTextBrowser.scrollToAnchor(anchor_name(key))`` brings a field into view.
- Every value and empty place is a link to its field, ``<a href="field:KEY">`` (see
  field_link and linked_field), in the colour of the text around it and not
  underlined, so a click on the page can open the field.

A PDF form is not drawn as a page; its fields are listed, each label beside its
value. A template the filler cannot handle is listed the same way and the reason is
logged, so a broken file never breaks the chat.
"""

from __future__ import annotations

import logging
import posixpath
import re
import tempfile
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar
from urllib.parse import quote, unquote

from offline_analyzer.core.models import FieldContent, FieldKind, TemplateField
from offline_analyzer.templates.docx_fields import BLANK, BRACKET, PLACEHOLDER, W
from offline_analyzer.templates.docx_filler import DocxFiller

if TYPE_CHECKING:
    from lxml import etree

logger = logging.getLogger(__name__)

#: Every field's anchor is this followed by its key.
ANCHOR_PREFIX = "f-"
#: Every value's link is this followed by its key, quoted.
LINK_PREFIX = "field:"
FILLED_STYLE = "background-color:#e6f6ea;"
EMPTY_STYLE = "background-color:#fff3c4;color:#7a5a00;"
TEXT_COLOR = "#1f2328"
HEADING_COLOR = "#1f3864"
MUTED_COLOR = "#6e7781"
BORDER_COLOR = "#c9ced6"
HEADER_ROW_COLOR = "#e8eef7"
_SERIF = "Georgia, 'Times New Roman', serif"
#: Point sizes of h1 (the Title style), h2 (Heading 1) and h3 (Heading 2 and below):
#: smaller than Word's, because the page sits in a side panel.
_HEADING_PT = {1: 19.0, 2: 14.5, 3: 12.5}

# A value in the filled copy is OPEN key FILLED|EMPTY text CLOSE.
_OPEN, _FILLED, _CLOSE, _EMPTY = "", "", "", ""
_TOKEN = re.compile(f"({_OPEN}[^{_OPEN}{_FILLED}{_EMPTY}{_CLOSE}]*[{_FILLED}{_EMPTY}]|{_CLOSE})")
_STRIP = str.maketrans("", "", _OPEN + _FILLED + _CLOSE + _EMPTY)

_R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_RELATIONSHIP = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_DRAWING = "http://schemas.openxmlformats.org/drawingml/2006/main"
_HEX = re.compile(r"[0-9A-Fa-f]{6}")
_LIST_TYPES = {
    "bullet": "disc",
    "decimal": "decimal",
    "lowerLetter": "lower-alpha",
    "upperLetter": "upper-alpha",
    "lowerRoman": "lower-roman",
    "upperRoman": "upper-roman",
}
_BULLETS = ("disc", "circle", "square")
_SPACER = '<p style="margin-top:0px; margin-bottom:0px; font-size:5pt">&nbsp;</p>'
_RULE = f'<hr style="background-color:{BORDER_COLOR}; margin-top:6px; margin-bottom:6px">'

T = TypeVar("T")


def _q(tag: str) -> str:
    return f"{{{W}}}{tag}"


_P, _R, _T, _TBL, _TR, _TC = (_q(tag) for tag in ("p", "r", "t", "tbl", "tr", "tc"))
_PPR, _SDT, _SDT_CONTENT = _q("pPr"), _q("sdt"), _q("sdtContent")
_TXBX = _q("txbxContent")
#: Wrappers around paragraphs or tables in a body, a cell, a header or a footer.
_BLOCK_WRAPPERS = {_q("customXml"), _q("ins"), _q("moveTo")}
#: What a paragraph holds that is not its text, or is text that was deleted.
_NOT_TEXT = {_PPR, _q("del"), _q("moveFrom"), _FALLBACK}


def anchor_name(key: str) -> str:
    """The name of the anchor before a field's first place on the page."""
    return f"{ANCHOR_PREFIX}{key}"


def field_link(key: str) -> str:
    """The link each of a field's values on the page carries."""
    return f"{LINK_PREFIX}{quote(key, safe='')}"


def linked_field(link: str) -> str | None:
    """The key of the field a clicked link names; None for a link to anything else."""
    return unquote(link[len(LINK_PREFIX) :]) if link.startswith(LINK_PREFIX) else None


def page_html(
    template: Path,
    fields: Sequence[TemplateField],
    values: Mapping[str, FieldContent | None],
    *,
    labels: Mapping[str, str] | None = None,
) -> str:
    """The template as a page, with the values filled so far: an HTML document for a Qt
    QTextBrowser. Filled values are marked, empty places show their name in brackets."""
    names = {item.key: (labels or {}).get(item.key) or item.label for item in fields}
    suffix = template.suffix.lower()
    if suffix == ".pdf":
        note = "This is a PDF form. Its fields are listed here and written into the form."
        return _listed(fields, values, names, note)
    try:
        if suffix != ".docx":
            raise ValueError(f"{template.name} is not a Word file")
        return _drawn(template, fields, values, names)
    except Exception as error:
        logger.warning(
            "The live page could not draw %s (%s); listing its fields instead",
            template.name,
            error,
            exc_info=True,
        )
        note = "This template could not be drawn as a page. Its fields are listed here."
        return _listed(fields, values, names, note)


# --- values, wrapped for the filler --------------------------------------------------


def _drawn(
    template: Path,
    fields: Sequence[TemplateField],
    values: Mapping[str, FieldContent | None],
    names: Mapping[str, str],
) -> str:
    with tempfile.TemporaryDirectory(prefix="live-page-") as folder:
        filled = Path(folder) / "page.docx"
        DocxFiller().fill(template, fields, _marked(fields, values, names), filled)
        with zipfile.ZipFile(filled) as archive:
            parts = {
                name: archive.read(name)
                for name in archive.namelist()
                if name.startswith("word/") and name.endswith((".xml", ".rels"))
            }
    return _Page(parts).html(fields, values, names)


def _marked(
    fields: Sequence[TemplateField],
    values: Mapping[str, FieldContent | None],
    names: Mapping[str, str],
) -> dict[str, FieldContent | None]:
    """What the filler writes: each value inside the marks that carry its key, and an
    empty field's label in brackets, so blank lines and empty cells show it too."""
    marked: dict[str, FieldContent | None] = {}
    for item in fields:
        if item.leave_blank:
            continue
        key, value = item.key, values.get(item.key)
        if item.kind is FieldKind.TABLE_ROW:
            columns = _column_names(item)
            rows = [
                row
                for row in (value if isinstance(value, list) else [])
                if isinstance(row, dict) and any(_clean(v).strip() for v in row.values())
            ]
            marked[key] = [
                {c: _mark(key, _clean(row.get(c, "")), f"[{columns[c]}]") for c in item.columns}
                for row in rows
            ] or [{c: _mark(key, "", f"[{columns[c]}]") for c in item.columns}]
        elif item.kind is FieldKind.LIST:
            items = _items(value)
            marked[key] = [_mark(key, text, "") for text in items] or [
                _mark(key, "", f"[{names[key]}]")
            ]
        else:
            marked[key] = _mark(key, _text(value), f"[{names[key]}]")
    return marked


def _mark(key: str, text: str, blank: str) -> str:
    """`text` marked as the value of `key`, a line at a time (the filler makes a
    paragraph of each line); `blank` marked as empty when there is no text."""
    if not text.strip():
        return f"{_OPEN}{key}{_EMPTY}{blank}{_CLOSE}"
    return "\n".join(
        f"{_OPEN}{key}{_FILLED}{line}{_CLOSE}" if line.strip() else "" for line in text.split("\n")
    )


def _clean(value: object) -> str:
    return ("" if value is None else str(value)).translate(_STRIP)


def _text(value: FieldContent | None) -> str:
    if isinstance(value, list):
        return ", ".join(_clean(v) for v in value if isinstance(v, str) and v.strip())
    return _clean(value)


def _items(value: FieldContent | None) -> list[str]:
    if isinstance(value, list):
        return [_clean(v) for v in value if isinstance(v, str) and v.strip()]
    return [_clean(value)] if isinstance(value, str) and value.strip() else []


def _column_names(item: TemplateField) -> dict[str, str]:
    """What each column of a repeated row is called on the page: the placeholder's
    name ("{{job_title}}" is "Job title"), the bracket's words, or the header's."""
    names: dict[str, str] = {}
    for column, location in zip(item.columns, item.locations, strict=False):
        marker = location.marker.strip()
        if found := PLACEHOLDER.fullmatch(marker):
            names[column] = _readable(found.group(1))
        elif found := BRACKET.fullmatch(marker):
            names[column] = found.group(1).strip()
        else:
            names[column] = marker or _readable(column)
    for column in item.columns:
        names.setdefault(column, _readable(column))
    return names


def _readable(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


# --- a list of fields, when there is no page to draw ---------------------------------


def _listed(
    fields: Sequence[TemplateField],
    values: Mapping[str, FieldContent | None],
    names: Mapping[str, str],
    note: str,
) -> str:
    content = (
        f'<p style="color:{MUTED_COLOR}; font-size:9pt; margin-top:0px; margin-bottom:8px">'
        f"<i>{escape(note)}</i></p>" + _rows(fields, values, names, set())
    )
    return _document(content, font=_SERIF, size=11.0, rtl=False)


def _rows(
    fields: Sequence[TemplateField],
    values: Mapping[str, FieldContent | None],
    names: Mapping[str, str],
    seen: set[str],
) -> str:
    """A two-column table: each field's label, beside its value or its [Label]."""
    rows = []
    for item in fields:
        if item.leave_blank:
            shown = "_" * 18
        else:
            shown = _anchor(item.key, seen) + _value_html(item, values.get(item.key), names)
        rows.append(
            f'<tr><td width="35%" bgcolor="{HEADER_ROW_COLOR}" valign="top">'
            f'<p style="margin:0px"><b>{escape(names.get(item.key, item.label))}</b></p></td>'
            f'<td valign="top"><p style="margin:0px">{shown}</p></td></tr>'
        )
    if not rows:
        return f'<p style="color:{MUTED_COLOR}">There are no fields to fill.</p>'
    return _table_open() + "".join(rows) + "</table>"


def _value_html(item: TemplateField, value: FieldContent | None, names: Mapping[str, str]) -> str:
    if item.kind is FieldKind.TABLE_ROW:
        rows = [row for row in (value if isinstance(value, list) else []) if isinstance(row, dict)]
        lines = [" · ".join(_clean(row.get(c, "")) for c in item.columns) for row in rows]
    elif item.kind is FieldKind.LIST:
        lines = _items(value)
    else:
        lines = _text(value).split("\n")
    lines = [line for line in lines if line.strip(" ·")]
    if not lines:
        return _link(item.key, _span(f"[{names.get(item.key, item.label)}]", filled=False))
    return "<br>".join(_link(item.key, _span(line, filled=True)) for line in lines)


def _span(text: str, *, filled: bool) -> str:
    style = FILLED_STYLE if filled else EMPTY_STYLE
    return f'<span style="{style}">{escape(text, quote=False)}</span>'


def _link(key: str, html: str, color: str = TEXT_COLOR, *, underline: bool = False) -> str:
    """`html` as a link to the field `key`, in `color`, the colour of the text around
    it: Qt draws a link in its own blue, underlined, and inherits no colour into it."""
    decoration = "underline" if underline else "none"
    return (
        f'<a href="{escape(field_link(key))}" '
        f'style="color:{color}; text-decoration:{decoration}">{html}</a>'
    )


def _anchor(key: str, seen: set[str]) -> str:
    """The field's anchor, the first time it is met; nothing after that."""
    if key in seen:
        return ""
    seen.add(key)
    return f'<a name="{escape(anchor_name(key))}"></a>'


def _table_open() -> str:
    return (
        '<table border="1" cellspacing="0" cellpadding="5" width="100%" '
        f'style="border-collapse:collapse; border-color:{BORDER_COLOR}; border-style:solid; '
        'margin-top:4px; margin-bottom:10px">'
    )


def _document(content: str, *, font: str, size: float, rtl: bool) -> str:
    """The page: white, with a margin all round (one padded cell, which Qt draws the
    same in any QTextBrowser), right to left when the document is."""
    if rtl:
        content = f'<div dir="rtl">{content}</div>'
    return (
        '<html><head><meta charset="utf-8"></head>'
        f'<body style="background-color:#ffffff; color:{TEXT_COLOR}; font-family:{font}; '
        f'font-size:{size:g}pt">'
        '<table width="100%" border="0" cellspacing="0" cellpadding="16"><tr><td>'
        f"{content}</td></tr></table></body></html>"
    )


# --- reading the filled copy's styles ---------------------------------------------------


def _first(mine: T | None, base: T | None) -> T | None:
    return mine if mine is not None else base


@dataclass(frozen=True)
class _Look:
    """How text looks, as a style or a run says; None where it says nothing."""

    bold: bool | None = None
    italic: bool | None = None
    underline: bool | None = None
    color: str | None = None
    size: float | None = None
    font: str | None = None

    def over(self, base: _Look) -> _Look:
        """These settings, with what they leave unsaid taken from `base`."""
        return _Look(
            _first(self.bold, base.bold),
            _first(self.italic, base.italic),
            _first(self.underline, base.underline),
            _first(self.color, base.color),
            _first(self.size, base.size),
            _first(self.font, base.font),
        )


@dataclass(frozen=True)
class _Block:
    """A paragraph's own settings, as its style or its pPr says."""

    align: str | None = None
    bidi: bool | None = None
    num_id: str | None = None
    level: int | None = None
    outline: int | None = None
    indent: int | None = None  # twips
    rule_below: bool | None = None
    break_before: bool | None = None

    def over(self, base: _Block) -> _Block:
        return _Block(
            _first(self.align, base.align),
            _first(self.bidi, base.bidi),
            _first(self.num_id, base.num_id),
            _first(self.level, base.level),
            _first(self.outline, base.outline),
            _first(self.indent, base.indent),
            _first(self.rule_below, base.rule_below),
            _first(self.break_before, base.break_before),
        )


def _val(element: etree._Element | None, tag: str) -> str | None:
    found = element.find(_q(tag)) if element is not None else None
    if found is None:
        return None
    value: str | None = found.get(_q("val"))
    return value


def _on(element: etree._Element | None) -> bool | None:
    """A Word toggle: <w:b/> is on, <w:b w:val="0"/> off, no element unsaid."""
    if element is None:
        return None
    return str(element.get(_q("val"), "true")).lower() not in ("0", "false", "off", "none")


def _number(text: str | None) -> int | None:
    return int(text) if text and text.lstrip("-").isdigit() else None


def _block(ppr: etree._Element | None) -> _Block:
    if ppr is None:
        return _Block()
    numbering = ppr.find(_q("numPr"))
    indent = ppr.find(_q("ind"))
    below = ppr.find(f"{_q('pBdr')}/{_q('bottom')}")
    return _Block(
        align=_val(ppr, "jc"),
        bidi=_on(ppr.find(_q("bidi"))),
        num_id=_val(numbering, "numId"),
        level=_number(_val(numbering, "ilvl")),
        outline=_number(_val(ppr, "outlineLvl")),
        indent=(
            _number(indent.get(_q("left")) or indent.get(_q("start")))
            if indent is not None
            else None
        ),
        rule_below=(
            str(below.get(_q("val"), "single")) not in ("nil", "none")
            if below is not None
            else None
        ),
        break_before=_on(ppr.find(_q("pageBreakBefore"))),
    )


class _Styles:
    """styles.xml, resolved through each style's basedOn chain."""

    def __init__(self, styles: etree._Element | None, theme: etree._Element | None) -> None:
        self._major, self._minor = _theme_fonts(theme)
        self._by_id: dict[str, etree._Element] = {}
        self._default = "Normal"
        self._cache: dict[str, tuple[str, _Look, _Block]] = {}
        self.defaults = _Look()
        if styles is None:
            return
        for style in styles.findall(_q("style")):
            style_id = str(style.get(_q("styleId"), ""))
            self._by_id[style_id] = style
            default = str(style.get(_q("default"), "")).lower() in ("1", "true", "on")
            if default and style.get(_q("type")) == "paragraph":
                self._default = style_id
        self.defaults = self.look(
            styles.find(f"{_q('docDefaults')}/{_q('rPrDefault')}/{_q('rPr')}")
        )

    def paragraph(self, style_id: str | None) -> tuple[str, _Look, _Block]:
        """A paragraph style's normalised name ("heading1"), look and settings."""
        name, look, block = self._resolve(style_id or self._default)
        return name, look.over(self.defaults), block

    def character(self, style_id: str) -> _Look:
        return self._resolve(style_id)[1]

    def _resolve(self, style_id: str) -> tuple[str, _Look, _Block]:
        cached = self._cache.get(style_id)
        if cached is not None:
            return cached
        chain: list[etree._Element] = []
        current = self._by_id.get(style_id)
        while current is not None and len(chain) < 20 and all(s is not current for s in chain):
            chain.append(current)
            current = self._by_id.get(_val(current, "basedOn") or "")
        look, block = _Look(), _Block()
        for style in chain:
            look = look.over(self.look(style.find(_q("rPr"))))
            block = block.over(_block(style.find(_PPR)))
        named = _val(chain[0], "name") if chain else None
        resolved = (re.sub(r"\s+", "", named or style_id).casefold(), look, block)
        self._cache[style_id] = resolved
        return resolved

    def look(self, rpr: etree._Element | None) -> _Look:
        if rpr is None:
            return _Look()
        underline = rpr.find(_q("u"))
        size = _number(_val(rpr, "sz"))
        color = _val(rpr, "color")
        return _Look(
            bold=_on(rpr.find(_q("b"))),
            italic=_on(rpr.find(_q("i"))),
            underline=(
                str(underline.get(_q("val"), "single")) != "none" if underline is not None else None
            ),
            color=f"#{color.lower()}" if color and _HEX.fullmatch(color) else None,
            size=size / 2 if size else None,
            font=self._font(rpr.find(_q("rFonts"))),
        )

    def _font(self, fonts: etree._Element | None) -> str | None:
        if fonts is None:
            return None
        named: str | None = fonts.get(_q("ascii")) or fonts.get(_q("hAnsi"))
        if named:
            return named
        theme = str(fonts.get(_q("asciiTheme")) or fonts.get(_q("hAnsiTheme")) or "")
        if theme.startswith("major"):
            return self._major
        if theme.startswith("minor"):
            return self._minor
        return None


def _theme_fonts(theme: etree._Element | None) -> tuple[str | None, str | None]:
    """The theme's heading and body fonts, which styles name as majorHAnsi / minorHAnsi."""
    if theme is None:
        return None, None

    def latin(kind: str) -> str | None:
        found = theme.find(f".//{{{_DRAWING}}}{kind}/{{{_DRAWING}}}latin")
        typeface: str | None = found.get("typeface") if found is not None else None
        return typeface or None

    return latin("majorFont"), latin("minorFont")


class _Numbering:
    """numbering.xml: whether a numbered paragraph is a bullet, a number, or neither."""

    def __init__(self, root: etree._Element | None) -> None:
        self._abstract: dict[str, etree._Element] = {}
        self._nums: dict[str, str] = {}
        if root is None:
            return
        for abstract in root.findall(_q("abstractNum")):
            self._abstract[str(abstract.get(_q("abstractNumId")))] = abstract
        for num in root.findall(_q("num")):
            self._nums[str(num.get(_q("numId")))] = _val(num, "abstractNumId") or ""

    def format(self, num_id: str, level: int) -> str | None:
        abstract = self._abstract.get(self._nums.get(num_id, ""))
        if abstract is None:
            return None
        for lvl in abstract.findall(_q("lvl")):
            if str(lvl.get(_q("ilvl"), "0")) == str(level):
                return _val(lvl, "numFmt")
        return None


# --- drawing the filled copy --------------------------------------------------------------


@dataclass(frozen=True)
class _Where:
    """Where blocks are being drawn."""

    rtl: bool
    #: In a table cell: no spacing paragraphs, no margins.
    cell: bool = False
    #: In a header row: bold.
    bold: bool = False
    #: In the page header or footer: small and grey.
    small: bool = False


class _Blocks:
    """The HTML of a run of blocks, with list paragraphs gathered into lists and empty
    paragraphs kept to one small gap."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._list: tuple[str, int] | None = None
        self._end = ""

    def add(self, html: str) -> None:
        self._close()
        self._parts.append(html)

    def spacer(self) -> None:
        self._close()
        if self._parts and self._parts[-1] not in (_SPACER, _RULE):
            self._parts.append(_SPACER)

    def rule(self) -> None:
        """A page break: a thin line across the page."""
        self._close()
        if self._parts and self._parts[-1] == _SPACER:
            self._parts[-1] = _RULE
        elif self._parts and self._parts[-1] != _RULE:
            self._parts.append(_RULE)

    def item(self, kind: str, level: int, html: str) -> None:
        if self._list != (kind, level):
            self._close()
            tag = "ul" if kind in _BULLETS else "ol"
            self._parts.append(
                f'<{tag} style="list-style-type:{kind}; -qt-list-indent:{level + 1}; '
                'margin-top:0px; margin-bottom:8px">'
            )
            self._list, self._end = (kind, level), f"</{tag}>"
        self._parts.append(html)

    def _close(self) -> None:
        if self._list is not None:
            self._parts.append(self._end)
            self._list = None

    def html(self) -> str:
        self._close()
        while self._parts and self._parts[-1] in (_SPACER, _RULE):
            self._parts.pop()
        return "".join(self._parts)


class _Line:
    """A paragraph's runs as HTML, the marks around each value turned into spans,
    each a link to its field in the paragraph's `color` (and `underline`)."""

    def __init__(self, seen: set[str], color: str = TEXT_COLOR, *, underline: bool = False) -> None:
        self._seen = seen
        self._color = color
        self._underline = underline
        self._field: tuple[str, bool] | None = None
        self.parts: list[str] = []
        self.visible = False
        self.page_break = False
        self.boxes: list[etree._Element] = []

    def add(self, text: str, css: str) -> None:
        for piece in _TOKEN.split(text):
            if not piece:
                continue
            if piece[0] == _OPEN and len(piece) > 1 and piece[-1] in (_FILLED, _EMPTY):
                key = piece[1:-1]
                self._field = (key, piece[-1] == _FILLED)
                self.parts.append(_anchor(key, self._seen))
            elif piece == _CLOSE:
                self._field = None
            else:
                self._chunk(piece.translate(_STRIP), css)

    def _chunk(self, text: str, css: str) -> None:
        if not text:
            return
        self.visible = self.visible or bool(text.strip())
        body = escape(text, quote=False).replace("\n", "<br>")
        if self._field is None:
            self.parts.append(f'<span style="{css}">{body}</span>' if css else body)
            return
        key, filled = self._field
        body = f'<span style="{FILLED_STYLE if filled else EMPTY_STYLE}">{body}</span>'
        # The link outside the run's span: a run's own colour still wins inside it.
        body = f'<span style="{css}">{body}</span>' if css else body
        self.parts.append(_link(key, body, self._color, underline=self._underline))


class _Page:
    def __init__(self, parts: Mapping[str, bytes]) -> None:
        from lxml import etree

        self._raw = parts
        self._parse = etree.fromstring
        document = self._xml("word/document.xml")
        if document is None or document.find(_q("body")) is None:
            raise ValueError("the file has no word/document.xml body")
        self._document = document
        self._styles = _Styles(self._xml("word/styles.xml"), self._xml("word/theme/theme1.xml"))
        self._numbering = _Numbering(self._xml("word/numbering.xml"))
        _name, normal, _block = self._styles.paragraph(None)
        self._size = min(max(normal.size or 11.0, 9.5), 12.0)
        self._seen: set[str] = set()
        self._rtl = self._right_to_left()
        #: Normal's font: a paragraph or run in another font says so.
        self._normal_font = normal.font
        #: The page's font. A right-to-left document's is the one its runs name for
        #: their script (w:cs), not the theme's Latin font.
        self._font = (self._script_font() if self._rtl else None) or normal.font

    def _xml(self, name: str) -> etree._Element | None:
        raw = self._raw.get(name)
        return self._parse(raw) if raw is not None else None

    def html(
        self,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
        names: Mapping[str, str],
    ) -> str:
        # The body first: a field's anchor goes to its first place there, not to the
        # page header above it.
        out = _Blocks()
        self._blocks(self._document.find(_q("body")), _Where(rtl=self._rtl), out)
        body = out.html()
        header, footer = self._furniture("header"), self._furniture("footer")
        content = [header, _RULE] if header else []
        content.append(body)
        missing = [item for item in fields if not item.leave_blank and item.key not in self._seen]
        if missing:
            content.append(
                f'<p style="color:{MUTED_COLOR}; font-size:9pt; margin-top:12px; '
                'margin-bottom:4px"><i>Also asked for, not placed on the page:</i></p>'
            )
            content.append(_rows(missing, values, names, self._seen))
        if footer:
            content += [_RULE, footer]
        font = f"'{_safe(self._font)}', {_SERIF}" if self._font else _SERIF
        return _document("".join(content), font=font, size=self._size, rtl=self._rtl)

    def _right_to_left(self) -> bool:
        """Most of the body's paragraphs with text are right to left."""
        body = self._document.find(_q("body"))
        section = body.find(_q("sectPr"))
        if section is not None and _on(section.find(_q("bidi"))):
            return True
        total = rtl = 0
        for paragraph in body.iter(_P):
            if not "".join(t.text or "" for t in paragraph.iter(_T)).strip():
                continue
            ppr = paragraph.find(_PPR)
            block = _block(ppr).over(self._styles.paragraph(_val(ppr, "pStyle"))[2])
            total += 1
            rtl += bool(block.bidi)
        return total > 0 and rtl * 2 > total

    def _script_font(self) -> str | None:
        for fonts in self._document.iter(_q("rFonts")):
            name: str | None = fonts.get(_q("cs"))
            if name:
                return name
        return None

    # --- blocks ------------------------------------------------------------------------

    def _blocks(self, container: etree._Element, where: _Where, out: _Blocks) -> None:
        for child in container:
            if child.tag == _P:
                self._paragraph(child, where, out)
            elif child.tag == _TBL:
                out.add(self._table(child, where))
            elif child.tag == _SDT:
                content = child.find(_SDT_CONTENT)
                if content is not None:
                    self._blocks(content, where, out)
            elif child.tag in _BLOCK_WRAPPERS:
                self._blocks(child, where, out)

    def _paragraph(self, paragraph: etree._Element, where: _Where, out: _Blocks) -> None:
        ppr = paragraph.find(_PPR)
        name, look, style_block = self._styles.paragraph(_val(ppr, "pStyle"))
        block = _block(ppr).over(style_block)
        level = 0 if where.small else _heading(name, block.outline)
        if where.bold:
            look = replace(look, bold=True)
        # The paragraph's colour, as _css gives it, for the links its values are.
        color = look.color or (HEADING_COLOR if level else MUTED_COLOR if where.small else None)
        line = self._line(
            paragraph, look, sizes=not level and not where.small, color=color or TEXT_COLOR
        )
        if block.break_before and not where.cell:
            out.rule()
        if not line.visible:
            if line.page_break and not where.cell:
                out.rule()
            elif not where.cell:
                out.spacer()
        else:
            rtl = where.rtl or bool(block.bidi)
            align = _align(block.align, rtl)
            attributes = f' align="{align}"' if rtl or align != "left" else ""
            if rtl and not where.rtl:
                attributes += ' dir="rtl"'
            kind = None if level else self._list_kind(name, block)
            css = self._css(look, level, block, where, listed=kind is not None, rtl=rtl)
            text = "".join(line.parts)
            if level:
                out.add(f'<h{level}{attributes} style="{css}">{text}</h{level}>')
                if block.rule_below:
                    out.add(_RULE)
            elif kind is not None:
                out.item(kind, block.level or 0, f'<li{attributes} style="{css}">{text}</li>')
            else:
                out.add(f'<p{attributes} style="{css}">{text}</p>')
            if line.page_break and not where.cell:
                out.rule()
        for box in line.boxes:
            self._blocks(box, where, out)

    def _list_kind(self, name: str, block: _Block) -> str | None:
        """The list-style-type of a list paragraph; None for any other."""
        if block.num_id is not None:
            if block.num_id == "0":
                return None
            found = self._numbering.format(block.num_id, block.level or 0)
            if found == "none":
                return None
            kind = _LIST_TYPES.get(found, "decimal") if found else "disc"
        elif "bullet" in name:
            kind = "disc"
        elif name.startswith("listnumber"):
            kind = "decimal"
        else:
            return None
        if kind == "disc":
            kind = _BULLETS[min(block.level or 0, 2)]
        return kind

    def _css(
        self, look: _Look, level: int, block: _Block, where: _Where, *, listed: bool, rtl: bool
    ) -> str:
        css = ["white-space:pre-wrap"]
        if level:
            css += [
                f"font-size:{_HEADING_PT[level]:g}pt",
                f"color:{look.color or HEADING_COLOR}",
                f"font-weight:{'bold' if look.bold else 'normal'}",
                "margin-top:4px" if level == 1 else "margin-top:14px",
                "margin-bottom:6px",
            ]
        else:
            if where.small:
                css += ["font-size:8.5pt", f"color:{look.color or MUTED_COLOR}"]
            else:
                if look.color:
                    css.append(f"color:{look.color}")
                if look.size and abs(look.size - self._size) >= 1.5:
                    css.append(f"font-size:{min(max(look.size, 8.0), 22.0):g}pt")
            if look.bold:
                css.append("font-weight:bold")
            tight = where.cell or where.small or listed
            css += ["margin-top:0px", f"margin-bottom:{2 if tight else 8}px"]
        if look.italic:
            css.append("font-style:italic")
        if look.underline:
            css.append("text-decoration:underline")
        if look.font and look.font != self._normal_font:
            css.append(f"font-family:'{_safe(look.font)}', {_SERIF}")
        if block.indent and block.indent > 0 and not listed and not level:
            side = "right" if rtl else "left"
            css.append(f"margin-{side}:{min(block.indent // 15, 160)}px")
        return "; ".join(css)

    def _line(self, paragraph: etree._Element, base: _Look, *, sizes: bool, color: str) -> _Line:
        line = _Line(self._seen, color, underline=bool(base.underline))
        for run in _runs(paragraph):
            css = self._run_css(run, base, sizes=sizes)
            for child in run:
                tag = child.tag
                if tag == _T:
                    line.add(child.text or "", css)
                elif tag in (_q("tab"), _q("ptab")):
                    line.add("\t", css)
                elif tag in (_q("br"), _q("cr")):
                    if child.get(_q("type")) == "page":
                        line.page_break = True
                    else:
                        line.add("\n", css)
                elif tag == _q("noBreakHyphen"):
                    line.add("-", css)
                elif isinstance(tag, str):
                    line.boxes += [
                        box
                        for box in child.iter(_TXBX)
                        if not any(a.tag == _FALLBACK for a in box.iterancestors())
                    ]
        return line

    def _run_css(self, run: etree._Element, base: _Look, *, sizes: bool) -> str:
        rpr = run.find(_q("rPr"))
        if rpr is None:
            return ""
        look = self._styles.look(rpr)
        character = _val(rpr, "rStyle")
        if character:
            look = look.over(self._styles.character(character))
        css = []
        if look.bold is not None and look.bold != bool(base.bold):
            css.append(f"font-weight:{'bold' if look.bold else 'normal'}")
        if look.italic is not None and look.italic != bool(base.italic):
            css.append(f"font-style:{'italic' if look.italic else 'normal'}")
        if look.underline is not None and look.underline != bool(base.underline):
            css.append(f"text-decoration:{'underline' if look.underline else 'none'}")
        if look.color and look.color != base.color:
            css.append(f"color:{look.color}")
        if sizes and look.size and abs(look.size - (base.size or self._size)) >= 1.5:
            css.append(f"font-size:{min(max(look.size, 8.0), 22.0):g}pt")
        if look.font and look.font != (base.font or self._normal_font):
            css.append(f"font-family:'{_safe(look.font)}', {_SERIF}")
        return "; ".join(css)

    # --- tables ----------------------------------------------------------------------------

    def _table(self, table: etree._Element, where: _Where) -> str:
        rows = table.findall(_TR)
        properties = table.find(_q("tblPr"))
        visual = properties.find(_q("bidiVisual")) if properties is not None else None
        rtl = where.rtl or bool(_on(visual))
        grid = [
            _number(column.get(_q("w"))) or 0
            for column in table.findall(f"{_q('tblGrid')}/{_q('gridCol')}")
        ]
        total = sum(grid)
        # Each row's cells with the grid column they start in, their span, and their
        # vertical merge: None, "restart" or "continue".
        layout: list[list[tuple[etree._Element, int, int, str | None]]] = []
        for row in rows:
            cells, column = [], 0
            for cell in row.findall(_TC):
                tcpr = cell.find(_q("tcPr"))
                span = _number(_val(tcpr, "gridSpan")) or 1
                merge = tcpr.find(_q("vMerge")) if tcpr is not None else None
                merged = str(merge.get(_q("val"), "continue")) if merge is not None else None
                cells.append((cell, column, span, merged))
                column += span
            layout.append(cells)
        header = _header_row(rows, layout, properties)
        html = [_table_open()]
        for r, cells in enumerate(layout):
            shown = []
            for cell, column, span, merged in cells:
                if merged == "continue":
                    continue
                attributes = ' valign="top"'
                if span > 1:
                    attributes += f' colspan="{span}"'
                if merged == "restart":
                    down = _rows_merged(layout, r, column)
                    if down > 1:
                        attributes += f' rowspan="{down}"'
                if r == 0 and total:
                    attributes += f' width="{sum(grid[column : column + span]) * 100 // total}%"'
                fill = _shading(cell) or (HEADER_ROW_COLOR if header and r == 0 else None)
                if fill:
                    attributes += f' bgcolor="{fill}"'
                out = _Blocks()
                inside = _Where(rtl=where.rtl, cell=True, bold=header and r == 0, small=where.small)
                self._blocks(cell, inside, out)
                shown.append(f"<td{attributes}>{out.html() or '&nbsp;'}</td>")
            if rtl:  # Qt lays a table's columns left to right whatever its direction
                shown.reverse()
            html.append(f"<tr>{''.join(shown)}</tr>")
        html.append("</table>")
        return "".join(html)

    # --- page header and footer -----------------------------------------------------------

    def _furniture(self, kind: str) -> str:
        """The page header or footer the document's sections use, small and grey."""
        out = _Blocks()
        for name in self._furniture_parts(kind):
            root = self._xml(name)
            if root is not None:
                self._blocks(root, _Where(rtl=self._rtl, small=True), out)
        return out.html()

    def _furniture_parts(self, kind: str) -> list[str]:
        rels = self._xml("word/_rels/document.xml.rels")
        targets: dict[str, str] = {}
        for rel in rels.iter(_RELATIONSHIP) if rels is not None else []:
            target = str(rel.get("Target", ""))
            path = target.lstrip("/") if target.startswith("/") else f"word/{target}"
            targets[str(rel.get("Id", ""))] = posixpath.normpath(path)
        names: list[str] = []
        for section in self._document.iter(_q("sectPr")):
            refs = {
                str(ref.get(_q("type"), "default")): str(ref.get(_R_ID, ""))
                for ref in section.findall(_q(f"{kind}Reference"))
            }
            wanted = ["first"] if _on(section.find(_q("titlePg"))) else []
            for which in [*wanted, "default"]:
                name = targets.get(refs.get(which, ""), "")
                if name in self._raw and name not in names:
                    names.append(name)
        return names


def _runs(element: etree._Element) -> Iterator[etree._Element]:
    """A paragraph's runs in order, through hyperlinks, fields, content controls and
    insertions; not deleted text, and not the paragraphs of a text box inside it."""
    for child in element:
        if child.tag == _R:
            yield child
        elif child.tag == _SDT:
            content = child.find(_SDT_CONTENT)
            if content is not None:
                yield from _runs(content)
        elif isinstance(child.tag, str) and child.tag not in _NOT_TEXT:
            yield from _runs(child)


def _heading(name: str, outline: int | None) -> int:
    """1 for the Title style, 2 for Heading 1, 3 for Heading 2 and below, 0 for text."""
    if name == "title":
        return 1
    found = re.fullmatch(r"heading(\d)", name)
    level = int(found.group(1)) - 1 if found else outline
    if level is None or not 0 <= level <= 8:
        return 0
    return 2 if level == 0 else 3


def _align(jc: str | None, rtl: bool) -> str:
    """Word's jc as an HTML align. In a right-to-left paragraph "left"/"start" is the
    start of the line, its right side."""
    if jc == "center":
        return "center"
    if jc in ("both", "distribute"):
        return "justify"
    end = jc in ("right", "end")
    if rtl:
        return "left" if end else "right"
    return "right" if end else "left"


def _header_row(
    rows: list[etree._Element],
    layout: list[list[tuple[etree._Element, int, int, str | None]]],
    properties: etree._Element | None,
) -> bool:
    """The first row names the columns: marked as a header row, or every cell of it
    has text, and none of it is a place to fill."""
    if len(rows) < 2:
        return False
    if _on(rows[0].find(f"{_q('trPr')}/{_q('tblHeader')}")):
        return True
    look = properties.find(_q("tblLook")) if properties is not None else None
    if look is not None and look.get(_q("firstRow")) == "0":
        return False
    if len(layout[0]) < 2:
        return False
    for cell, *_rest in layout[0]:
        text = "".join(t.text or "" for t in cell.iter(_T)).strip()
        if not text or text != text.translate(_STRIP) or BLANK.search(text):
            return False
        if PLACEHOLDER.search(text) or BRACKET.fullmatch(text):
            return False
    return True


def _rows_merged(
    layout: list[list[tuple[etree._Element, int, int, str | None]]], row: int, column: int
) -> int:
    """How many rows a vertically merged cell starting at (row, column) covers."""
    count = 1
    for cells in layout[row + 1 :]:
        if not any(c == column and merged == "continue" for _cell, c, _s, merged in cells):
            break
        count += 1
    return count


def _shading(cell: etree._Element) -> str | None:
    shading = cell.find(f"{_q('tcPr')}/{_q('shd')}")
    fill = str(shading.get(_q("fill"), "")) if shading is not None else ""
    return f"#{fill.lower()}" if _HEX.fullmatch(fill) and fill.lower() != "ffffff" else None


def _safe(font: str | None) -> str:
    """A font name fit to sit in quotes in a style attribute."""
    return re.sub(r"[\"'<>;&]", "", font or "")
