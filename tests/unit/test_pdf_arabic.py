# ruff: noqa: RUF001  (Arabic letters and digits, on purpose)

"""Arabic read right out of a PDF's glyphs (ingestion/extractors/pdf_arabic.py): the
spaces a PDF leaves out, the ligatures it writes backwards, the vowel marks that broke
words, and Arabic-Indic digits read backwards (the analysis benchmark, 2026-11-10)."""

from __future__ import annotations

from typing import Any

from offline_analyzer.ingestion.extractors.pdf_arabic import (
    digits_reversed,
    digits_turned,
    has_arabic,
    line_text,
)


def _glyph(c: str, x0: float, x1: float, size: float = 12.0) -> dict[str, Any]:
    return {"c": c, "bbox": (x0, 0.0, x1, size), "size": size}


def _line(*glyphs: dict[str, Any]) -> dict[str, Any]:
    return {"spans": [{"chars": list(glyphs)}]}


def test_a_gap_between_arabic_words_is_a_space() -> None:
    # Right to left: «بين» from x 110 to 80, then «مصر» from 70 to 40, no space glyph.
    line = _line(
        _glyph("ب", 100, 110),
        _glyph("ي", 90, 100),
        _glyph("ن", 80, 90),
        _glyph("م", 60, 70),
        _glyph("ص", 50, 60),
        _glyph("ر", 40, 50),
    )

    assert line_text(line) == "بين مصر"


def test_glyphs_side_by_side_stay_one_word() -> None:
    line = _line(_glyph("م", 60, 70), _glyph("ص", 50, 60), _glyph("ر", 40, 50))

    assert line_text(line) == "مصر"


def test_a_ligature_written_backwards_is_put_back() -> None:
    # «بين» written ب, then a zero-width ن, then the ي it is drawn over.
    line = _line(_glyph("ب", 100, 110), _glyph("ن", 100, 100), _glyph("ي", 90, 100))

    assert line_text(line) == "بين"


def test_a_vowel_mark_neither_stays_nor_splits_the_word() -> None:
    # «الأوّل»: the shadda's own box sits between و and ل.
    line = _line(
        _glyph("ا", 100, 105),
        _glyph("ل", 95, 100),
        _glyph("أ", 90, 95),
        _glyph("و", 85, 90),
        _glyph("ّ", 78, 84),
        _glyph("ل", 72, 78),
    )

    assert line_text(line) == "الأول"


def test_a_shadda_drawn_with_its_vowel_does_not_split_the_word() -> None:
    # «يلقّبون»: the shadda and fatha come as one glyph (U+FC60), a space and two marks
    # once normalised.
    line = _line(
        _glyph("ي", 100, 105),
        _glyph("ل", 95, 100),
        _glyph("ق", 90, 95),
        _glyph(chr(0xFC60), 88, 92),
        _glyph("ب", 85, 90),
        _glyph("و", 80, 85),
        _glyph("ن", 75, 80),
    )

    assert line_text(line) == "يلقبون"


def test_arabic_indic_digits_stay() -> None:
    # A mark range up to U+0670 took the digits (U+0660-0669) out of every page.
    line = _line(
        _glyph("س", 100, 105),
        _glyph("ن", 95, 100),
        _glyph("ة", 90, 95),
        _glyph("١", 80, 84),
        _glyph("٨", 76, 80),
        _glyph("٠", 72, 76),
        _glyph("١", 68, 72),
    )

    assert line_text(line) == "سنة ١٨٠١"


def test_latin_words_keep_their_spaces() -> None:
    line = _line(
        _glyph("I", 10, 14),
        _glyph("r", 14, 18),
        _glyph("a", 18, 23),
        _glyph("q", 23, 28),
        _glyph(" ", 28, 31),
        _glyph("w", 31, 38),
        _glyph("a", 38, 43),
        _glyph("r", 43, 47),
    )

    assert line_text(line) == "Iraq war"


def test_years_tell_when_the_digits_were_read_backwards() -> None:
    assert digits_reversed(["سنة ٦٢٠٢", "بين ٥٢٠٢ و٦٢٠٢"])
    assert not digits_reversed(["سنة ٢٠٢٦", "بين ٢٠٢٥ و٢٠٢٦"])
    # One odd number is no evidence: a document's digits are turned only when it is.
    assert not digits_reversed(["رقم الهاتف ٦٢٠٢"])
    assert not digits_reversed(["no digits at all"])


def test_turning_keeps_a_number_whole() -> None:
    turned = digits_turned("المبلغ ٠٠٥٬٢١ دولار في ٥١/٣")
    assert turned == "المبلغ ١٢٬٥٠٠ دولار في ٣/١٥"
    assert digits_turned("Western 2026 stays") == "Western 2026 stays"


def test_only_arabic_pages_are_rebuilt() -> None:
    assert has_arabic("سنة ١٨٠١")
    assert not has_arabic("The Iraq War, 2003")
