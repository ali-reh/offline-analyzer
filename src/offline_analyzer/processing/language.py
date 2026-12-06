"""Lightweight language detection per document/chunk (drives OCR language and prompts).

This reads *scripts*, not grammar: it counts which alphabets the text is written in
and names the language that script implies. That is a deliberate limit. Telling
English from French needs word statistics and a model file, and this app has no use
for the distinction -- what it needs is Arabic from English, which is the one
question a character count answers reliably and offline, on a page of OCR output
with half its words misread.

So `detect("Bonjour le monde")` says "en". Within a script, the answer is the
language this app is configured for, not a claim about the writing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum

# How much text settles the question. A language label is not a legal finding, and
# 60k characters is dozens of pages; scanning a 400-page book in full would cost
# real time across an import for an answer that stopped changing on page three.
SAMPLE_SIZE = 60_000

# Below this many letters there is nothing to count: "OK", a page number, or a page
# the OCR gave up on. Saying nothing is better than a coin flip that reaches the
# database and drives the prompt for the whole document.
MINIMUM_CHARACTERS = 12


class Script(StrEnum):
    ARABIC = "arabic"
    LATIN = "latin"
    HEBREW = "hebrew"
    CYRILLIC = "cyrillic"
    GREEK = "greek"
    HAN = "han"
    KANA = "kana"
    HANGUL = "hangul"


# Ranges rather than unicodedata lookups: this runs over every page of every import,
# and a compiled character class is scanned in C instead of per character in Python.
_PATTERNS: dict[Script, re.Pattern[str]] = {
    # Arabic presentation forms (FB50+, FE70+) matter here: PDF text layers and
    # some OCR output hand back shaped glyphs rather than base letters.
    Script.ARABIC: re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]"),
    Script.LATIN: re.compile(r"[A-Za-zÀ-ɏḀ-ỿ]"),  # noqa: RUF001
    Script.HEBREW: re.compile(r"[֐-׿יִ-ﭏ]"),
    Script.CYRILLIC: re.compile(r"[Ѐ-ԯ]"),
    Script.GREEK: re.compile(r"[Ͱ-Ͽἀ-῿]"),
    Script.HAN: re.compile(r"[㐀-䶿一-鿿豈-﫿]"),
    Script.KANA: re.compile(r"[぀-ヿ]"),
    Script.HANGUL: re.compile(r"[ᄀ-ᇿ㄰-㆏가-힯]"),
}

_LANGUAGE_BY_SCRIPT: dict[Script, str] = {
    Script.ARABIC: "ar",
    Script.LATIN: "en",
    Script.HEBREW: "he",
    Script.CYRILLIC: "ru",
    Script.GREEK: "el",
    Script.HAN: "zh",
    Script.KANA: "ja",
    Script.HANGUL: "ko",
}

#: Languages written right to left. The UI's RTL pass and the OCR prompt both need
#: this, and both would otherwise hard-code a list of their own.
RIGHT_TO_LEFT: frozenset[str] = frozenset({"ar", "he", "fa", "ur"})


@dataclass(frozen=True, slots=True)
class LanguageGuess:
    """What was found, and how strongly.

    `confidence` is the winning script's share of the letters counted -- evidence,
    not a probability. An Arabic contract with an English letterhead lands around
    0.9; a genuinely bilingual page lands near 0.5, and that is worth showing a user
    rather than rounding away.
    """

    language: str | None
    confidence: float = 0.0
    scripts: dict[Script, float] = field(default_factory=dict)

    @property
    def is_right_to_left(self) -> bool:
        return self.language in RIGHT_TO_LEFT

    @property
    def is_mixed(self) -> bool:
        """Two scripts with a real share each. The caller may want to run OCR with
        both languages hinted rather than committing to one."""
        return sum(1 for share in self.scripts.values() if share >= 0.15) > 1


def detect(text: str, *, minimum_characters: int = MINIMUM_CHARACTERS) -> LanguageGuess:
    counts = _counts(text)
    total = sum(counts.values())
    if total < minimum_characters:
        return LanguageGuess(language=None)

    dominant = max(counts, key=lambda script: counts[script])
    ratios = {script: count / total for script, count in counts.items()}
    return LanguageGuess(
        language=_language_for(dominant, counts),
        confidence=ratios[dominant],
        scripts=ratios,
    )


def detect_language(text: str, *, minimum_characters: int = MINIMUM_CHARACTERS) -> str | None:
    """The one-line form, for filling `Document.language`. None when there is not
    enough text to say, which the column is nullable to allow for."""
    return detect(text, minimum_characters=minimum_characters).language


def _language_for(dominant: Script, counts: dict[Script, int]) -> str:
    # Japanese is mostly han characters with kana mixed through it; Chinese has no
    # kana at all. So any kana at all settles it, however small the share.
    if dominant is Script.HAN and counts.get(Script.KANA):
        return "ja"
    return _LANGUAGE_BY_SCRIPT[dominant]


def _counts(text: str) -> dict[Script, int]:
    sample = _sample(text)
    counts = {script: len(pattern.findall(sample)) for script, pattern in _PATTERNS.items()}
    return {script: count for script, count in counts.items() if count}


def _sample(text: str, budget: int = SAMPLE_SIZE) -> str:
    """Take the head, the middle and the tail rather than the first N characters.

    Arabic documents in this domain routinely open with an English cover page or
    letterhead, and a head-only sample would file the whole contract as English.
    """
    if len(text) <= budget:
        return text
    third = budget // 3
    middle = (len(text) - third) // 2
    return text[:third] + text[middle : middle + third] + text[-third:]
