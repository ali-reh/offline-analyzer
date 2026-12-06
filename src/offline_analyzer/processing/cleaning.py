"""Normalise extracted text: Unicode NFKC, de-hyphenation, Arabic letter-form
normalisation, whitespace collapse."""

from __future__ import annotations

import re
import unicodedata

# Invisible in the document, but they cost tokens and break keyword matches.
_INVISIBLE = re.compile(r"[­​‌‍\u200E\u200F⁠﻿]")
# A word broken across a line break: "inter-\nnational" -> "international".
# Typesetters use all three hyphen characters for the break.
_HYPHEN_LINE_BREAK = re.compile(r"(\w)[-‐‑][ \t]*\n[ \t]*(\w)")  # noqa: RUF001
# Tashkeel, superscript alef and Quranic marks. Letters themselves are left alone,
# so أ إ آ ة ى stay distinct and names still read as written.
_ARABIC_DIACRITICS = re.compile(r"[ً-ٰٟۖ-ۭ]")
_TATWEEL = "ـ"
_HORIZONTAL_SPACE = re.compile(r"[^\S\n]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    """Normalise one page of extracted text.

    Single newlines survive, because tables and lists carry meaning in them;
    runs of blank lines collapse to one, so paragraphs stay detectable.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text)
    text = _HYPHEN_LINE_BREAK.sub(r"\1\2", text)
    text = normalize_arabic(text)
    return collapse_whitespace(text)


def normalize_arabic(text: str) -> str:
    """Drop tatweel and diacritics, which vary by typist and never change the word."""
    return _ARABIC_DIACRITICS.sub("", text.replace(_TATWEEL, ""))


# Letter forms people type interchangeably: the hamza carriers all stand for alef,
# teh marbuta and heh are swapped constantly at the end of a word, and alef maqsura
# is routinely typed as yeh. Searching for إيجار must find ايجار and the reverse.
#
# This is for the search index only. `clean_text` above leaves these letters alone on
# purpose, so stored text and people's names still read the way they were written;
# folding is applied to the copy FTS5 indexes and to the query, never to what is
# shown or exported.
#
# RUF001 is silenced per line: the linter reads Arabic alef as a Latin "l" and heh as
# an "o". They are the letters this table exists for.
SEARCH_FOLD = {
    "أ": "ا",  # noqa: RUF001
    "إ": "ا",  # noqa: RUF001
    "آ": "ا",  # noqa: RUF001
    "ٱ": "ا",  # noqa: RUF001
    "ة": "ه",  # noqa: RUF001
    "ى": "ي",
    "ؤ": "و",
    "ئ": "ي",
}
_SEARCH_FOLD_TABLE = str.maketrans(SEARCH_FOLD)


def fold_for_search(text: str) -> str:
    """Fold letter forms that vary by typist, for matching only.

    One character in, one character out. That is not incidental: it means an offset
    in the folded text is the same offset in the original, which is what lets a match
    found here be highlighted in the text the reader actually sees.
    """
    return text.translate(_SEARCH_FOLD_TABLE)


#: Tatweel stretches a word for looks; like a vowel mark it is not part of the word.
_TATWEEL = "ـ"


def ignored_in_matching(char: str) -> bool:
    """Marks a match looks through: combining marks (Arabic vowels, shadda, a Latin
    accent written separately) and tatweel."""
    return char == _TATWEEL or unicodedata.category(char) == "Mn"


def matchable(text: str, *, case_sensitive: bool = False) -> tuple[str, list[int]]:
    """Text as search compares it, and where each of its characters came from.

    Letter forms folded (as `fold_for_search`), vowel marks and tatweel dropped, and
    lower-cased unless the search matches case. Dropping marks changes the length, so
    the second value maps every character of the result back to its index in `text`:
    a match found here is highlighted there, on the page as it was written.

    Accents are looked through whether written separately or precomposed. Stored text
    is NFKC (`clean_text`), so "é" is one character, not "e" plus a mark; each
    character is decomposed and its marks dropped, or "cafe" would not find "Café" --
    which the word index (chunks_fts, `remove_diacritics`) always could.
    """
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        if ignored_in_matching(char):
            continue
        # Only when one letter is left: a Hangul syllable decomposes into several
        # jamo and none of them is a mark, so it stays whole.
        bases = [c for c in unicodedata.normalize("NFD", char) if not ignored_in_matching(c)]
        char = bases[0] if len(bases) == 1 else char
        char = char.translate(_SEARCH_FOLD_TABLE)
        if not case_sensitive:
            lower = char.lower()
            # One character in, one out: a lower-casing that grows a character
            # (İ -> i̇) would break the map, so that rare letter keeps its case.
            char = lower if len(lower) == 1 else char
        chars.append(char)
        origin.append(index)
    return "".join(chars), origin


def search_index_text(text: str) -> str:
    """What the substring index holds for `text`: folded and without marks, case
    kept (the index folds case itself). Registered with SQLite as oa_search_fold."""
    return matchable(text, case_sensitive=True)[0]


def collapse_whitespace(text: str) -> str:
    text = _HORIZONTAL_SPACE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", text).strip()


def fold_name(name: str) -> str:
    """The form the name index holds and queries are compared against.

    Harakat and tatweel go, then the hamza carriers and teh marbuta that vary by
    typist. Never applied to what is stored or shown: `entity_aliases.alias` keeps
    the spelling the document used.
    """
    return fold_for_search(normalize_arabic(name))


def rejection_key(name: str) -> str:
    """How a deleted entity's name is remembered and matched (entity_rejections):
    folded like the name index, and without case, so "4500 usd" is caught too."""
    return fold_name(name).casefold()
