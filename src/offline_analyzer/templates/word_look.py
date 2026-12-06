"""A Word file's look changed as asked, in place -- any Word file: a template of the
person's, a document of theirs, one the chat made (Ali, 2026-11-06: "i want to be able
to edit template and document styling by prompts").

`look` holds only what was asked (services/house_style.look_of reads it from the words):

- fonts: `font` (everything), `heading_font`, `body_font`
- sizes in points: `font_size` (the text), `heading_size`, `title_size`; or a step:
  `size_delta`, `heading_size_delta`, `title_size_delta`
- colours "#RRGGBB": `heading_color` (the title and the headings), `text_color`,
  `table_header_color` (the row of headings of a table)
- alignment "left" / "right" / "center" / "justify": `align` (the text),
  `heading_align`, `title_align`
- `line_spacing` (times the font size) or `line_spacing_delta`;
  `paragraph_spacing_delta` (points after each paragraph)
- `margins` ("narrow" / "normal" / "wide") or `margins_cm` ({"all" | "top" | ...: cm})
- `page_size` ("A4" / "Letter"), `orientation` ("portrait" / "landscape")
- bold and italic: `heading_bold`, `heading_italic`, `body_bold`, `body_italic`,
  `title_bold`, `title_italic`

What is a heading: a paragraph in one of Word's heading styles, or -- in the many files
made without them -- a short paragraph whose words are all bold, or larger than the
text, outside a table and with no field in it. The title: Word's Title style, or a first
paragraph that looks like a heading. Alignment in a right-to-left paragraph is written
the way Word reads it there (its "left" is the right). The words, the fields
({{name}}, form fields) and the order are never touched.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

#: Word's own margins, in cm: (top and bottom, left and right).
MARGINS = {"normal": (2.54, 2.54), "narrow": (1.27, 1.27), "wide": (2.54, 5.08)}
#: Page sizes in cm, portrait.
PAGES = {"A4": (21.0, 29.7), "Letter": (21.59, 27.94)}
_HEADING_STYLES = ("Heading", "Title", "Subtitle")
_FIELD = re.compile(r"\{\{[^}]*\}\}|_{4,}")
_SIZE_RANGE = (6.0, 72.0)


def apply(path: Path, look: dict[str, Any]) -> list[str]:
    """`look` put on the Word file at `path`, in place. Returns what was changed, in
    words ("headings colour #000000", "margins 1.27 cm"), for the reply."""
    from docx import Document

    if not look:
        return []
    document = Document(str(path))
    done: list[str] = []
    kinds = _kinds(document)
    sections = look.get("sections") or {}
    whole = {k: v for k, v in look.items() if k not in ("sections", "missing_sections", "formats")}
    if whole:
        done += _styles(document, whole)
        done += _paragraphs(document, kinds, whole)
        done += _table_headers(document, whole)
        done += _page(document, whole)
    for name, sub in sections.items():
        done += _section(kinds, name, sub)
    if look.get("formats"):
        # Word's own formatting asked for: page breaks, Heading 1, underline ...
        from offline_analyzer.templates import word_format

        done += word_format.apply_document(document, look["formats"])
    document.save(str(path))
    return list(dict.fromkeys(done))


def outline(path: Path) -> list[str]:
    """The headings of a Word file's sections, in order -- Word's heading styles and the
    headings made bold by hand alike: what "the Terms section" and "the second section"
    are read against."""
    from docx import Document
    from docx.oxml.ns import qn

    if path.suffix.lower() != ".docx" or not path.is_file():
        return []
    found = []
    for paragraph, kind in _kinds(Document(str(path))):
        if kind == "heading":
            text = "".join(t.text or "" for t in paragraph.iter(qn("w:t"))).strip()
            if text:
                found.append(text)
    return found


def _section(kinds: list[tuple[Any, str]], name: str, sub: dict[str, Any]) -> list[str]:
    """`sub` on one section: its heading's paragraph and the ones under it, to the next
    heading. Its text takes the look; the heading takes its colour and font too."""
    from docx.oxml.ns import qn

    wanted = _one_spelling(name)
    start = next(
        (
            n
            for n, (paragraph, kind) in enumerate(kinds)
            if kind == "heading"
            and _one_spelling("".join(t.text or "" for t in paragraph.iter(qn("w:t")))) == wanted
        ),
        None,
    )
    if start is None:
        return []
    heading = kinds[start][0]
    for run in heading.iter(qn("w:r")):
        if sub.get("text_color"):
            _run_colour(run, sub["text_color"])
        if sub.get("font"):
            _set_fonts(run, sub["font"])
    for paragraph, kind in kinds[start + 1 :]:
        if kind in ("heading", "title"):
            break
        for run in paragraph.iter(qn("w:r")):
            if sub.get("font"):
                _set_fonts(run, sub["font"])
            if sub.get("font_size"):
                _run_sz(run, _bounded(float(sub["font_size"])))
            elif sub.get("size_delta") and (own := _run_size(run)) is not None:
                _run_sz(run, _bounded(own + float(sub["size_delta"])))
            if sub.get("text_color"):
                _run_colour(run, sub["text_color"])
            for key, tags in (("body_bold", ("b", "bCs")), ("body_italic", ("i", "iCs"))):
                if sub.get(key) is not None:
                    for tag in tags:
                        _run_flag(run, tag, bool(sub[key]))
        if sub.get("align") and kind == "body":
            _align(paragraph, sub["align"])
    return [f"{name} section: " + ", ".join(f"{k} {v}" for k, v in sub.items())]


def _one_spelling(text: str) -> str:
    """Folded, and Arabic written one way -- no short vowels or tatweel, one alef, teh
    marbuta as heh, alef maqsura as yeh, no article -- so a heading matches as said."""
    text = re.sub("[\u064b-\u0652\u0670\u0640]", "", text.strip().casefold())
    text = re.sub("[\u0623\u0625\u0622]", "\u0627", text)
    text = text.replace("\u0629", "\u0647").replace("\u0649", "\u064a")
    text = re.sub(r"(?<!\w)\u0627\u0644(?=\w)", "", text)
    return re.sub(r"[\s:.\uff1a]+$", "", re.sub(r"\s+", " ", text))


# --- which paragraph is what ------------------------------------------------------------


def _kinds(document: Any) -> list[tuple[Any, str]]:
    """(paragraph element, "title" | "heading" | "body" | "table") for every paragraph of
    the body, tables included."""
    from docx.oxml.ns import qn

    styles = {s.style_id: (s.name or "") for s in document.styles}
    body_size = _style_size(document, "Normal") or 11.0
    found: list[tuple[Any, str]] = []
    titled = False
    for paragraph in document.element.body.iter(qn("w:p")):
        in_table = any(a.tag == qn("w:tc") for a in paragraph.iterancestors())
        text = "".join(t.text or "" for t in paragraph.iter(qn("w:t"))).strip()
        style = styles.get(_style_id(paragraph) or "", "")
        if in_table:
            found.append((paragraph, "table"))
            continue
        if style.startswith("Title"):
            found.append((paragraph, "title"))
            titled = True
            continue
        if style.startswith(_HEADING_STYLES):
            found.append((paragraph, "heading"))
            continue
        looks_like = bool(text) and _looks_like_heading(paragraph, text, body_size)
        if looks_like and not titled and not any(k != "body" for _, k in found):
            # The first heading-looking line before any other: the document's title.
            found.append((paragraph, "title"))
            titled = True
        else:
            found.append((paragraph, "heading" if looks_like else "body"))
    return found


def _looks_like_heading(paragraph: Any, text: str, body_size: float) -> bool:
    from docx.oxml.ns import qn

    if len(text.split()) > 14 or _FIELD.search(text) or text.endswith((".", "،", ",", ";")):
        return False
    runs = [
        r
        for r in paragraph.iter(qn("w:r"))
        if "".join(t.text or "" for t in r.iter(qn("w:t"))).strip()
    ]
    if not runs:
        return False
    bold = all(_on(r, "b") or _on(r, "bCs") for r in runs)
    sizes = [s for r in runs if (s := _run_size(r)) is not None]
    bigger = bool(sizes) and min(sizes) >= body_size + 1.5
    return bold or bigger


def _style_id(paragraph: Any) -> str | None:
    from docx.oxml.ns import qn

    properties = paragraph.find(qn("w:pPr"))
    if properties is None or (named := properties.find(qn("w:pStyle"))) is None:
        return None
    value = named.get(qn("w:val"))
    return str(value) if value is not None else None


def _on(run: Any, tag: str) -> bool:
    from docx.oxml.ns import qn

    properties = run.find(qn("w:rPr"))
    if properties is None or (element := properties.find(qn(f"w:{tag}"))) is None:
        return False
    return element.get(qn("w:val")) not in ("0", "false", "off")


def _run_size(run: Any) -> float | None:
    from docx.oxml.ns import qn

    properties = run.find(qn("w:rPr"))
    if properties is None:
        return None
    for tag in ("sz", "szCs"):
        if (element := properties.find(qn(f"w:{tag}"))) is not None:
            try:
                return int(element.get(qn("w:val"))) / 2
            except (TypeError, ValueError):
                return None
    return None


def _style_size(document: Any, name: str) -> float | None:
    try:
        size = document.styles[name].font.size
    except KeyError:
        return None
    return size.pt if size is not None else None


# --- Word's styles -------------------------------------------------------------------------


def _styles(document: Any, look: dict[str, Any]) -> list[str]:
    """Normal, Title and the heading styles: what every paragraph in them follows."""
    from docx.shared import Pt

    done: list[str] = []
    for style in document.styles:
        name = style.name or ""
        if getattr(style, "type", None) is None or not hasattr(style, "font"):
            continue
        part = (
            "body" if name == "Normal"
            else "title" if name.startswith("Title")
            else "heading" if name.startswith(_HEADING_STYLES)
            else None
        )  # fmt: skip
        if part is None:
            continue
        family = _family_for(part, look)
        if family:
            style.font.name = family
            _set_fonts(style.element, family)
        size = _size_for(part, look, style.font.size.pt if style.font.size else None)
        if size is not None:
            style.font.size = Pt(size)
            _cs_size(style.element, size)
        colour = _colour_for(part, look)
        if colour:
            style.font.color.rgb = _rgb(colour)
        bold, italic = _emphasis_for(part, look)
        if bold is not None:
            style.font.bold = bold
            _cs_flag(style.element, "bCs", bold)
        if italic is not None:
            style.font.italic = italic
            _cs_flag(style.element, "iCs", italic)
        if part == "body":
            fmt = style.paragraph_format
            if look.get("line_spacing"):
                fmt.line_spacing = float(look["line_spacing"])
                done.append(f"line spacing {look['line_spacing']}")
            elif look.get("line_spacing_delta"):
                now = fmt.line_spacing if isinstance(fmt.line_spacing, float) else 1.15
                fmt.line_spacing = max(1.0, round(now + float(look["line_spacing_delta"]), 2))
                done.append(f"line spacing {fmt.line_spacing}")
    return done


def _family_for(part: str, look: dict[str, Any]) -> str | None:
    if part in ("heading", "title"):
        return look.get("heading_font") or look.get("font")
    return look.get("body_font") or look.get("font")


def _size_for(part: str, look: dict[str, Any], now: float | None) -> float | None:
    key = {"body": "font_size", "table": "font_size", "heading": "heading_size",
           "title": "title_size"}[part]  # fmt: skip
    delta = {"body": "size_delta", "table": "size_delta", "heading": "heading_size_delta",
             "title": "title_size_delta"}[part]  # fmt: skip
    if look.get(key):
        return _bounded(float(look[key]))
    if look.get(delta) and now is not None:
        return _bounded(now + float(look[delta]))
    return None


def _bounded(size: float) -> float:
    return max(_SIZE_RANGE[0], min(_SIZE_RANGE[1], round(size * 2) / 2))


def _colour_for(part: str, look: dict[str, Any]) -> str | None:
    if part in ("heading", "title"):
        return look.get("heading_color")
    return look.get("text_color")


def _emphasis_for(part: str, look: dict[str, Any]) -> tuple[bool | None, bool | None]:
    prefix = {"heading": "heading", "title": "title", "body": "body", "table": "body"}[part]
    return look.get(f"{prefix}_bold"), look.get(f"{prefix}_italic")


# --- each paragraph's own formatting -------------------------------------------------------


def _paragraphs(document: Any, kinds: list[tuple[Any, str]], look: dict[str, Any]) -> list[str]:
    """What a paragraph or a word sets for itself gives way to what was asked: a heading
    made bold by hand gets the headings' colour, a run sized by hand the new size."""
    from docx.oxml.ns import qn

    done: list[str] = []
    for paragraph, kind in kinds:
        part = "body" if kind == "table" else kind
        family = _family_for(part, look)
        colour = _colour_for(part, look)
        bold, italic = _emphasis_for(part, look)
        styled_heading = (_style_id(paragraph) or "").startswith(("Heading", "Title"))
        exact = {"heading": "heading_size", "title": "title_size"}.get(part)
        for run in paragraph.iter(qn("w:r")):
            if family:
                _set_fonts(run, family)
            own = _run_size(run)
            if own is not None:
                size = _size_for(kind, look, own)
                if size is not None:
                    _run_sz(run, size)  # sized by hand: the new size, or a step from its own
            elif exact and look.get(exact) and not styled_heading:
                _run_sz(run, _bounded(float(look[exact])))  # a hand-made heading
            if colour:
                _run_colour(run, colour)
            if bold is not None:
                _run_flag(run, "b", bold)
                _run_flag(run, "bCs", bold)
            if italic is not None:
                _run_flag(run, "i", italic)
                _run_flag(run, "iCs", italic)
        align = {
            "title": look.get("title_align"),
            "heading": look.get("heading_align"),
            "body": look.get("align"),
            "table": None,
        }[kind]
        if align:
            _align(paragraph, align)
        if kind in ("body", "table") and (
            look.get("line_spacing") or look.get("line_spacing_delta")
        ):
            _clear_line_spacing(paragraph)
        if kind == "body" and look.get("paragraph_spacing_delta"):
            _space_after(paragraph, float(look["paragraph_spacing_delta"]))
    said = {
        "font": "font", "heading_font": "headings font", "body_font": "text font",
        "font_size": "text size", "heading_size": "headings size", "title_size": "title size",
        "size_delta": "text size", "heading_size_delta": "headings size",
        "title_size_delta": "title size", "heading_color": "headings colour",
        "text_color": "text colour", "align": "text alignment",
        "heading_align": "headings alignment", "title_align": "title alignment",
        "heading_bold": "headings bold", "heading_italic": "headings italic",
        "body_bold": "text bold", "body_italic": "text italic", "title_bold": "title bold",
        "title_italic": "title italic", "paragraph_spacing_delta": "spacing",
    }  # fmt: skip
    for key, words in said.items():
        if key in look and look[key] not in (None, ""):
            value = look[key]
            done.append(
                f"{words} {value}"
                if not isinstance(value, bool)
                else f"{words}: {'on' if value else 'off'}"
            )
    return done


def _has(run: Any, tag: str) -> bool:
    from docx.oxml.ns import qn

    properties = run.find(qn("w:rPr"))
    return properties is not None and properties.find(qn(f"w:{tag}")) is not None


def _properties(run: Any) -> Any:
    from docx.oxml.ns import qn

    properties = run.find(qn("w:rPr"))
    if properties is None:
        properties = run.makeelement(qn("w:rPr"), {})
        run.insert(0, properties)
    return properties


def _run_sz(run: Any, size: float) -> None:
    from docx.oxml.ns import qn

    properties = _properties(run)
    for tag in ("sz", "szCs"):
        element = properties.find(qn(f"w:{tag}"))
        if element is None:
            element = properties.makeelement(qn(f"w:{tag}"), {})
            properties.append(element)
        element.set(qn("w:val"), str(int(size * 2)))


def _run_colour(run: Any, colour: str) -> None:
    from docx.oxml.ns import qn

    properties = _properties(run)
    element = properties.find(qn("w:color"))
    if element is None:
        element = properties.makeelement(qn("w:color"), {})
        properties.append(element)
    element.set(qn("w:val"), colour.lstrip("#").upper())
    for theme in ("themeColor", "themeShade", "themeTint"):
        element.attrib.pop(qn(f"w:{theme}"), None)


def _run_flag(run: Any, tag: str, on: bool) -> None:
    from docx.oxml.ns import qn

    properties = _properties(run)
    element = properties.find(qn(f"w:{tag}"))
    if element is None:
        element = properties.makeelement(qn(f"w:{tag}"), {})
        properties.append(element)
    element.set(qn("w:val"), "1" if on else "0")


def _cs_flag(style_element: Any, tag: str, on: bool) -> None:
    """The complex-script twin of bold or italic (Arabic text reads w:bCs, w:iCs)."""
    from docx.oxml.ns import qn

    properties = style_element.get_or_add_rPr()
    element = properties.find(qn(f"w:{tag}"))
    if element is None:
        element = properties.makeelement(qn(f"w:{tag}"), {})
        properties.append(element)
    element.set(qn("w:val"), "1" if on else "0")


def _cs_size(style_element: Any, size: float) -> None:
    """The complex-script size (w:szCs): Arabic text is drawn at it, not at w:sz."""
    from docx.oxml.ns import qn

    properties = style_element.get_or_add_rPr()
    element = properties.find(qn("w:szCs"))
    if element is None:
        element = properties.makeelement(qn("w:szCs"), {})
        properties.append(element)
    element.set(qn("w:val"), str(int(size * 2)))


def _set_fonts(element: Any, font: str) -> None:
    """Every script's font named -- Latin, East Asian and complex (Arabic) -- and the
    theme's fonts taken off, which Word would otherwise prefer."""
    from docx.oxml.ns import qn

    properties = _properties(element) if element.tag == qn("w:r") else element.get_or_add_rPr()
    fonts = properties.find(qn("w:rFonts"))
    if fonts is None:
        fonts = properties.makeelement(qn("w:rFonts"), {})
        properties.insert(0, fonts)
    for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        fonts.attrib.pop(qn(f"w:{attribute}"), None)
    for attribute in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn(f"w:{attribute}"), font)


def _align(paragraph: Any, align: str) -> None:
    from docx.oxml.ns import qn

    properties = paragraph.find(qn("w:pPr"))
    if properties is None:
        properties = paragraph.makeelement(qn("w:pPr"), {})
        paragraph.insert(0, properties)
    rtl = properties.find(qn("w:bidi")) is not None
    if rtl:
        # In a right-to-left paragraph Word reads "left" as its start -- the right.
        align = {"left": "right", "right": "left"}.get(align, align)
    value = {"left": "left", "right": "right", "center": "center", "justify": "both"}[align]
    element = properties.find(qn("w:jc"))
    if element is None:
        element = properties.makeelement(qn("w:jc"), {})
        properties.append(element)
    element.set(qn("w:val"), value)


def _clear_line_spacing(paragraph: Any) -> None:
    """A paragraph's own line spacing taken off, so it follows the text's style."""
    from docx.oxml.ns import qn

    properties = paragraph.find(qn("w:pPr"))
    spacing = properties.find(qn("w:spacing")) if properties is not None else None
    if spacing is not None:
        for attribute in ("line", "lineRule"):
            spacing.attrib.pop(qn(f"w:{attribute}"), None)


def _space_after(paragraph: Any, delta_pt: float) -> None:
    from docx.oxml.ns import qn

    properties = paragraph.find(qn("w:pPr"))
    if properties is None:
        properties = paragraph.makeelement(qn("w:pPr"), {})
        paragraph.insert(0, properties)
    spacing = properties.find(qn("w:spacing"))
    if spacing is None:
        spacing = properties.makeelement(qn("w:spacing"), {})
        properties.append(spacing)
    now = int(spacing.get(qn("w:after")) or 160)  # twentieths of a point; Word's 8 pt
    spacing.set(qn("w:after"), str(max(0, now + int(delta_pt * 20))))


# --- tables and pages ----------------------------------------------------------------------


def _table_headers(document: Any, look: dict[str, Any]) -> list[str]:
    """The colour behind a table's row of headings: a first row with words in every
    cell, over at least one more row (a form's "Name: | ____" has none)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    colour = look.get("table_header_color")
    if not colour:
        return []
    shaded = 0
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
            shading.set(qn("w:fill"), str(colour).lstrip("#").upper())
            properties.append(shading)
        shaded += 1
    return [f"table header colour {colour} ({shaded} table{'s' if shaded != 1 else ''})"]


def _page(document: Any, look: dict[str, Any]) -> list[str]:
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm

    done: list[str] = []
    for section in document.sections:
        if look.get("page_size") in PAGES or look.get("orientation"):
            landscape = (
                look.get("orientation") == "landscape"
                if look.get("orientation")
                else section.orientation == WD_ORIENT.LANDSCAPE
            )
            width, height = PAGES.get(
                look.get("page_size") or "", (section.page_width.cm, section.page_height.cm)
            )
            width, height = min(width, height), max(width, height)
            section.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
            section.page_width = Cm(height if landscape else width)
            section.page_height = Cm(width if landscape else height)
        if look.get("margins") in MARGINS:
            vertical, sides = MARGINS[look["margins"]]
            section.top_margin = section.bottom_margin = Cm(vertical)
            section.left_margin = section.right_margin = Cm(sides)
        for side, cm in (look.get("margins_cm") or {}).items():
            names = {"all": ("top", "bottom", "left", "right"), "sides": ("left", "right")}.get(
                side, (side,)
            )
            for name in names:
                setattr(section, f"{name}_margin", Cm(float(cm)))
    if look.get("page_size") in PAGES:
        done.append(f"page {look['page_size']}")
    if look.get("orientation"):
        done.append(f"{look['orientation']} pages")
    if look.get("margins") in MARGINS:
        done.append(f"{look['margins']} margins")
    for side, cm in (look.get("margins_cm") or {}).items():
        done.append(f"margins {cm} cm" if side == "all" else f"{side} margin {cm} cm")
    return done


def _rgb(colour: str) -> Any:
    from docx.shared import RGBColor

    return RGBColor.from_string(colour.lstrip("#").upper())
