from __future__ import annotations

import pytest

from offline_analyzer.processing.language import (
    RIGHT_TO_LEFT,
    Script,
    detect,
    detect_language,
)

ARABIC = "عقد إيجار بين الطرفين، شركة أكمي القابضة والمستأجر، بمبلغ أربعة آلاف دولار"
ENGLISH = "This lease agreement is made between ACME Holding Ltd and the tenant."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (ARABIC, "ar"),
        (ENGLISH, "en"),
        ("Der Vertrag wurde zwischen beiden Parteien geschlossen.", "en"),
        ("Договор аренды между сторонами подписан вчера.", "ru"),
        ("חוזה שכירות בין הצדדים נחתם אתמול בבוקר", "he"),
    ],
)
def test_the_script_names_the_language(text: str, expected: str) -> None:
    """German answers "en" on purpose: within a script this reports the language the
    app is configured for, and Latin-vs-Latin needs a model this app will not ship."""
    assert detect_language(text) == expected


def test_too_little_text_is_not_guessed_at() -> None:
    """A page number or a page OCR gave up on must not set the language for a whole
    document; the column is nullable precisely so this can say nothing."""
    assert detect_language("OK") is None
    assert detect_language("") is None
    assert detect_language("   \n  12  \n ") is None


def test_digits_and_punctuation_are_not_evidence() -> None:
    assert detect_language("2024-118 :: 4,500.00 (USD) --- [#42] @@@") is None


def test_confidence_is_the_winning_script_share() -> None:
    guess = detect(ENGLISH)

    assert guess.language == "en"
    assert guess.confidence == 1.0
    assert guess.scripts == {Script.LATIN: 1.0}


def test_a_letterhead_does_not_flip_the_document() -> None:
    """The real shape of these files: an Arabic contract with an English header."""
    guess = detect("ACME Holding Ltd\n" + ARABIC * 6)

    assert guess.language == "ar"
    assert 0.0 < guess.scripts[Script.LATIN] < 0.2
    assert guess.is_mixed is False


def test_a_genuinely_bilingual_page_is_reported_as_mixed() -> None:
    guess = detect(ARABIC + "\n" + ENGLISH)

    assert guess.is_mixed is True
    assert guess.confidence < 0.8, "a 50/50 page should not claim near-certainty"


def test_a_long_document_is_sampled_beyond_its_opening() -> None:
    """A head-only sample would file this whole contract as English."""
    cover = "English cover page. " * 4_000
    body = ARABIC * 4_000

    assert detect_language(cover + body) == "ar"


def test_arabic_presentation_forms_count_as_arabic() -> None:
    """PDF text layers and some OCR output hand back shaped glyphs (FB50+) rather
    than base letters; counting only the base block would miss them entirely."""
    shaped = "ﻟﺎﺴﺑ ﻠﻛﺎﺵ ﻟﺎﺴﺑ"

    assert detect_language(shaped) == "ar"


def test_japanese_is_told_from_chinese_by_its_kana() -> None:
    """Chinese is han only; Japanese threads kana through it, so any kana settles it
    however small the share."""
    assert detect_language("租赁合同由双方于昨天正式签署生效") == "zh"
    assert detect_language("契約書は両者の間で締結されました") == "ja"


def test_right_to_left_is_exposed_for_the_ui() -> None:
    assert detect(ARABIC).is_right_to_left is True
    assert detect(ENGLISH).is_right_to_left is False
    assert {"ar", "he"} <= RIGHT_TO_LEFT


def test_nothing_found_is_not_right_to_left() -> None:
    guess = detect("")

    assert guess.language is None
    assert guess.is_right_to_left is False
    assert guess.is_mixed is False
