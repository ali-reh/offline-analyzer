"""Text cleaning that keeps meaning: each step reports whether it changed anything,
so the log can say exactly what was done to which record.

Whitespace handling is the app's own (`processing.cleaning.collapse_whitespace`):
single newlines survive, so lists and paragraphs keep their shape. Arabic letters
are never folded here -- أ/إ/ة/ى stay as written -- because folding belongs to search,
not to the stored text (see processing/cleaning.py).
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from offline_analyzer.processing.cleaning import collapse_whitespace

from .config import CleaningConfig

# Zero-width space/joiner, word joiner, BOM, soft hyphen, bidi marks and embeddings.
# ZWNJ (U+200C) is deliberately absent: Persian and Urdu spell with it.
_INVISIBLE = re.compile("[\u00ad\u200b\u200d\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
# C0 and C1 controls except tab (09), newline (0A) and carriage return (0D, handled
# by whitespace normalisation).
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_TATWEEL = "ـ"
_WORD = re.compile(r"\w+", re.UNICODE)

#: Sequences that appear when UTF-8 text was decoded as Latin-1/cp1252 ("Ø§Ù„" for "ال").
_MOJIBAKE = re.compile(
    "[\u00c3\u00c2\u00d8\u00d9][\u0080-\u00bf\u2018-\u203a\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u02c6\u02dc]"
)


@dataclass
class CleanResult:
    text: str
    operations: list[str] = field(default_factory=list)  # names of steps that changed the text


def clean_text(text: str, config: CleaningConfig) -> CleanResult:
    result = CleanResult(text)

    def step(name: str, new: str) -> None:
        if new != result.text:
            result.operations.append(name)
            result.text = new

    if config.unicode_form != "none":
        step(
            f"unicode_{config.unicode_form.lower()}",
            unicodedata.normalize(config.unicode_form, result.text),
        )
    if config.remove_invisible:
        step("remove_invisible", _INVISIBLE.sub("", result.text))
    if config.remove_control_chars:
        step("remove_control_chars", _CONTROL.sub("", result.text))
    if config.remove_tatweel:
        step("remove_tatweel", result.text.replace(_TATWEEL, ""))
    if config.normalize_whitespace:
        step("normalize_whitespace", normalize_whitespace(result.text))
    return result


def normalize_whitespace(text: str) -> str:
    """CRLF and CR to LF, non-breaking and other horizontal spaces to one space,
    each line trimmed, three or more line breaks to one blank line."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return collapse_whitespace(text)


def count_words(text: str) -> int:
    return len(_WORD.findall(text))


def invalid_char_count(text: str) -> int:
    """Characters that show the text was damaged: replacement characters, stray
    controls, and Latin-1 mojibake pairs."""
    return text.count("\ufffd") + len(_CONTROL.findall(text)) + len(_MOJIBAKE.findall(text))


def dedup_key(text: str) -> str:
    """What two records must share to count as exact duplicates: the cleaned text
    with case folded and whitespace collapsed. Nothing else is folded -- two
    statements that differ by one letter are different statements."""
    return " ".join(text.casefold().split())
