"""A Word file brought to fewer pages by tightening its look, as an Office hand would:
the spacing first, then the margins, then the text a point at a time -- never a word
of it left out.

The template designer fits the templates it made from their structure (their style);
a template that came as a file is fitted here, on the DOCX itself (Ali, 2026-11-05:
"test if he can shrink a 2 page cv" -- asked to, the model added six sections and the
CV stayed two pages). Each step is one call; the generator draws the pages after each
(LibreOffice) and stops as soon as they fit.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
#: The steps, in order, with what each says it did.
STEPS = (
    ("spacing", "tighter spacing"),
    ("moderate", "moderate margins"),
    ("narrow", "narrow margins"),
    ("smaller", "text 1 pt smaller"),
    ("smaller", "text 2 pt smaller"),
    ("smaller", "text 3 pt smaller"),
)
#: Twentieths of a point: the most space left before and after a paragraph, and a
#: single line's spacing.
_MOST_BEFORE, _MOST_AFTER, _SINGLE = 80, 60, 240
_HEADING_BEFORE = 120  # 6 pt above a heading
#: Half-points: text is not made smaller than 9 pt.
_SMALLEST = 18
_CM = 360000  # EMU


def tighten(source: Path, out: Path, step: str) -> bool:
    """`source` one step tighter, written to `out`; False when the step changes
    nothing (the margins already narrow, the text already at its smallest)."""
    from docx import Document

    document = Document(str(source))
    changed = {
        "spacing": _spacing,
        "moderate": lambda d: _margins(d, sides=1.91, edges=None),
        "narrow": lambda d: _margins(d, sides=1.27, edges=1.27),
        "smaller": _smaller,
    }[step](document)
    if changed:
        out.parent.mkdir(parents=True, exist_ok=True)
        document.save(str(out))
    return bool(changed)


def top_margin_cm(path: Path) -> float:
    """The first section's top margin, for telling the header from the text."""
    from docx import Document

    section = Document(str(path)).sections[0]
    return (section.top_margin or 0) / _CM


def _spacing(document: Any) -> bool:
    """Space before and after paragraphs capped, lines single, and empty paragraphs
    used as spacers taken out -- in the styles and in the text."""
    changed = False
    elements = [document.element.body, document.styles.element]
    for root in elements:
        for spacing in root.iter(f"{_W}spacing"):
            # A heading keeps a little air above it, or the sections run together.
            before = _HEADING_BEFORE if _in_heading(spacing) else _MOST_BEFORE
            for attribute, most in (("before", before), ("after", _MOST_AFTER)):
                value = spacing.get(f"{_W}{attribute}")
                if value is not None and value.lstrip("-").isdigit() and int(value) > most:
                    spacing.set(f"{_W}{attribute}", str(most))
                    changed = True
            for auto in ("beforeAutospacing", "afterAutospacing"):
                if spacing.get(f"{_W}{auto}") not in (None, "0", "false"):
                    spacing.set(f"{_W}{auto}", "0")
                    changed = True
            line, rule = spacing.get(f"{_W}line"), spacing.get(f"{_W}lineRule")
            if line and line.isdigit() and rule in (None, "auto") and int(line) > _SINGLE:
                spacing.set(f"{_W}line", str(_SINGLE))
                changed = True
    # Word's default spacing lives in the document defaults: none set means 8 pt after.
    defaults = document.styles.element.find(f"{_W}docDefaults/{_W}pPrDefault/{_W}pPr")
    if defaults is not None and defaults.find(f"{_W}spacing") is None:
        from docx.oxml import OxmlElement

        spacing = OxmlElement("w:spacing")
        spacing.set(f"{_W}after", str(_MOST_AFTER))
        spacing.set(f"{_W}line", str(_SINGLE))
        spacing.set(f"{_W}lineRule", "auto")
        defaults.append(spacing)
        changed = True
    body = document.element.body
    for p in list(body.findall(f"{_W}p")):
        if _blank(p):
            body.remove(p)
            changed = True
    return changed


def _in_heading(spacing: Any) -> bool:
    """Whether a spacing is a heading's: in a heading or title style, or in a
    paragraph of one."""
    element = spacing.getparent()
    while element is not None and element.tag not in (f"{_W}style", f"{_W}p"):
        element = element.getparent()
    if element is None:
        return False
    if element.tag == f"{_W}style":
        name = element.get(f"{_W}styleId") or ""
    else:
        style = element.find(f"{_W}pPr/{_W}pStyle")
        name = style.get(f"{_W}val") if style is not None else ""
    return name.startswith(("Heading", "Title"))


def _blank(p: Any) -> bool:
    """An empty paragraph that only makes space: no text, picture, break or field,
    and not the one holding a section's page setup."""
    if "".join(t.text or "" for t in p.iter(f"{_W}t")).strip():
        return False
    for tag in ("drawing", "pict", "br", "fldChar", "fldSimple", "sectPr", "object"):
        if p.find(f".//{_W}{tag}") is not None:
            return False
    return True


def _margins(document: Any, *, sides: float, edges: float | None) -> bool:
    from docx.shared import Cm

    changed = False
    for section in document.sections:
        if section.left_margin is None or section.left_margin > Cm(sides) + 1000:
            section.left_margin = section.right_margin = Cm(sides)
            changed = True
        if edges is not None and (
            section.top_margin is None or section.top_margin > Cm(edges) + 1000
        ):
            section.top_margin = section.bottom_margin = Cm(edges)
            changed = True
    return changed


def _smaller(document: Any) -> bool:
    """Every size a point smaller, down to 9 pt: in the styles, the defaults and the
    text's own sizes."""
    changed = False
    roots = [document.element.body, document.styles.element]
    for section in document.sections:
        for part in (section.header, section.footer):
            if not part.is_linked_to_previous:
                roots.append(part._element)
    for root in roots:
        for tag in ("sz", "szCs"):
            for size in root.iter(f"{_W}{tag}"):
                value = size.get(f"{_W}val")
                if value and value.isdigit() and int(value) > _SMALLEST:
                    size.set(f"{_W}val", str(max(_SMALLEST, int(value) - 2)))
                    changed = True
    defaults = document.styles.element.find(f"{_W}docDefaults/{_W}rPrDefault/{_W}rPr")
    if defaults is not None and defaults.find(f"{_W}sz") is None:
        from docx.oxml import OxmlElement

        size = OxmlElement("w:sz")
        size.set(f"{_W}val", "20")  # Word's default is 11 pt (or 12): 10 pt now
        defaults.append(size)
        changed = True
    return changed
