"""Canonicalise entity surface forms: case, diacritics, honorifics, transliteration variants.

Two different jobs, deliberately kept apart:

* `canonical_form` is what a person reads -- "Dr. Ahmed Al-Masri" filed as
  "Ahmed Al-Masri". Letters and case survive, because a name shown back wrong is
  worse than one filed twice.
* `match_key` is what the resolver compares. It throws away everything a typist
  varies -- case, Latin accents, Arabic harakat, hamza carriers, punctuation -- and
  is never shown to anyone.

The Arabic letter work is `processing.cleaning`'s, not a second copy of it: the same
folding has to serve entity names and the search index or a name found by search
would resolve to a different entity than the same name found by NER.
"""

from __future__ import annotations

import re
import unicodedata

from offline_analyzer.processing.cleaning import fold_for_search, normalize_arabic

#: Titles that attach to a name without being part of it. Matched at the start,
#: repeatedly, so "Prof. Dr. Ahmed" files under "Ahmed".
#:
#: Arabic definite-article forms are listed in full rather than stripped as "ال+",
#: because that prefix is part of a great many surnames (الأنصاري) and removing it
#: would merge unrelated people.
LEADING_HONORIFICS: frozenset[str] = frozenset(
    {
        # English and transliterated
        "dr", "mr", "mrs", "ms", "miss", "prof", "professor", "eng", "engineer",
        "sir", "madam", "rev", "hon", "capt", "col", "gen", "lt", "sgt",
        "sheikh", "shaikh", "sayed", "sayyed", "hajj", "haj",
        # Arabic
        "د", "أ", "م", "الدكتور", "الدكتورة", "الأستاذ", "الأستاذة",
        "المهندس", "المهندسة", "السيد", "السيدة", "الآنسة", "الشيخ",
        "الحاج", "الحاجة", "المحامي", "القاضي",
    }
)  # fmt: skip

#: Credentials that trail a name. "Ahmed Al-Masri, PhD" is the same person as
#: "Ahmed Al-Masri".
TRAILING_HONORIFICS: frozenset[str] = frozenset(
    {"phd", "md", "mba", "jr", "sr", "ii", "iii", "esq", "cpa", "pe"}
)

#: Kept out of the match key. Hyphens and apostrophes are the ones that matter:
#: Al-Masri, Al Masri and AlMasri are one surname, and O'Brien is typed both ways.
_PUNCTUATION = re.compile(r"[^\w\s]", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")
#: A token as it appears for honorific comparison: no case, no trailing dot.
_TOKEN_EDGES = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)


def canonical_form(name: str) -> str:
    """The display name: honorifics gone, spacing tidy, letters as written."""
    tidied = _WHITESPACE.sub(" ", strip_honorifics(name)).strip()
    # Punctuation left dangling by a stripped credential: "Layla Haddad, PhD" loses
    # the PhD and would otherwise be filed as "Layla Haddad,".
    return tidied.strip(" ,;:.،؛")  # includes the Arabic comma and semicolon


def match_key(name: str) -> str:
    """The comparison key for two surface forms of the same name.

    Everything a typist varies is thrown away. Empty is a legitimate answer for a
    name that was nothing but punctuation, and the resolver treats it as unmatchable
    rather than matching every other empty key.
    """
    text = canonical_form(name).casefold()
    text = normalize_arabic(text)  # harakat and tatweel
    text = fold_for_search(text)  # hamza carriers, teh marbuta, alef maqsura
    # NFD then drop the combining marks: é becomes e, and any Arabic mark the
    # ranges above missed goes here too.
    text = "".join(
        char for char in unicodedata.normalize("NFD", text) if unicodedata.category(char) != "Mn"
    )
    # Al-Masri / Al Masri / AlMasri collapse to one key, which is the point.
    text = _PUNCTUATION.sub(" ", text)
    return _WHITESPACE.sub("", text)


def strip_honorifics(name: str) -> str:
    """Drop leading titles and trailing credentials, however many are stacked.

    A name that is *only* an honorific is returned unchanged: "Dr" on its own is the
    best label we have for whoever that was, and an empty canonical name would fail
    the entities table's NOT NULL for no gain.
    """
    tokens = name.split()
    if not tokens:
        return name

    start, end = 0, len(tokens)
    while start < end - 1 and _bare(tokens[start]) in LEADING_HONORIFICS:
        start += 1
    while end > start + 1 and _bare(tokens[end - 1]) in TRAILING_HONORIFICS:
        end -= 1

    stripped = tokens[start:end]
    return " ".join(stripped) if stripped else name


def same_name(left: str, right: str) -> bool:
    """Whether two surface forms are the same name once normalised."""
    key = match_key(left)
    return bool(key) and key == match_key(right)


def _bare(token: str) -> str:
    """One token as honorifics are listed: no case, no surrounding punctuation."""
    return _TOKEN_EDGES.sub("", token).casefold()
