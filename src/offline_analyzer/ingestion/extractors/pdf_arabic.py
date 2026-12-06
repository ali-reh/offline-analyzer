# ruff: noqa: RUF002  (Arabic letters and digits, on purpose)

"""Arabic text read right out of PDFs (the analysis benchmark, 2026-11-10).

PyMuPDF's plain text of many Arabic PDFs is damaged: in the Hindawi books (and the
like, written by Aspose) about 40% of the spaces between words are missing -- the PDF
places words apart instead of writing a space -- and a ligature's two letters come out
swapped («بين» read «بني»); in others every run of Arabic-Indic digits comes out
backwards (٢٠٢٦ read ٦٢٠٢), and a shadda doubles its letter. Only about half the words
of six Arabic history books came out right; read as below, 98.8-99.5% (scored against
the same books' EPUB text).

So a page with Arabic on it is rebuilt from its glyphs: a space where two glyphs of a
line stand apart with none between them, a zero-width ligature glyph put back after its
partner, the vowel marks left out (search ignores them; misplaced, they broke words),
the presentation forms as plain letters. And the digit runs of a document are turned
round when its years say they were read backwards -- decided for the whole document,
so a PDF read right is left alone.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_ARABIC = re.compile("[\u0600-\u06ff\ufb50-\ufdff\ufe70-\ufeff]")
#: The vowel marks, shadda, sukun, tanween, superscript alef, tatweel -- not the
#: Arabic-Indic digits and separators between them (U+0660-066D), which a range to
#: U+0670 took out of every page (2026-11-10: the dates of six books gone).
_MARK = re.compile("[\u064b-\u065f\u0670\u0640\ufe70-\ufe7f]")
#: A run of Arabic-Indic digits, with the separators inside a number, a date or a time.
_INDIC_RUN = re.compile("[\u0660-\u0669](?:[\u0660-\u0669\u066b\u066c,.:/]*[\u0660-\u0669])?")
_TO_WESTERN = str.maketrans(
    "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669", "0123456789"
)
#: A gap wider than this share of the font size is a space between words.
GAP = 0.125


def _is_mark(glyph: str) -> bool:
    """A vowel mark, or a glyph that is only marks: a shadda with its vowel drawn as one
    (U+FC60-FC62) becomes a space and two marks in plain letters, and the space split
    «تلقّب» into «تلق ب» (2026-11-10)."""
    if _MARK.match(glyph):
        return True
    plain = unicodedata.normalize("NFKC", glyph).strip()
    return bool(plain) and all(_MARK.match(part) for part in plain)


def has_arabic(text: str) -> bool:
    return bool(_ARABIC.search(text))


def page_text(page: Any) -> str:
    """The page's text, each line rebuilt from its glyphs (for a page with Arabic)."""
    lines: list[str] = []
    for block in page.get_text("rawdict")["blocks"]:
        if block.get("type"):
            continue  # a picture
        for line in block["lines"]:
            text = line_text(line)
            if text.strip():
                lines.append(text)
        lines.append("")
    text = "\n".join(lines).strip() + "\n"
    return _MARK.sub("", unicodedata.normalize("NFKC", text))


def line_text(line: dict[str, Any]) -> str:
    """One line of a page's "rawdict", its glyphs put together as words."""
    chars = [c for span in line["spans"] for c in span["chars"]]
    out: list[str] = []
    #: The extent of what was written last: a glyph, or a ligature's two together.
    last: tuple[float, float] | None = None
    last_arabic = False
    i = 0
    while i < len(chars):
        char = chars[i]
        x0, _, x1, _ = char["bbox"]
        if _is_mark(char["c"]):
            # A vowel mark is left out, its width the letter's: a shadda's own gap made
            # «الأو ل» of «الأوّل».
            if last is not None:
                last = (min(last[0], x0), max(last[1], x1))
            i += 1
            continue
        # A ligature: a zero-width glyph, then the glyph sharing its right edge -- the
        # pair was written in visual order; put back as read, and measured as one.
        if x1 - x0 < 0.01 and i + 1 < len(chars) and abs(chars[i + 1]["bbox"][2] - x1) < 0.5:
            group = [chars[i + 1], char]
            i += 2
        else:
            group = [char]
            i += 1
        left = min(g["bbox"][0] for g in group)
        right = max(g["bbox"][2] for g in group)
        text = "".join(g["c"] for g in group)
        if text.strip() and last is not None and out and out[-1] != " ":
            height = group[0]["bbox"][3] - group[0]["bbox"][1]
            size = max(1.0, float(group[0].get("size") or height))
            arabic = bool(_ARABIC.match(text[0])) or last_arabic
            # Right to left, the one before stands on the right.
            gap = last[0] - right if arabic else left - last[1]
            if gap > GAP * size:
                out.append(" ")
        out.append(text)
        if text.strip():
            last = (left, right)
            last_arabic = bool(_ARABIC.match(text[-1]))
        else:
            last = None
    return "".join(out)


def digits_reversed(texts: list[str]) -> bool:
    """Whether a document's Arabic-Indic digit runs were read backwards: its years say
    so -- «٦٢٠٢» is no year, «٢٠٢٦» is."""
    forward = backward = 0
    for text in texts:
        for run in _INDIC_RUN.findall(text):
            plain = run.translate(_TO_WESTERN)
            if len(plain) != 4 or not plain.isdigit():
                continue
            if 1000 <= int(plain) <= 2100:
                forward += 1
            elif 1000 <= int(plain[::-1]) <= 2100:
                backward += 1
    return backward > forward and backward >= 2


def digits_turned(text: str) -> str:
    """Every Arabic-Indic digit run turned round: «٠٠٥٬٢١» is «١٢٬٥٠٠»."""
    return _INDIC_RUN.sub(lambda m: m.group(0)[::-1], text)
