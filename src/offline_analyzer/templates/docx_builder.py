"""A template's structure turned into a DOCX (TF34), with python-docx.

The model never writes DOCX XML: it describes the template (TemplateStructure) and
this fixed builder writes it, so every generated file is valid and opens in Word and
LibreOffice without a repair prompt. What it writes is exactly what the field
reader (docx_fields.py, TF7) finds again, no more and no fewer:

- a text, date or paragraph field: "Label: {{key}}", or "{{key}}" on its own line
  for a paragraph;
- a list field: one bullet ("List Bullet") holding "{{key}}";
- a table: its own heading (the field's label: the reader keys a table by the heading
  over it), a header row, and one row of {{column}} placeholders -- or, when the
  structure asks for several rows, that many empty rows;
- the header: "{{key}}" of the header field; the footer: the page number, as a Word
  PAGE field;
- right to left: every paragraph and run marked bidi/rtl, tables too.

Instruction lines under headings are the template's own words; any brackets or runs
of underscores in them are replaced so the reader never takes them for fields.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import (
    FieldKind,
    StructureField,
    StructureTable,
    TemplateStructure,
)
from offline_analyzer.templates.docx_fields import slug


def _plain(text: str) -> str:
    """Words that can never read as a field marker."""
    text = text.replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")")
    text = text.replace("«", '"').replace("»", '"')
    return re.sub(r"_{2,}|\.{4,}", " ", text).strip()


class DocxBuilder:
    @staticmethod
    def key_of(text: str) -> str:
        """A key as the field reader makes it, so built fields are found again."""
        return slug(text)

    _header_color = "#D9E2F3"

    def build(self, structure: TemplateStructure, out: Path) -> Path:
        self._header_color = structure.style.table_header_color
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        document = Document()
        _apply_style(document, structure)
        rtl = structure.right_to_left
        title = document.add_heading(_plain(structure.title), level=0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        compact = structure.style.spacing == "compact"
        self._fields(document, structure.title_fields, compact=compact)
        for section in structure.sections:
            document.add_heading(_plain(section.heading), level=1)
            if section.instruction:
                note = document.add_paragraph(_plain(section.instruction))
                for run in note.runs:
                    run.italic = True
            self._fields(document, section.fields, compact=compact, heading=section.heading)
            for table in section.tables:
                self._table(document, table)
        page = document.sections[0]
        if structure.header_field:
            page.header.paragraphs[0].text = "{{" + structure.header_field + "}}"
        if structure.page_numbers:
            _page_number(page.footer.paragraphs[0])
        if rtl:
            _right_to_left(document)
        out.parent.mkdir(parents=True, exist_ok=True)
        document.save(str(out))
        return out

    def _fields(
        self,
        document: Any,
        items: list[StructureField],
        *,
        compact: bool,
        heading: str = "",
    ) -> None:
        """The fields in order. Compact, as an Office hand fits a page: short fields
        side by side, a few to a line ("Phone: {{phone}} · Email: {{email}}"), and no
        "Profile:" line under a "Profile" heading -- every field still there, its
        marker found as before (the reader keys a {{marker}} by itself)."""
        line: list[StructureField] = []

        def flush() -> None:
            if line:
                document.add_paragraph(
                    _JOIN.join(f"{_plain(f.label)}: {{{{{f.key}}}}}" for f in line)
                )
                line.clear()

        for item in items:
            short = item.kind in (FieldKind.TEXT, FieldKind.DATE)
            if compact and short:
                line.append(item)
                if len(line) == _PER_LINE:
                    flush()
                continue
            flush()
            if compact and item.kind is FieldKind.PARAGRAPH and _same(item.label, heading):
                document.add_paragraph("{{" + item.key + "}}")
                continue
            self._field(document, item)
        flush()

    def _field(self, document: Any, item: StructureField) -> None:
        marker = "{{" + item.key + "}}"
        if item.kind is FieldKind.LIST:
            document.add_paragraph(marker, style="List Bullet")
        elif item.kind is FieldKind.PARAGRAPH:
            document.add_paragraph(_plain(item.label) + ":")
            document.add_paragraph(marker)
        else:
            document.add_paragraph(f"{_plain(item.label)}: {marker}")

    def _table(self, document: Any, table: StructureTable) -> None:
        document.add_heading(_plain(table.label), level=2)
        columns = [_plain(c) or f"Column {i + 1}" for i, c in enumerate(table.columns)]
        rows = max(1, table.rows)
        grid = document.add_table(rows=1 + rows, cols=len(columns))
        grid.style = "Table Grid"
        for cell, heading in zip(grid.rows[0].cells, columns, strict=True):
            cell.text = heading
            for run in cell.paragraphs[0].runs:
                run.bold = True
            _shade(cell, self._header_color)
        if rows == 1:
            for cell, heading in zip(grid.rows[1].cells, columns, strict=True):
                cell.text = "{{" + slug(heading) + "}}"


#: The margins, in cm: (top and bottom, left and right). "normal" is the page as
#: python-docx's template has it, left as it is; the others are Word's presets.
MARGINS = {"normal": (2.54, 3.18), "moderate": (2.54, 1.91), "narrow": (1.27, 1.27)}
#: Spacing, in points: (after a paragraph, line spacing, before a heading, after it,
#: the title's size). "normal" leaves Word's own (python-docx's default template).
SPACING = {"roomy": (10, 1.25, 20, 8, 28), "compact": (2, 1.0, 6, 2, 18)}
#: Heading sizes when compact, in points (python-docx's are 14 and 13).
COMPACT_HEADINGS = {"Heading 1": 12, "Heading 2": 11}
#: Short fields a line when compact, and what parts them.
_PER_LINE = 3
_JOIN = "   ·   "


def _same(label: str, heading: str) -> bool:
    return label.strip().rstrip(":").casefold() == heading.strip().casefold()


def _apply_style(document: Any, structure: TemplateStructure) -> None:
    """The template's look (StructureStyle): the body font, size and color, the
    color of the title and headings, the margins and the spacing -- set on Word's
    styles and page setup, so the whole document follows them and the user can still
    change them in Word."""
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    style = structure.style

    def rgb(hex_color: str) -> Any:
        return RGBColor.from_string(hex_color.lstrip("#"))

    normal = document.styles["Normal"]
    normal.font.name = style.font
    normal.font.size = Pt(style.font_size)
    normal.font.color.rgb = rgb(style.text_color)
    for name in ("Normal", "Title", "Heading 1", "Heading 2"):
        heading = document.styles[name]
        heading.font.name = style.font
        if name != "Normal":
            heading.font.color.rgb = rgb(style.heading_color)
        # Word's styles take their font from the theme ("Calibri Light") unless told
        # otherwise: without this the headings ignore the font the person chose.
        fonts = heading.element.rPr.rFonts if heading.element.rPr is not None else None
        if fonts is not None:
            for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
                fonts.attrib.pop(qn(f"w:{attribute}"), None)
            fonts.set(qn("w:cs"), style.font)
    if style.margins != "normal":
        edge, side = MARGINS[style.margins]
        for page in document.sections:
            page.top_margin = page.bottom_margin = Cm(edge)
            page.left_margin = page.right_margin = Cm(side)
    if style.spacing in SPACING:
        after, lines, before_heading, after_heading, title_size = SPACING[style.spacing]
        body = document.styles["Normal"].paragraph_format
        body.space_after, body.line_spacing = Pt(after), lines
        for name in ("Heading 1", "Heading 2", "List Bullet"):
            paragraph = document.styles[name].paragraph_format
            if name == "List Bullet":
                paragraph.space_after = Pt(after)
                continue
            share = 1 if name == "Heading 1" else 0.6
            paragraph.space_before = Pt(round(before_heading * share))
            paragraph.space_after = Pt(after_heading)
            if style.spacing == "compact":
                document.styles[name].font.size = Pt(COMPACT_HEADINGS[name])
        title = document.styles["Title"]
        title.font.size = Pt(title_size)
        title.paragraph_format.space_after = Pt(after_heading * 2)


def _shade(cell: Any, hex_color: str) -> None:
    """A table cell's background color."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), hex_color.lstrip("#"))
    properties.append(shading)


def _page_number(paragraph: Any) -> None:
    """A PAGE field: Word and LibreOffice put the page's number there."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    paragraph.text = ""
    run = paragraph.add_run()
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    inner = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    inner.append(text)
    field.append(inner)
    run._r.addnext(field)


def _right_to_left(document: Any) -> None:
    """Mark every paragraph bidi and every run rtl, and tables right to left."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    body = document.element.body
    parts = (
        [body]
        + [s.header._element for s in document.sections]
        + [s.footer._element for s in document.sections]
    )
    for part in parts:
        for paragraph in part.iter(qn("w:p")):
            properties = paragraph.find(qn("w:pPr"))
            if properties is None:
                properties = OxmlElement("w:pPr")
                paragraph.insert(0, properties)
            if properties.find(qn("w:bidi")) is None:
                properties.append(OxmlElement("w:bidi"))
            for run in paragraph.iter(qn("w:r")):
                run_properties = run.find(qn("w:rPr"))
                if run_properties is None:
                    run_properties = OxmlElement("w:rPr")
                    run.insert(0, run_properties)
                if run_properties.find(qn("w:rtl")) is None:
                    run_properties.append(OxmlElement("w:rtl"))
        for table in part.iter(qn("w:tbl")):
            properties = table.find(qn("w:tblPr"))
            if properties is not None and properties.find(qn("w:bidiVisual")) is None:
                properties.append(OxmlElement("w:bidiVisual"))
