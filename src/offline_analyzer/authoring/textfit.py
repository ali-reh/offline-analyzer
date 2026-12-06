"""How big text can be and still fit its box, measured with the font itself.

PowerPoint shrinks text that overflows only when it opens the file, and LibreOffice
(which makes the PDF) never does: text that is too long simply runs off the shape. So
the size is chosen here, before the file is written -- each paragraph is wrapped word
by word at a candidate size, with the font's real advances (Pillow), and the largest
size whose lines fit the box wins. A box that does not fit even at the smallest size
is reported, so the document's checks can say so.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

FONT_DIR = Path("C:/Windows/Fonts")
#: Font files by family name: (regular, bold).
_FILES = {
    "segoe ui": ("segoeui.ttf", "segoeuib.ttf"),
    "segoe ui semibold": ("seguisb.ttf", "seguisb.ttf"),
    "georgia": ("georgia.ttf", "georgiab.ttf"),
    "calibri": ("calibri.ttf", "calibrib.ttf"),
    "arial": ("arial.ttf", "arialbd.ttf"),
    "tahoma": ("tahoma.ttf", "tahomabd.ttf"),
}
#: Measured at this many pixels per point; finer is no more accurate in practice.
_SCALE = 4


@dataclass(frozen=True)
class Fit:
    size: float
    fits: bool
    lines: int


@lru_cache(maxsize=256)
def _font(family: str, bold: bool, size_px: int) -> Any:
    try:
        from PIL import ImageFont
    except ImportError:  # pragma: no cover - Pillow comes with the extract extra
        return None
    regular, heavy = _FILES.get(family.lower(), _FILES["segoe ui"])
    for name in (heavy if bold else regular, regular, "arial.ttf"):
        path = FONT_DIR / name
        if path.exists():
            return ImageFont.truetype(str(path), size_px)
    return ImageFont.load_default()


def text_width(text: str, family: str, size_pt: float, *, bold: bool = False) -> float:
    """The width of one line, in inches."""
    font = _font(family, bold, max(1, round(size_pt * _SCALE)))
    if font is None:
        return len(text) * size_pt * 0.5 / 72
    return float(font.getlength(text)) / _SCALE / 72


def wrapped_lines(
    text: str, width_in: float, family: str, size_pt: float, *, bold: bool = False
) -> int:
    """How many lines `text` takes in a box `width_in` wide."""
    lines = 0
    for paragraph in text.split("\n") or [""]:
        words = paragraph.split()
        if not words:
            lines += 1
            continue
        current = ""
        count = 1
        for word in words:
            candidate = f"{current} {word}".strip()
            if text_width(candidate, family, size_pt, bold=bold) <= width_in or not current:
                current = candidate
                # A single word wider than the box still wraps by characters.
                over = text_width(current, family, size_pt, bold=bold) / max(width_in, 0.1)
                if over > 1 and current == word:
                    count += int(over)
            else:
                count += 1
                current = word
        lines += count
    return lines


def fit(
    paragraphs: Sequence[str],
    width_in: float,
    height_in: float,
    *,
    family: str,
    largest: float,
    smallest: float,
    bold: bool = False,
    line_spacing: float = 1.18,
    paragraph_gap: float = 0.35,
    indent_in: float = 0.0,
) -> Fit:
    """The largest size (in half points) between `largest` and `smallest` at which the
    paragraphs fit the box; `paragraph_gap` is the space after a paragraph, in lines."""
    size = largest
    lines = 0
    while True:
        lines = sum(
            wrapped_lines(p, width_in - indent_in, family, size, bold=bold) for p in paragraphs
        )
        gaps = max(0, len(paragraphs) - 1) * paragraph_gap
        needed = (lines * line_spacing + gaps * line_spacing) * size / 72
        if needed <= height_in:
            return Fit(size, True, lines)
        if size - 0.5 < smallest:
            return Fit(smallest, False, lines)
        size -= 0.5
