from __future__ import annotations

from offline_analyzer.processing.cleaning import (
    clean_text,
    collapse_whitespace,
    matchable,
    normalize_arabic,
)


def test_nfkc_turns_presentation_forms_into_plain_letters() -> None:
    # Arabic shaped forms, as PDF extraction often yields them, plus fullwidth Latin.
    assert clean_text("ﻛﺘﺎﺏ") == "كتاب"
    assert clean_text("ＡＢＣ") == "ABC"  # noqa: RUF001


def test_hyphenated_line_breaks_are_rejoined() -> None:
    assert clean_text("inter-\nnational") == "international"
    assert clean_text("co-\n   operation") == "cooperation"


def test_hyphens_inside_a_line_are_kept() -> None:
    assert clean_text("a well-known clause") == "a well-known clause"


def test_arabic_diacritics_and_tatweel_are_dropped() -> None:
    assert clean_text("الْكِتَاب") == "الكتاب"
    assert clean_text("كـــتاب") == "كتاب"


def test_arabic_letters_that_change_a_name_are_preserved() -> None:
    """Conservative on purpose: this text is shown to the reader, not just indexed."""
    for name in ("أحمد", "إبراهيم", "آمنة", "مكتبة", "ليلى"):
        assert clean_text(name) == name


def test_invisible_characters_are_removed() -> None:
    assert clean_text("sig­nature") == "signature"
    assert clean_text("﻿كتاب​ عربي") == "كتاب عربي"


def test_whitespace_collapses_but_paragraphs_survive() -> None:
    source = "  Title   here \n\n\n\n Body line one \n Body line two  "

    assert clean_text(source) == "Title here\n\nBody line one\nBody line two"


def test_collapse_whitespace_keeps_single_newlines() -> None:
    """Table rows and list items carry meaning in their line breaks."""
    assert collapse_whitespace("Name | Role\nAlice | CEO") == "Name | Role\nAlice | CEO"


def test_normalize_arabic_leaves_other_scripts_alone() -> None:
    assert normalize_arabic("Invoice 2024 - ACME Ltd.") == "Invoice 2024 - ACME Ltd."


def test_cleaning_is_idempotent() -> None:
    source = "  inter-\nnational  كـــتاب \n\n\n دفعة ​ ثانية "

    once = clean_text(source)
    assert clean_text(once) == once


def test_matching_looks_through_precomposed_accents() -> None:
    """One character in, one out: the offsets still point at the text as written."""
    text, origin = matchable("Café Résumé")

    assert text == "cafe resume"
    assert origin == list(range(len("Café Résumé")))


def test_matching_keeps_a_hangul_syllable_whole() -> None:
    """A syllable decomposes into letters, none of them a mark: nothing to drop."""
    assert matchable("한국")[0] == "한국"
