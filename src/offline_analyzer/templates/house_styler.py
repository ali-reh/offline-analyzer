"""A Word file given the person's house style (HouseStyle), in place.

What changes, and what is left alone:
- the fonts, size and colours of Word's own styles (Normal, Title, Headings), so the
  whole document follows them and they can still be changed in Word; a run that
  names a font of its own gets the house font too, so a template's hard-set font
  does not survive the restyle. Colours set on single words are left alone.
- the first row of a table that has a row of headings: the house header colour.
- every section's page size (its orientation kept) and margins.
- the header (logo, text) and the footer (text, page number), each added once: a
  file styled twice does not get two logos.
Fields, their places and the text itself are never touched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from offline_analyzer.core.models import HouseStyle

#: Word's own margins: Normal, Narrow and Wide, in cm as (top/bottom, left/right).
MARGINS = {"normal": (2.54, 2.54), "narrow": (1.27, 1.27), "wide": (2.54, 5.08)}
#: Page sizes in cm, portrait.
PAGES = {"A4": (21.0, 29.7), "Letter": (21.59, 27.94)}
#: How tall the logo is drawn in the header, in cm.
LOGO_CM = 1.5

_STYLES = ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Heading 3", "Heading 4")


def apply_house_style(path: Path, style: HouseStyle) -> None:
    """Restyle the DOCX at `path` in place."""
    from docx import Document

    document = Document(str(path))
    _fonts(document, style)
    _tables(document, style)
    _pages(document, style)
    _header_and_footer(document, style)
    document.save(str(path))


def apply_look(path: Path, look: dict[str, Any]) -> list[str]:
    """What the person asked of a document's look -- fonts, sizes, colours, alignment,
    spacing, margins, the page -- put on the Word file or deck at `path`, in place;
    everything else as it was drawn (Ali, 2026-11-05: "make the headers black and the
    font times new roman" changed nothing). Returns what changed, in words."""
    if not look:
        return []
    if path.suffix.lower() == ".pptx":
        _deck_look(path, look)
        return [f"{k.replace('_', ' ')} {v}" for k, v in look.items()]
    if path.suffix.lower() == ".docx":
        from offline_analyzer.templates.word_look import apply

        return apply(path, look)
    return []


def _deck_look(path: Path, look: dict[str, Any]) -> None:
    """A deck's fonts, and its slide titles' colour, as asked."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import PP_PLACEHOLDER

    deck = Presentation(str(path))
    titles = (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE)
    for slide in deck.slides:
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            is_title = shape.is_placeholder and shape.placeholder_format.type in titles
            font = (look.get("heading_font") or look.get("font")) if is_title else look.get("font")
            colour = look.get("heading_color") if is_title else look.get("text_color")
            for paragraph in shape.text_frame.paragraphs:
                for run in paragraph.runs:
                    if font:
                        run.font.name = font
                    if colour:
                        run.font.color.rgb = RGBColor.from_string(  # type: ignore[no-untyped-call]
                            str(colour).lstrip("#").upper()
                        )
    deck.save(str(path))


def _rgb(hex_color: str) -> Any:
    from docx.shared import RGBColor

    return RGBColor.from_string(hex_color.lstrip("#").upper())


def _fonts(document: Any, style: HouseStyle) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt

    heading_font = style.heading_font or style.font
    for name in _STYLES:
        try:
            word_style = document.styles[name]
        except KeyError:
            continue  # a template without that style
        heading = name != "Normal"
        font = heading_font if heading else style.font
        word_style.font.name = font
        _set_fonts(word_style.element, font)
        if heading:
            word_style.font.color.rgb = _rgb(style.heading_color)
        else:
            word_style.font.size = Pt(style.font_size)
            word_style.font.color.rgb = _rgb(style.text_color)
    # Runs that name a font of their own (a template's hard-set "Times New Roman").
    headings = {
        s.style_id for s in document.styles if s.name and s.name.startswith(("Heading", "Title"))
    }
    for part in _parts(document):
        for paragraph in part.iter(qn("w:p")):
            properties = paragraph.find(qn("w:pPr"))
            style_id = None
            if properties is not None and (named := properties.find(qn("w:pStyle"))) is not None:
                style_id = named.get(qn("w:val"))
            font = heading_font if style_id in headings else style.font
            for run in paragraph.iter(qn("w:r")):
                run_properties = run.find(qn("w:rPr"))
                if run_properties is not None and run_properties.find(qn("w:rFonts")) is not None:
                    _set_fonts(run, font)


def _set_fonts(element: Any, font: str) -> None:
    """Every script's font named, and the theme's fonts taken off: Word's styles take
    theirs from the theme ("Calibri Light") unless told otherwise."""
    from docx.oxml.ns import qn

    properties = element.get_or_add_rPr()
    fonts = properties.find(qn("w:rFonts"))
    if fonts is None:
        fonts = properties.makeelement(qn("w:rFonts"), {})
        properties.insert(0, fonts)
    for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        fonts.attrib.pop(qn(f"w:{attribute}"), None)
    for attribute in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn(f"w:{attribute}"), font)


def _tables(document: Any, style: HouseStyle) -> None:
    """The house colour behind a table's row of headings: a first row with text in
    every cell, over at least one more row. A table of labels and blanks (Name: |
    ____) has no such row and is left as it is."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for table in document.tables:
        rows = table.rows
        if len(rows) < 2 or len(table.columns) < 2:
            continue
        cells = rows[0].cells
        if not all(cell.text.strip() for cell in cells):
            continue
        for cell in cells:
            properties = cell._tc.get_or_add_tcPr()
            for old in properties.findall(qn("w:shd")):
                properties.remove(old)
            shading = OxmlElement("w:shd")
            shading.set(qn("w:val"), "clear")
            shading.set(qn("w:color"), "auto")
            shading.set(qn("w:fill"), style.table_header_color.lstrip("#").upper())
            properties.append(shading)


def _pages(document: Any, style: HouseStyle) -> None:
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm

    width, height = PAGES[style.page_size]
    vertical, sides = MARGINS[style.margins]
    for section in document.sections:
        landscape = section.orientation == WD_ORIENT.LANDSCAPE
        section.page_width = Cm(height if landscape else width)
        section.page_height = Cm(width if landscape else height)
        section.top_margin = section.bottom_margin = Cm(vertical)
        section.left_margin = section.right_margin = Cm(sides)


def _header_and_footer(document: Any, style: HouseStyle) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm

    logo = style.logo if style.logo is not None and style.logo.is_file() else None
    left, right = WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.RIGHT
    for number, section in enumerate(document.sections):
        if number and section.header.is_linked_to_previous:
            continue  # it shows the first section's
        header, footer = section.header, section.footer
        has_logo = header._element.find(".//" + qn("w:drawing")) is not None
        if logo is not None and not has_logo:
            paragraph = _top(header)
            paragraph.alignment = right if style.logo_position == "right" else left
            paragraph.add_run().add_picture(str(logo), height=Cm(LOGO_CM))
        if style.header_text.strip() and style.header_text.strip() not in _text(header):
            paragraph = header.add_paragraph(style.header_text.strip())
            paragraph.alignment = left if style.logo_position == "right" else right
        if style.footer_text.strip() and style.footer_text.strip() not in _text(footer):
            paragraph = footer.add_paragraph(style.footer_text.strip())
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if style.page_numbers and not _has_page_number(footer):
            paragraph = footer.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _page_field(paragraph)


def _top(part: Any) -> Any:
    """An empty paragraph at the top of a header: its first one when that is empty."""
    paragraphs = part.paragraphs
    if paragraphs and not paragraphs[0].text.strip() and len(paragraphs[0].runs) == 0:
        return paragraphs[0]
    first = paragraphs[0] if paragraphs else part.add_paragraph()
    return first.insert_paragraph_before() if paragraphs else first


def _text(part: Any) -> str:
    return "\n".join(p.text for p in part.paragraphs)


def _has_page_number(footer: Any) -> bool:
    from docx.oxml.ns import qn

    element = footer._element
    simple = element.findall(".//" + qn("w:fldSimple"))
    codes = element.findall(".//" + qn("w:instrText"))
    return any("PAGE" in (f.get(qn("w:instr")) or "") for f in simple) or any(
        "PAGE" in (c.text or "") for c in codes
    )


def _page_field(paragraph: Any) -> None:
    """A PAGE field: Word and LibreOffice put the page's number there."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    inner = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    inner.append(text)
    field.append(inner)
    run._r.addnext(field)


def _parts(document: Any) -> list[Any]:
    """The body and every header and footer: where text lives."""
    parts = [document.element.body]
    for section in document.sections:
        parts += [section.header._element, section.footer._element]
    return parts
