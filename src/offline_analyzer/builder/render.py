"""The state drawn as a file: Word, a PDF of it, Markdown, HTML or plain text.

Plain and modern by default: one font, black text, clear headings, no boxes or bands.
Everything the typography and layout say is drawn from them -- fonts, sizes, line
height, spacing, margins, page size and orientation, one or two columns, alignment,
the bullet, a line under headings, one accent colour -- so a setting changed is a page
changed.

A template is drawn with its `{{placeholders}}` showing. A document is drawn without
the ones nothing filled: a line that needs one is left out, and a section left with
nothing is left out too (they are listed in `state.fill.missing`, never invented).
"""

from __future__ import annotations

import html
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from offline_analyzer.builder.state import (
    BULLETS,
    PLACEHOLDER,
    DocState,
    Entry,
    Section,
)

_CM_PER_INCH = 2.54
#: Between the items of a list drawn on one line.
INLINE_JOIN = "  \u00b7  "
_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)")


class PdfConverter(Protocol):
    def to_pdf(self, source: Path, target: Path) -> Path | None: ...


# --- what is drawn -------------------------------------------------------------------


def drawn(state: DocState) -> DocState:
    """What is put on the page: a template as it is; a document without the lines its
    unfilled placeholders are in, and without sections left empty."""
    if state.role == "template":
        return state
    shown = state.model_copy(deep=True)

    def keep(text: str) -> bool:
        return not PLACEHOLDER.search(text)

    header = shown.header
    header.title = header.title if keep(header.title) else ""
    header.subtitle = header.subtitle if keep(header.subtitle) else ""
    header.details = [d for d in header.details if keep(d)]
    sections = []
    for section in shown.sections:
        section.paragraphs = [p for p in section.paragraphs if keep(p)]
        section.items = [i for i in section.items if keep(i)]
        section.signers = [s for s in section.signers if keep(s)]
        section.pairs = [p for p in section.pairs if keep(p.value) and keep(p.label)]
        entries = []
        for entry in section.entries:
            for name in ("title", "org", "location", "dates", "text"):
                if not keep(getattr(entry, name)):
                    setattr(entry, name, "")
            entry.bullets = [b for b in entry.bullets if keep(b)]
            if any(t.strip() for t in entry.texts()):
                entries.append(entry)
        section.entries = entries
        if section.table is not None:
            # A cell nobody filled is left empty; a row with nothing in it goes.
            rows = [[c if keep(c) else "" for c in r] for r in section.table.rows]
            section.table.rows = [r for r in rows if any(c.strip() for c in r)]
            if not section.table.rows:
                section.table = None
        if not keep(section.title):
            continue
        if section.kind == "signature" or not section.is_empty():
            sections.append(section)
    shown.sections = sections
    return shown


def write(
    state: DocState,
    path: Path,
    *,
    converter: PdfConverter | None = None,
) -> Path:
    """Draw `state` at `path` -- in place: written beside it first, then put over it, so
    a failed drawing never leaves half a file. Returns `path`."""
    suffix = path.suffix.lower().lstrip(".")
    shown = drawn(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".drawing-", suffix=path.suffix, dir=path.parent)
    os.close(handle)
    scratch = Path(temporary)
    try:
        if suffix == "docx":
            write_docx(shown, scratch)
        elif suffix == "pdf":
            pdf_of(shown, scratch, converter)
        elif suffix in ("md", "markdown"):
            scratch.write_text(markdown(shown), encoding="utf-8")
        elif suffix in ("html", "htm"):
            scratch.write_text(to_html(shown), encoding="utf-8")
        elif suffix == "txt":
            scratch.write_text(plain_text(shown), encoding="utf-8")
        else:
            raise ValueError(f"Cannot write a .{suffix} file")
        _replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)
    return path


def _replace(source: Path, target: Path) -> None:
    try:
        os.replace(source, target)
    except PermissionError as exc:
        raise PermissionError(
            f"{target.name} is open in another program; close it and ask again."
        ) from exc


def pdf_of(state: DocState, target: Path, converter: PdfConverter | None) -> Path:
    """A PDF of the Word drawing, through LibreOffice."""
    if converter is None:
        raise ValueError("A PDF cannot be made on this computer (LibreOffice is not here).")
    with tempfile.TemporaryDirectory(prefix="oa-pdf-") as scratch:
        word = Path(scratch) / "document.docx"
        write_docx(state, word)
        made = Path(scratch) / "document.pdf"
        converter.to_pdf(word, made)
        if not made.is_file():
            raise ValueError("LibreOffice did not make the PDF.")
        os.replace(made, target) if target.parent == made.parent else _copy(made, target)
    return target


def _copy(source: Path, target: Path) -> None:
    target.write_bytes(source.read_bytes())


# --- Word ------------------------------------------------------------------------------


def write_docx(state: DocState, path: Path) -> Path:
    from docx import Document

    document = Document()
    _page(document, state)
    _styles(document, state)
    body = document
    _header(body, state)
    main = [s for s in state.sections if state.layout.columns == 1 or s.column == "main"]
    side = [s for s in state.sections if state.layout.columns == 2 and s.column == "side"]
    if state.layout.columns == 2 and side:
        _two_columns(document, state, main, side)
    else:
        width = state.layout.text_width_cm()
        for section in state.sections:
            _section(document, state, section, width)
    _trim_start(document)
    if state.formats:
        from offline_analyzer.templates import word_format

        word_format.apply_document(document, state.formats)
    document.core_properties.title = state.header.title or state.name
    document.save(str(path))
    return path


def _page(document: Any, state: DocState) -> None:
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm

    section = document.sections[0]
    width, height = state.layout.page_cm()
    section.orientation = (
        WD_ORIENT.LANDSCAPE if state.layout.orientation == "landscape" else WD_ORIENT.PORTRAIT
    )
    section.page_width, section.page_height = Cm(width), Cm(height)
    section.top_margin = Cm(state.layout.margin_top)
    section.bottom_margin = Cm(state.layout.margin_bottom)
    section.left_margin = Cm(state.layout.margin_left)
    section.right_margin = Cm(state.layout.margin_right)
    section.header_distance = section.footer_distance = Cm(min(1.0, state.layout.margin_top / 2))


def _rgb(hex_color: str | None) -> Any:
    from docx.shared import RGBColor

    return RGBColor.from_string((hex_color or "#000000").lstrip("#").upper())


def _fonts(element: Any, family: str) -> None:
    """All four font slots, so Arabic and East Asian text use it too."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r_pr = element.get_or_add_rPr()
    fonts = r_pr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, fonts)
    for slot in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(slot), family)
    # A theme font named beside it wins over the name: every heading came out in Calibri
    # or Times New Roman whatever the template chose (2026-11-10; word_look does the same).
    for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        fonts.attrib.pop(qn(f"w:{attribute}"), None)


def _cs_size(element: Any, size: float) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r_pr = element.get_or_add_rPr()
    cs = r_pr.find(qn("w:szCs"))
    if cs is None:
        cs = OxmlElement("w:szCs")
        r_pr.append(cs)
    cs.set(qn("w:val"), str(round(size * 2)))


def _styles(document: Any, state: DocState) -> None:
    from docx.shared import Pt

    t = state.typography
    normal = document.styles["Normal"]
    normal.font.name = t.body_font
    _fonts(normal.element, t.body_font)
    normal.font.size = Pt(t.body_size)
    _cs_size(normal.element, t.body_size)
    normal.font.bold = t.body_bold or None
    if t.body_bold:
        _cs_mark(normal.element, "w:bCs")
    normal.font.italic = t.body_italic or None
    normal.font.color.rgb = _rgb(t.text_color or "#000000")
    fmt = normal.paragraph_format
    fmt.line_spacing = t.line_height
    fmt.space_before = Pt(0)
    fmt.space_after = Pt(t.paragraph_spacing)
    fmt.alignment = _alignment(t.align, state.rtl)
    accent = t.accent
    for name, size, bold in (
        ("Title", t.title_size, t.title_bold),
        ("Heading 1", t.heading_size, t.heading_bold),
    ):
        style = document.styles[name]
        style.font.name = t.headings
        _fonts(style.element, t.headings)
        style.font.size = Pt(size)
        _cs_size(style.element, size)
        style.font.bold = bold
        if bold:
            _cs_mark(style.element, "w:bCs")
        style.font.italic = t.heading_italic if name == "Heading 1" else False
        style.font.all_caps = t.heading_upper if name == "Heading 1" else False
        style.font.color.rgb = _rgb(accent)
        pf = style.paragraph_format
        pf.line_spacing = 1.0
        pf.keep_with_next = True
        if name == "Title":
            pf.space_before, pf.space_after = Pt(0), Pt(2)
            pf.alignment = _alignment(t.title_align, state.rtl)
            _no_title_border(style)
        else:
            pf.space_before = Pt(t.section_spacing)
            pf.space_after = Pt(max(2.0, t.paragraph_spacing))
            # A heading of a justified page starts where its lines start: on the right in
            # Arabic -- "left" put every Arabic heading on the far side (2026-11-10).
            start = "right" if state.rtl else "left"
            pf.alignment = _alignment(t.align if t.align != "justify" else start, state.rtl)


def _no_title_border(style: Any) -> None:
    """Word's Title style has a line under it; plain means none."""
    from docx.oxml.ns import qn

    p_pr = style.element.find(qn("w:pPr"))
    if p_pr is not None:
        for border in p_pr.findall(qn("w:pBdr")):
            p_pr.remove(border)


def _alignment(align: str, rtl: bool) -> Any:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    if rtl:
        # In a right-to-left paragraph Word and LibreOffice read "left" as its start --
        # the right: the side asked for is the other one in the file.
        align = {"left": "right", "right": "left"}.get(align, align)
    return {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
    }[align]


def _rtl(paragraph: Any, state: DocState) -> None:
    """A paragraph drawn in its own text's direction: Arabic right to left, English left
    to right -- whatever the document's language (a mixed document reads right)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    arabic, latin = _scripts(paragraph.text)
    if not state.rtl and arabic <= latin:
        return  # English in an English document: as it is
    if state.rtl and latin > arabic:
        if len(paragraph.text.split()) <= 8:
            # A short Latin line in an Arabic document -- an email, a phone, "TypeScript ·
            # React" -- on the document's side, the right (2026-11-09: an Arabic CV's email
            # and skills sat alone on the left); its text still left to right.
            paragraph.paragraph_format.alignment = _alignment("right", False)
            return
        # An English paragraph in an Arabic document: left to right, from the left.
        paragraph.paragraph_format.alignment = _alignment("left", False)
        return
    if not state.rtl:
        # An Arabic paragraph in an English document: right to left, from the right.
        paragraph.paragraph_format.alignment = _alignment("right", True)

    p_pr = paragraph._p.get_or_add_pPr()
    if p_pr.find(qn("w:bidi")) is None:
        p_pr.append(OxmlElement("w:bidi"))
    for run in paragraph.runs:
        r_pr = run._r.get_or_add_rPr()
        if r_pr.find(qn("w:rtl")) is None:
            r_pr.append(OxmlElement("w:rtl"))


def _scripts(text: str) -> tuple[int, int]:
    """(Arabic letters, Latin letters) in `text`, placeholders aside."""
    bare = PLACEHOLDER.sub("", text)
    return len(re.findall(r"[\u0600-\u06ff]", bare)), len(re.findall(r"[A-Za-z]", bare))


def _add(container: Any, style: str | None = None) -> Any:
    """A paragraph at the end of `container` -- a document or a table cell (a cell's
    own first, empty paragraph is used first)."""
    paragraphs = getattr(container, "paragraphs", [])
    if (
        hasattr(container, "_tc")
        and len(paragraphs) == 1
        and not paragraphs[0].text
        and not paragraphs[0].runs
        and not getattr(container, "_oa_used", False)
    ):
        container._oa_used = True
        paragraph = paragraphs[0]
        if style:
            paragraph.style = style
        return paragraph
    return container.add_paragraph(style=style)


def _runs(paragraph: Any, text: str, state: DocState, look: dict[str, Any] | None = None) -> None:
    """`text` with its **bold** and *italic* marks drawn, in the section's look."""
    from docx.shared import Pt

    look = look or {}
    if state.rtl:
        # "{{project_title}}" inside Arabic: kept left to right, braces and all.
        text = PLACEHOLDER.sub(lambda m: "\u200e" + m.group(0) + "\u200e", text)
    for part in _INLINE.split(text):
        if not part:
            continue
        bold = part.startswith("**") and part.endswith("**")
        italic = not bold and part.startswith("*") and part.endswith("*") and len(part) > 2
        words = part[2:-2] if bold else part[1:-1] if italic else part
        run = paragraph.add_run(words)
        if bold or look.get("bold"):
            run.bold = True
            _cs_mark(run._r, "w:bCs")
        if italic or look.get("italic"):
            run.italic = True
            _cs_mark(run._r, "w:iCs")
        if look.get("size"):
            run.font.size = Pt(look["size"])
            _cs_size(run._r, look["size"])
        if look.get("font"):
            run.font.name = look["font"]
            _fonts(run._r, look["font"])
        if look.get("color"):
            run.font.color.rgb = _rgb(look["color"])


def _shade(cell: Any, colour: str) -> None:
    """A table cell's background ("table header light grey")."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = cell._tc.get_or_add_tcPr()
    for old in properties.findall(qn("w:shd")):
        properties.remove(old)
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), colour.lstrip("#").upper())
    properties.append(shading)


def _look(section: Section) -> dict[str, Any]:
    style = section.style
    return {
        k: v
        for k, v in (
            ("size", style.size),
            ("font", style.font),
            ("bold", style.bold),
            ("italic", style.italic),
            ("color", style.color),
        )
        if v is not None
    }


def _header(container: Any, state: DocState) -> None:
    from docx.shared import Pt

    header, t = state.header, state.typography
    if header.title:
        title = _add(container, "Title")
        _runs(title, header.title, state)
        _rtl(title, state)
    if header.subtitle:
        line = _add(container)
        _runs(line, header.subtitle, state, {"size": round(t.body_size + 1.5, 1)})
        line.paragraph_format.alignment = _alignment(t.title_align, state.rtl)
        line.paragraph_format.space_after = Pt(2)
        _rtl(line, state)
    if header.details:
        line = _add(container)
        _runs(line, "  |  ".join(header.details), state, {"size": max(8.0, t.body_size - 0.5)})
        line.paragraph_format.alignment = _alignment(t.title_align, state.rtl)
        _rtl(line, state)


def _section(container: Any, state: DocState, section: Section, width_cm: float) -> None:
    from docx.shared import Pt

    t = state.typography
    look = _look(section)
    first_index = len(getattr(container, "paragraphs", []))
    if section.title and not section.hide_title:
        heading = _add(container, "Heading 1")
        _runs(heading, section.title, state)
        if section.style.align:
            heading.paragraph_format.alignment = _alignment(section.style.align, state.rtl)
        if t.dividers:
            _rule_under(heading, t.accent or "#7F7F7F")
        _rtl(heading, state)
    align = section.style.align
    if section.kind == "text" or (
        section.kind not in ("list", "entries", "pairs", "table", "signature")
    ):
        for text in section.paragraphs:
            paragraph = _add(container)
            if "\t" in text:
                # "3. Results<tab>7": the contents, its page number at the far edge after
                # a dotted leader.
                from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
                from docx.shared import Cm

                paragraph.paragraph_format.tab_stops.add_tab_stop(
                    Cm(max(1.0, width_cm - 0.05)), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS
                )
            sub_heading = (
                text.startswith("**")
                and text.endswith("**")
                and text.count("**") == 2
                and len(text.split()) <= 10
            )
            _runs(
                paragraph,
                text,
                state,
                {**look, "size": look.get("size") or state.typography.body_size + 1,
                 "color": look.get("color") or state.typography.accent or None}
                if sub_heading
                else look,
            )  # fmt: skip
            if sub_heading:
                # A sub-heading: kept with the paragraph under it, a little air above.
                from docx.shared import Pt

                paragraph.paragraph_format.keep_with_next = True
                paragraph.paragraph_format.space_before = Pt(4)
                paragraph.paragraph_format.space_after = Pt(2)
            if align:
                paragraph.paragraph_format.alignment = _alignment(align, state.rtl)
            _rtl(paragraph, state)
    if section.kind == "list" and section.inline and section.items:
        paragraph = _add(container)
        _runs(paragraph, INLINE_JOIN.join(section.items), state, look)
        if align:
            paragraph.paragraph_format.alignment = _alignment(align, state.rtl)
        _rtl(paragraph, state)
    elif section.kind == "list":
        for n, item in enumerate(section.items, 1):
            _bullet(container, state, item, n, look)
        for text in section.paragraphs:
            paragraph = _add(container)
            _runs(paragraph, text, state, look)
            _rtl(paragraph, state)
    elif section.kind == "entries":
        for entry in section.entries:
            _entry(container, state, entry, width_cm, look)
    elif section.kind == "pairs":
        for pair in section.pairs:
            paragraph = _add(container)
            if pair.label:
                _runs(paragraph, f"**{pair.label}:** ", state, look)
            _runs(paragraph, pair.value, state, look)
            paragraph.paragraph_format.space_after = Pt(max(1.0, t.paragraph_spacing / 2))
            _rtl(paragraph, state)
    elif section.kind == "table" and section.table is not None:
        _table(container, state, section, look, width_cm)
        for chart in section.charts:
            _chart(container, state, section, chart, width_cm)
    elif section.kind == "signature":
        _signatures(container, state, section, look)
    if section.style.space_before is not None:
        paragraphs = getattr(container, "paragraphs", [])
        if len(paragraphs) > first_index:
            paragraphs[first_index].paragraph_format.space_before = Pt(section.style.space_before)


def _rule_under(paragraph: Any, hex_color: str) -> None:
    from docx.oxml import parse_xml

    p_pr = paragraph._p.get_or_add_pPr()
    p_pr.append(
        parse_xml(
            '<w:pBdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:bottom w:val="single" w:sz="6" w:space="1" w:color="{hex_color.lstrip("#")}"/>'
            "</w:pBdr>"
        )
    )


def _bullet(container: Any, state: DocState, text: str, n: int, look: dict[str, Any]) -> None:
    from docx.shared import Cm, Pt

    t = state.typography
    paragraph = _add(container)
    fmt = paragraph.paragraph_format
    mark = f"{n}." if t.bullet == "number" else BULLETS.get(t.bullet, "•")
    if mark:
        fmt.left_indent, fmt.first_line_indent = Cm(0.55), Cm(-0.4)
        fmt.tab_stops.add_tab_stop(Cm(0.55))
        _runs(paragraph, f"{mark}\t", state, look)
    _runs(paragraph, text, state, look)
    fmt.space_after = Pt(max(0.0, t.paragraph_spacing * 0.5))
    if look.get("align"):
        fmt.alignment = _alignment(look["align"], state.rtl)
    _rtl(paragraph, state)


#: A point this short goes on one line with the others when entries are compact.
_SHORT_POINT = 6


def _entry(
    container: Any, state: DocState, entry: Entry, width_cm: float, look: dict[str, Any]
) -> None:
    from docx.enum.text import WD_TAB_ALIGNMENT
    from docx.shared import Cm, Pt

    t = state.typography
    first = _add(container)
    first.paragraph_format.keep_with_next = True
    first.paragraph_format.space_after = Pt(0)
    compact = t.compact_entries
    head = ", ".join(
        part for part in (f"**{entry.title}**" if entry.title else "", entry.org) if part
    )
    if compact and entry.location:
        head = f"{head} \u2014 *{entry.location}*" if head else f"*{entry.location}*"
    short = [b for b in entry.bullets if len(b.split()) <= _SHORT_POINT]
    merged = compact and short and len(short) == len(entry.bullets)
    text = entry.text
    if merged:
        text = " \u00b7 ".join([p for p in [entry.text, *entry.bullets] if p])
    if head:
        _runs(first, head, state, look)
    if entry.dates:
        first.paragraph_format.tab_stops.add_tab_stop(
            Cm(max(1.0, width_cm - 0.05)), WD_TAB_ALIGNMENT.RIGHT
        )
        _runs(first, f"\t{entry.dates}" if head else entry.dates, state, look)
    _rtl(first, state)
    if entry.location and not compact:
        where = _add(container)
        _runs(where, f"*{entry.location}*", state, look)
        where.paragraph_format.space_after = Pt(0)
        _rtl(where, state)
    if text:
        paragraph = _add(container)
        _runs(paragraph, text, state, look)
        paragraph.paragraph_format.space_after = Pt(max(0.0, t.paragraph_spacing * 0.5))
        _rtl(paragraph, state)
    for n, bullet in enumerate([] if merged else entry.bullets, 1):
        _bullet(container, state, bullet, n, look)
    drawn_more = (entry.location and not compact) or text or (entry.bullets and not merged)
    spacer_after = first if not drawn_more else None
    if spacer_after is not None:
        spacer_after.paragraph_format.space_after = Pt(t.paragraph_spacing)
    else:
        last = container.paragraphs[-1]
        last.paragraph_format.space_after = Pt(t.paragraph_spacing)


def _table(
    container: Any,
    state: DocState,
    section: Section,
    look: dict[str, Any],
    width_cm: float | None = None,
) -> None:
    from docx.shared import Pt

    table_spec = section.table
    assert table_spec is not None
    width = max(len(table_spec.columns), max((len(r) for r in table_spec.rows), default=0), 1)
    rows = ([table_spec.columns] if table_spec.columns else []) + table_spec.rows
    table = container.add_table(rows=len(rows), cols=width)
    table.style = "Table Grid"
    if state.rtl:
        _right_to_left(table)
    for r, row in enumerate(rows):
        bold_row = (r == 0 and bool(table_spec.columns)) or (
            table_spec.total_row and r == len(rows) - 1
        )
        for c in range(width):
            cell = table.cell(r, c)
            paragraph = cell.paragraphs[0]
            text = row[c] if c < len(row) else ""
            _runs(paragraph, text, state, {**look, "bold": True} if bold_row else look)
            paragraph.paragraph_format.space_after = Pt(0)
            # Rows held together, so a short table is not split with its last row alone
            # on the next page (2026-11-09, the annual report's table 1).
            paragraph.paragraph_format.keep_with_next = r < len(rows) - 1 or bool(section.charts)
            _rtl(paragraph, state)
            if r == 0 and table_spec.columns and state.typography.table_header_color:
                _shade(cell, state.typography.table_header_color)
        _row_whole(table.rows[r], header=r == 0 and bool(table_spec.columns))
    _column_widths(table, rows, width_cm or state.layout.text_width_cm())
    if hasattr(container, "add_paragraph"):
        gap = _add(container)
        gap.paragraph_format.space_after = Pt(0)


def _signatures(container: Any, state: DocState, section: Section, look: dict[str, Any]) -> None:
    from docx.shared import Pt

    for signer in section.signers or [""]:
        gap = _add(container)
        gap.paragraph_format.space_before = Pt(18)
        _runs(gap, "_" * 32, state, look)
        gap.paragraph_format.space_after = Pt(0)
        _rtl(gap, state)  # the line on the name's side (2026-11-06: left, under a right name)
        if signer:
            name = _add(container)
            _runs(name, signer, state, look)
            _rtl(name, state)


def _two_columns(document: Any, state: DocState, main: list[Section], side: list[Section]) -> None:
    from docx.shared import Cm

    width = state.layout.text_width_cm()
    side_w = round(width * state.layout.side_width, 2)
    gap = 0.5
    main_w = round(width - side_w - gap, 2)
    table = document.add_table(rows=1, cols=3)
    _no_borders(table)
    if state.rtl:
        _right_to_left(table)  # the side column on the right
    table.autofit = False
    order = (side_w, gap, main_w) if state.layout.side == "left" else (main_w, gap, side_w)
    for n, cm in enumerate(order):
        table.columns[n].width = Cm(cm)
        table.cell(0, n).width = Cm(cm)
        _cell_margins(table.cell(0, n))
    side_cell = table.cell(0, 0 if state.layout.side == "left" else 2)
    main_cell = table.cell(0, 2 if state.layout.side == "left" else 0)
    for section in side:
        _section(side_cell, state, section, side_w)
    for section in main:
        _section(main_cell, state, section, main_w)


def _right_to_left(table: Any) -> None:
    """A table whose first column is on the right."""
    from docx.oxml import OxmlElement

    properties = table._tbl.tblPr
    if properties.find(_qn("w:bidiVisual")) is None:
        properties.append(OxmlElement("w:bidiVisual"))


def _qn(tag: str) -> str:
    from docx.oxml.ns import qn

    return str(qn(tag))


def _no_borders(table: Any) -> None:
    from docx.oxml import parse_xml

    borders = (
        '<w:tblBorders xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        + "".join(
            f'<w:{side} w:val="nil"/>'
            for side in ("top", "left", "bottom", "right", "insideH", "insideV")
        )
        + "</w:tblBorders>"
    )
    table._tbl.tblPr.append(parse_xml(borders))


def _cell_margins(cell: Any) -> None:
    from docx.oxml import parse_xml

    tc_pr = cell._tc.get_or_add_tcPr()
    tc_pr.append(
        parse_xml(
            '<w:tcMar xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:left w:w="0" w:type="dxa"/><w:right w:w="0" w:type="dxa"/>'
            '<w:top w:w="0" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/></w:tcMar>'
        )
    )


def _trim_start(document: Any) -> None:
    """Word's new document starts with an empty paragraph only when nothing was drawn;
    a heading first on the page needs no space above it."""
    from docx.shared import Pt

    paragraphs = document.paragraphs
    if paragraphs and paragraphs[0].style is not None and paragraphs[0].style.name == "Heading 1":
        paragraphs[0].paragraph_format.space_before = Pt(0)


# --- text formats ------------------------------------------------------------------------


def markdown(state: DocState) -> str:
    lines: list[str] = []
    header = state.header
    if header.title:
        lines.append(f"# {header.title}")
    if header.subtitle:
        lines.append(f"**{header.subtitle}**")
    if header.details:
        lines.append(" | ".join(header.details))
    for section in state.sections:
        lines.append("")
        if section.title and not section.hide_title:
            lines.extend([f"## {section.title}", ""])
        lines.extend(_section_lines(section, state, markdown=True))
    return "\n".join(lines).strip() + "\n"


def plain_text(state: DocState) -> str:
    lines: list[str] = []
    header = state.header
    for text in (header.title, header.subtitle, " | ".join(header.details)):
        if text:
            lines.append(_unmarked(text))
    for section in state.sections:
        lines.append("")
        if section.title and not section.hide_title:
            title = section.title.upper() if state.typography.heading_upper else section.title
            lines.extend([title, "-" * len(title)])
        lines.extend(_unmarked(line) for line in _section_lines(section, state, markdown=False))
    return "\n".join(lines).strip() + "\n"


def _unmarked(text: str) -> str:
    return text.replace("**", "").replace("*", "")


def _mark(state: DocState, n: int, markdown: bool) -> str:
    if state.typography.bullet == "number":
        return f"{n}."
    if markdown:
        return "-"
    return BULLETS.get(state.typography.bullet, "-") or "-"


def _section_lines(section: Section, state: DocState, *, markdown: bool) -> list[str]:
    lines: list[str] = []
    if section.kind in ("text",):
        for text in section.paragraphs:
            lines.extend([text, ""])
    elif section.kind == "list" and section.inline:
        lines.extend([" \u00b7 ".join(section.items), ""])
    elif section.kind == "list":
        lines.extend(
            f"{_mark(state, n, markdown)} {item}" for n, item in enumerate(section.items, 1)
        )
        lines.extend(section.paragraphs)
    elif section.kind == "entries":
        for entry in section.entries:
            head = ", ".join(
                p for p in (f"**{entry.title}**" if entry.title else "", entry.org) if p
            )
            if entry.dates:
                head = f"{head} ({entry.dates})" if head else entry.dates
            if head:
                lines.append(f"### {head}" if markdown else head)
            if entry.location:
                lines.append(f"*{entry.location}*")
            if entry.text:
                lines.append(entry.text)
            lines.extend(f"{_mark(state, n, markdown)} {b}" for n, b in enumerate(entry.bullets, 1))
            lines.append("")
    elif section.kind == "pairs":
        lines.extend(f"**{p.label}:** {p.value}" if p.label else p.value for p in section.pairs)
    elif section.kind == "table" and section.table is not None:
        table = section.table
        width = max(len(table.columns), max((len(r) for r in table.rows), default=0), 1)
        header_row = table.columns or [""] * width
        lines.append("| " + " | ".join(header_row) + " |")
        lines.append("|" + "---|" * width)
        for row in table.rows:
            cells = [*row, *[""] * (width - len(row))]
            lines.append("| " + " | ".join(cells) + " |")
    elif section.kind == "signature":
        for signer in section.signers or [""]:
            lines.extend(["", "_" * 32, signer])
    return lines


def to_html(state: DocState) -> str:
    t, layout = state.typography, state.layout
    width, height = layout.page_cm()
    accent = t.accent or "#000000"

    def inline(text: str) -> str:
        escaped = html.escape(text)
        if state.rtl:
            escaped = PLACEHOLDER.sub(lambda m: f'<bdi dir="ltr">{m.group(0)}</bdi>', escaped)
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
        return re.sub(r"\*([^*\s][^*]*)\*", r"<em>\1</em>", escaped)

    parts: list[str] = []
    header = state.header
    if header.title:
        parts.append(f"<h1>{inline(header.title)}</h1>")
    if header.subtitle:
        parts.append(f'<p class="subtitle">{inline(header.subtitle)}</p>')
    if header.details:
        parts.append(
            f'<p class="details">{" &nbsp;|&nbsp; ".join(inline(d) for d in header.details)}</p>'
        )

    def section_html(section: Section) -> str:
        out: list[str] = []
        if section.title and not section.hide_title:
            out.append(f"<h2>{inline(section.title)}</h2>")
        if section.kind == "text":
            out.extend(f"<p>{inline(p)}</p>" for p in section.paragraphs)
        elif section.kind == "list" and section.inline:
            out.append("<p>" + " &middot; ".join(inline(i) for i in section.items) + "</p>")
        elif section.kind == "list":
            tag = "ol" if t.bullet == "number" else "ul"
            out.append(
                f"<{tag}>" + "".join(f"<li>{inline(i)}</li>" for i in section.items) + f"</{tag}>"
            )
        elif section.kind == "entries":
            for entry in section.entries:
                head = ", ".join(
                    p
                    for p in (
                        f"<strong>{inline(entry.title)}</strong>" if entry.title else "",
                        inline(entry.org),
                    )
                    if p
                )
                out.append(
                    f'<div class="entry"><p class="entry-head">{head}'
                    f'<span class="dates">{inline(entry.dates)}</span></p>'
                )
                if entry.location:
                    out.append(f"<p><em>{inline(entry.location)}</em></p>")
                if entry.text:
                    out.append(f"<p>{inline(entry.text)}</p>")
                if entry.bullets:
                    out.append(
                        "<ul>" + "".join(f"<li>{inline(b)}</li>" for b in entry.bullets) + "</ul>"
                    )
                out.append("</div>")
        elif section.kind == "pairs":
            out.extend(
                f"<p><strong>{inline(p.label)}:</strong> {inline(p.value)}</p>"
                for p in section.pairs
            )
        elif section.kind == "table" and section.table is not None:
            rows = section.table.rows
            head = "".join(f"<th>{inline(c)}</th>" for c in section.table.columns)
            body = "".join(
                "<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows
            )
            out.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
        elif section.kind == "signature":
            out.extend(
                f'<p class="sign">{"_" * 32}<br>{inline(s)}</p>' for s in section.signers or [""]
            )
        return "<section>" + "".join(out) + "</section>"

    main = [s for s in state.sections if layout.columns == 1 or s.column == "main"]
    side = [s for s in state.sections if layout.columns == 2 and s.column == "side"]
    if side:
        parts.append(
            '<div class="cols"><aside>'
            + "".join(map(section_html, side))
            + "</aside><main>"
            + "".join(map(section_html, main))
            + "</main></div>"
        )
    else:
        parts.extend(section_html(s) for s in state.sections)
    bullet = {"dash": '"\\2013  "', "square": "square", "circle": "circle", "none": "none",
              "arrow": '"\\2192  "', "check": '"\\2713  "'}.get(t.bullet, "disc")  # fmt: skip
    css = f"""
@page {{ size: {width}cm {height}cm; margin: {layout.margin_top}cm {layout.margin_right}cm \
{layout.margin_bottom}cm {layout.margin_left}cm; }}
body {{ font-family: '{t.body_font}', sans-serif; font-size: {t.body_size}pt; \
line-height: {t.line_height};
  color: {t.text_color or "#000"}; background: #fff; max-width: {layout.text_width_cm()}cm; \
margin: 1.5cm auto; \
text-align: {t.align};
  font-weight: {"bold" if t.body_bold else "normal"}; \
font-style: {"italic" if t.body_italic else "normal"}; }}
h1 {{ font-family: '{t.headings}', sans-serif; font-size: {t.title_size}pt; color: {accent}; \
margin: 0 0 2pt; text-align: {t.title_align};
  font-weight: {"bold" if t.title_bold else "normal"}; }}
h2 {{ font-family: '{t.headings}', sans-serif; font-size: {t.heading_size}pt; color: {accent}; \
margin: {t.section_spacing}pt 0 {max(2.0, t.paragraph_spacing)}pt;
  font-weight: {"bold" if t.heading_bold else "normal"}; \
font-style: {"italic" if t.heading_italic else "normal"};
  text-transform: {"uppercase" if t.heading_upper else "none"}; \
{"border-bottom: 1px solid " + (t.accent or "#7F7F7F") + ";" if t.dividers else ""} }}
p {{ margin: 0 0 {t.paragraph_spacing}pt; }}
.subtitle {{ font-size: {t.body_size + 1.5}pt; text-align: {t.title_align}; margin-bottom: 2pt; }}
.details {{ text-align: {t.title_align}; }}
ul, ol {{ margin: 0 0 {t.paragraph_spacing}pt; padding-left: 1.2em; list-style-type: {bullet}; }}
.entry-head {{ display: flex; justify-content: space-between; margin: 0; }}
table {{ border-collapse: collapse; width: 100%; }} \
td, th {{ border: 1px solid #000; padding: 2pt 4pt; text-align: left; }}
.cols {{ display: grid; grid-template-columns: {int(layout.side_width * 100)}% 1fr; gap: 0.5cm; }}
"""
    direction = ' dir="rtl"' if state.rtl else ""
    title = html.escape(state.header.title or state.name or "Document")
    return (
        f'<!doctype html><html lang="{state.language}"{direction}><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{css}</style></head><body>{''.join(parts)}</body></html>\n"
    )


#: For callers that only need to know which writer a suffix gets.
WRITERS: dict[str, Callable[[DocState], str]] = {
    "md": markdown,
    "txt": plain_text,
    "html": to_html,
}


# --- charts under a table ----------------------------------------------------------------------

_CHART_CT = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
_XLSX_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _chart(container: Any, state: DocState, section: Section, chart: Any, width_cm: float) -> None:
    """A native Word chart -- editable in Word, its numbers in an embedded workbook -- of
    the table's labels and one column of its numbers (authoring/charts.py draws it)."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part, XmlPart
    from docx.oxml import parse_xml
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    from offline_analyzer.authoring.charts import chart_part_blobs
    from offline_analyzer.authoring.spec import Chart, Series
    from offline_analyzer.authoring.themes import theme
    from offline_analyzer.builder.ops import chart_column, chart_numbers

    table = section.table
    column = chart.column if chart.column is not None else chart_column(section, chart.type)
    if table is None or column is None:
        return
    # Bars, columns and lines: every column of the same measure as a series of its own
    # (2026-11-09: "2024 | 2025" drew 2024 only); a pie is one series.
    drawn = [column]
    if chart.column is None and chart.type in ("bar", "column", "line"):
        drawn += _same_measure(table, column)
    numbers = {c: chart_numbers([r[c] if c < len(r) else "" for r in table.rows]) for c in drawn}
    labels: list[str] = []
    by_column: dict[int, list[float]] = {c: [] for c in drawn}
    for i, row in enumerate(table.rows):
        if numbers[column][i] is None or not row or not row[0].strip():
            continue
        if re.search(
            r"^(?:total|(?:ال)?مجموع|(?:ال)?إجمالي|(?:ال)?اجمالي)", row[0].strip(), re.IGNORECASE
        ):
            continue  # a total is no slice of the pie
        labels.append(row[0].strip())
        for c in drawn:
            by_column[c].append(numbers[c][i] or 0.0)
    values = by_column[column]
    if len(values) < 2:
        return
    kind: Any = {
        "bar": "bar",
        "column": "column",
        "pie": "pie",
        "doughnut": "doughnut",
        "line": "line",
    }[chart.type]
    unit = "%" if "%" in " ".join(r[column] for r in table.rows if column < len(r)) else ""
    source = Chart(
        type=kind,
        title="",
        categories=labels,
        series=[
            Series(name=table.columns[c] if c < len(table.columns) else "", values=by_column[c])
            for c in drawn
        ],
        unit=unit,
    )
    width = int(Cm(min(width_cm, 16.0)))
    height = int(Cm(7.5 if kind not in ("pie", "doughnut") else 7.0))
    accent = (state.typography.accent or "").lstrip("#")
    drawn_theme = theme("ocean", rtl=state.rtl)
    if accent:
        from dataclasses import replace as _with

        drawn_theme = _with(drawn_theme, primary=accent)
    xml, xlsx = chart_part_blobs(source, drawn_theme, width, height, font_pt=9)
    part = container.part
    package = part.package
    n = 1 + sum(1 for p in package.iter_parts() if str(p.partname).startswith("/word/charts/"))
    element = parse_xml(xml)
    chart_part = XmlPart(PackURI(f"/word/charts/chart{n}.xml"), _CHART_CT, element, package)
    workbook = Part(
        PackURI(f"/word/embeddings/Microsoft_Excel_Sheet{n}.xlsx"), _XLSX_CT, xlsx, package
    )
    workbook_id = chart_part.relate_to(workbook, RT.PACKAGE)
    external = element.find(qn("c:externalData"))
    if external is not None:
        external.set(qn("r:id"), workbook_id)
    chart_id = part.relate_to(chart_part, RT.CHART)
    drawing = parse_xml(
        '<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        ' xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{width}"'
        f' cy="{height}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'<wp:docPr id="{9000 + n}" name="Chart {n}"/><wp:cNvGraphicFramePr/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        f'<c:chart r:id="{chart_id}"/></a:graphicData></a:graphic></wp:inline></w:drawing>'
    )
    holder = container.add_paragraph()
    holder.alignment = WD_ALIGN_PARAGRAPH.CENTER
    holder.paragraph_format.space_before = Pt(6)
    holder.paragraph_format.keep_with_next = True
    holder.add_run()._r.append(drawing)
    caption = chart.title or section.title
    if caption:
        line = container.add_paragraph()
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = line.add_run(caption)
        run.italic = True
        run.font.size = Pt(max(8.0, state.typography.body_size - 1.5))
        _rtl(line, state)
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER  # centred under the chart, either way


def _row_whole(row: Any, *, header: bool) -> None:
    """A table row never split across pages; the header row repeated on each page."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tr_pr = row._tr.get_or_add_trPr()
    if tr_pr.find(qn("w:cantSplit")) is None:
        tr_pr.append(OxmlElement("w:cantSplit"))
    if header and tr_pr.find(qn("w:tblHeader")) is None:
        tr_pr.append(OxmlElement("w:tblHeader"))


def _same_measure(table: Any, column: int) -> list[int]:
    """The other columns of `table` that measure what `column` does -- the same unit in
    their titles ("(مليون دولار)"), shares with shares, and numbers of a like size -- at
    most 3, so they can be drawn side by side on one axis."""
    from offline_analyzer.builder.ops import chart_numbers

    def unit(title: str) -> str | None:
        found = re.search(r"\(([^)]*)\)", title)
        return found.group(1).strip() if found else None

    def cells(c: int) -> list[str]:
        return [r[c] if c < len(r) else "" for r in table.rows]

    def percent(c: int) -> bool:
        return "%" in table.columns[c] or any("%" in x for x in cells(c))

    base = chart_numbers(cells(column))
    base_top = max((abs(n) for n in base if n is not None), default=0.0)
    out: list[int] = []
    for other in range(1, len(table.columns)):
        if other == column:
            continue
        numbers = chart_numbers(cells(other))
        if any(n is None for n, b in zip(numbers, base, strict=False) if b is not None):
            continue
        if percent(other) != percent(column):
            continue
        if unit(table.columns[other]) != unit(table.columns[column]):
            continue
        top = max((abs(n) for n in numbers if n is not None), default=0.0)
        if not base_top or not top or not base_top / 10 <= top <= base_top * 10:
            continue
        out.append(other)
    return out[:3]


def _cs_mark(element: Any, tag: str) -> None:
    """A complex-script mark (w:bCs, w:iCs) on a run or a style: Arabic is drawn bold or
    italic by these, not by w:b / w:i."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r_pr = element.get_or_add_rPr()
    if r_pr.find(qn(tag)) is None:
        r_pr.append(OxmlElement(tag))


def _column_widths(table: Any, rows: list[list[str]], width_cm: float) -> None:
    """Each column as wide as its longest text asks (a "#" column narrow, a column of
    names wide), every column at least 1.2 cm, the whole table the text's width."""
    from docx.shared import Cm

    count = len(table.columns)
    if count < 2 or width_cm <= 0:
        return
    longest = [
        max((len(str(row[c])) if c < len(row) else 0 for row in rows), default=1)
        for c in range(count)
    ]
    weights = [min(40, max(3, n)) for n in longest]
    total = sum(weights)
    least = min(1.2, width_cm / count)
    widths = [max(least, width_cm * w / total) for w in weights]
    scale = width_cm / sum(widths)
    widths = [w * scale for w in widths]
    table.autofit = False
    for c, cm in enumerate(widths):
        table.columns[c].width = Cm(cm)
        for cell in table.columns[c].cells:
            cell.width = Cm(cm)
