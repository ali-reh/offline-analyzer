"""Entity name normalisation (OA-24).

Two functions with opposite jobs: `canonical_form` keeps what a reader needs,
`match_key` throws away everything a typist varies.
"""

from __future__ import annotations

import pytest

from offline_analyzer.nlp.normalization import (
    canonical_form,
    match_key,
    same_name,
    strip_honorifics,
)

# --- canonical_form: what a person reads ----------------------------------------


@pytest.mark.parametrize(
    ("written", "filed"),
    [
        ("Dr. Ahmed Al-Masri", "Ahmed Al-Masri"),
        ("Prof. Dr. Layla Haddad", "Layla Haddad"),
        ("Layla Haddad, PhD", "Layla Haddad"),
        ("Mr.  Ahmed   Al-Masri ", "Ahmed Al-Masri"),
        ("الدكتور أحمد المصري", "أحمد المصري"),
        ("المهندسة ليلى حداد", "ليلى حداد"),
    ],
)
def test_the_title_goes_and_the_name_stays_as_written(written: str, filed: str) -> None:
    assert canonical_form(written) == filed


def test_letters_and_case_survive() -> None:
    """A name shown back wrong is worse than one filed twice."""
    assert canonical_form("O'Brien-Smith") == "O'Brien-Smith"
    assert canonical_form("MacDonald") == "MacDonald"


def test_a_name_that_is_only_a_title_is_kept() -> None:
    """ "Dr" alone is the best label anyone has for whoever that was, and the
    entities table will not take an empty canonical name."""
    assert canonical_form("Dr.") == "Dr"  # the trailing dot is punctuation, the label stays
    assert strip_honorifics("Dr") == "Dr"
    assert canonical_form("الدكتور") == "الدكتور"


def test_an_arabic_surname_starting_with_al_is_not_mistaken_for_a_title() -> None:
    """Stripping "ال" as a prefix would merge every al-surname in the library."""
    assert canonical_form("الأنصاري") == "الأنصاري"


# --- match_key: what the resolver compares --------------------------------------


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Ahmed Al-Masri", "ahmed al masri"),
        ("Ahmed Al-Masri", "AhmedAlMasri"),
        ("Ahmed Al-Masri", "Dr. Ahmed Al-Masri"),
        ("O'Brien", "OBrien"),
        ("José García", "Jose Garcia"),
        ("أحمد المصري", "احمد المصري"),
        ("أحمد المصري", "أَحْمَد المصري"),
        ("فاطمة", "فاطمه"),
        ("ليلى", "ليلي"),
    ],
)
def test_these_are_one_name(left: str, right: str) -> None:
    assert same_name(left, right), f"{left!r} should match {right!r}"


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Ahmed Al-Masri", "Layla Haddad"),
        ("Acme Holdings", "Globex Industries"),
        ("أحمد المصري", "Ahmed Al-Masri"),  # transliteration is not resolution
        ("Ahmed", "Ahmad"),
    ],
)
def test_these_are_different_names(left: str, right: str) -> None:
    assert not same_name(left, right)


def test_a_name_of_pure_punctuation_has_no_key() -> None:
    """Empty is a real answer, and the resolver treats it as unmatchable rather
    than letting every such mention match every other."""
    assert match_key("--- ...") == ""
    assert same_name("...", "---") is False


def test_the_key_is_never_shown_to_anyone() -> None:
    """Documenting the split: the key is lowercase and spaceless, which is why
    canonical_form exists separately."""
    assert match_key("Dr. Ahmed Al-Masri") == "ahmedalmasri"
