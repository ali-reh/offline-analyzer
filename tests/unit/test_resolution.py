"""EntityResolver (OA-24): one name, however it was typed, resolving to one entity.

Plain lists, no database: what is under test is the matching rule, and the service is
what decides anything gets written.
"""

from __future__ import annotations

from offline_analyzer.core.models import Entity, Mention
from offline_analyzer.nlp.resolution import EntityResolver, resolve_all


def mention(text: str, entity_type: str = "PERSON", *, chunk: str = "chunk-0") -> Mention:
    return Mention(
        text=text,
        entity_type=entity_type,
        document_id="doc-1",
        chunk_id=chunk,
        confidence=0.9,
    )


def entity(name: str, entity_type: str = "PERSON", *aliases: str) -> Entity:
    return Entity(entity_type=entity_type, canonical_name=name, aliases=list(aliases))


# --- exact match ----------------------------------------------------------------


def test_the_same_name_resolves_to_the_existing_entity() -> None:
    known = entity("Ahmed Al-Masri")
    resolver = EntityResolver([known])

    result = resolver.resolve(mention("Ahmed Al-Masri"))

    assert result is not None
    assert result.entity.id == known.id
    assert result.created is False


def test_a_known_alias_resolves_to_its_entity() -> None:
    known = entity("Ahmed Al-Masri", "PERSON", "A. Al-Masri")
    resolver = EntityResolver([known])

    result = resolver.resolve(mention("A. Al-Masri"))

    assert result is not None and result.entity.id == known.id


def test_case_spacing_and_punctuation_are_the_same_name() -> None:
    known = entity("Ahmed Al-Masri")
    resolver = EntityResolver([known])

    # The last one carries a non-breaking hyphen, which is what a PDF often holds.
    for surface in ("ahmed al-masri", "AHMED AL MASRI", "Ahmed  AlMasri", "Ahmed Al‑Masri"):  # noqa: RUF001
        result = resolver.resolve(mention(surface))
        assert result is not None, surface
        assert result.entity.id == known.id, surface


def test_an_honorific_does_not_make_a_second_person() -> None:
    known = entity("Ahmed Al-Masri")
    resolver = EntityResolver([known])

    result = resolver.resolve(mention("Dr. Ahmed Al-Masri"))

    assert result is not None and result.entity.id == known.id


def test_a_new_surface_form_is_learned_as_an_alias() -> None:
    known = entity("Ahmed Al-Masri")
    resolver = EntityResolver([known])

    result = resolver.resolve(mention("Dr. Ahmed Al-Masri"))

    assert result is not None
    assert result.new_alias == "Dr. Ahmed Al-Masri"
    assert "Dr. Ahmed Al-Masri" in result.entity.aliases


def test_a_second_sighting_of_a_known_form_adds_nothing() -> None:
    resolver = EntityResolver([entity("Ahmed Al-Masri")])

    resolver.resolve(mention("Ahmed Al-Masri"))
    result = resolver.resolve(mention("Ahmed Al-Masri"))

    assert result is not None and result.new_alias is None


# --- Arabic ---------------------------------------------------------------------


def test_arabic_letter_variants_are_one_person() -> None:
    """أحمد and احمد differ only by a hamza the typist may or may not have typed."""
    known = entity("أحمد المصري")
    resolver = EntityResolver([known])

    result = resolver.resolve(mention("احمد المصري"))

    assert result is not None and result.entity.id == known.id


def test_arabic_honorifics_and_harakat_are_stripped() -> None:
    known = entity("أحمد المصري")
    resolver = EntityResolver([known])

    result = resolver.resolve(mention("الدكتور أَحْمَد المصري"))

    assert result is not None and result.entity.id == known.id


def test_arabic_and_latin_names_stay_separate() -> None:
    """Transliteration is not resolution: merging these needs evidence nobody has."""
    resolver = EntityResolver([entity("أحمد المصري")])

    result = resolver.resolve(mention("Ahmed Al-Masri"))

    assert result is not None and result.created is True


# --- new entities ---------------------------------------------------------------


def test_an_unknown_name_becomes_a_new_entity() -> None:
    resolver = EntityResolver()

    result = resolver.resolve(mention("Layla Haddad"))

    assert result is not None
    assert result.created is True
    assert result.entity.canonical_name == "Layla Haddad"


def test_the_canonical_name_drops_the_honorific() -> None:
    resolver = EntityResolver()

    result = resolver.resolve(mention("Prof. Dr. Layla Haddad, PhD"))

    assert result is not None
    assert result.entity.canonical_name == "Layla Haddad"
    assert result.entity.aliases == ["Prof. Dr. Layla Haddad, PhD"]


def test_two_mentions_of_one_new_name_make_one_entity() -> None:
    resolver = EntityResolver()

    first = resolver.resolve(mention("Layla Haddad"))
    second = resolver.resolve(mention("layla haddad"))

    assert first is not None and second is not None
    assert first.entity.id == second.entity.id
    assert second.created is False


def test_the_same_name_under_two_types_is_two_entities() -> None:
    """ "Dubai" the place and "Dubai" the company are not one thing."""
    resolver = EntityResolver()

    place = resolver.resolve(mention("Dubai", "LOCATION"))
    company = resolver.resolve(mention("Dubai", "ORGANIZATION"))

    assert place is not None and company is not None
    assert place.entity.id != company.entity.id


def test_a_name_that_is_only_punctuation_is_dropped() -> None:
    resolver = EntityResolver()

    assert resolver.resolve(mention("--- ...")) is None


# --- fuzzy and duplicates -------------------------------------------------------


def test_a_near_miss_matches_above_the_threshold() -> None:
    known = entity("Acme Holdings", "ORGANIZATION")
    resolver = EntityResolver([known], match_threshold=0.85)

    result = resolver.resolve(mention("Acme Holdngs", "ORGANIZATION"))  # typo

    assert result is not None and result.entity.id == known.id


def test_a_distant_name_does_not_match() -> None:
    resolver = EntityResolver([entity("Acme Holdings", "ORGANIZATION")])

    result = resolver.resolve(mention("Globex Industries", "ORGANIZATION"))

    assert result is not None and result.created is True
    assert result.candidates == ()


def test_a_name_in_the_middle_band_creates_an_entity_and_asks_a_person() -> None:
    """Close enough to be suspicious, not close enough to merge silently."""
    known = entity("Ahmed Al-Masri")
    resolver = EntityResolver([known], match_threshold=0.95, candidate_threshold=0.70)

    result = resolver.resolve(mention("Ahmed Al-Masry"))

    assert result is not None
    assert result.created is True
    [candidate] = result.candidates
    assert {candidate.entity_id, candidate.other_id} == {result.entity.id, known.id}
    assert 0.70 <= candidate.score < 0.95


def test_two_equally_good_matches_are_flagged_rather_than_picked_silently() -> None:
    twin_a = entity("Mohammed Ali")
    twin_b = entity("Mohamed Ali")
    resolver = EntityResolver([twin_a, twin_b], match_threshold=0.80)

    result = resolver.resolve(mention("Mohammad Ali"))

    assert result is not None
    [candidate] = result.candidates
    assert {candidate.entity_id, candidate.other_id} == {twin_a.id, twin_b.id}


def test_one_clear_winner_is_not_flagged_as_a_duplicate() -> None:
    """The counterpart: a runner-up below the match threshold is simply a worse
    match, not an ambiguity, and must not fill the review queue with noise."""
    resolver = EntityResolver(
        [entity("Mohammed Ali"), entity("Layla Haddad")], match_threshold=0.85
    )

    result = resolver.resolve(mention("Mohammad Ali"))

    assert result is not None and result.candidates == ()


def test_a_fuzzy_match_never_crosses_types() -> None:
    resolver = EntityResolver([entity("Acme Holdings", "ORGANIZATION")], match_threshold=0.5)

    result = resolver.resolve(mention("Acme Holdings", "PERSON"))

    assert result is not None and result.created is True


def test_resolution_is_deterministic_whatever_order_entities_arrive_in() -> None:
    names = [entity("Acme Holdings", "ORGANIZATION"), entity("Acme Holding", "ORGANIZATION")]

    forward = EntityResolver(names, match_threshold=0.99).resolve(
        mention("Acme Holdngs", "ORGANIZATION")
    )
    backward = EntityResolver(list(reversed(names)), match_threshold=0.99).resolve(
        mention("Acme Holdngs", "ORGANIZATION")
    )

    assert forward is not None and backward is not None
    assert forward.entity.canonical_name == backward.entity.canonical_name


# --- batches --------------------------------------------------------------------


def test_resolve_all_keeps_order_and_drops_the_unusable() -> None:
    resolver = EntityResolver()

    results = resolve_all(
        resolver,
        [mention("Layla Haddad"), mention("..."), mention("Acme Holdings", "ORGANIZATION")],
    )

    assert [r.entity.canonical_name for r in results] == ["Layla Haddad", "Acme Holdings"]


def test_the_resolver_reports_everything_it_knows_about() -> None:
    resolver = EntityResolver([entity("Ahmed Al-Masri")])

    resolver.resolve(mention("Layla Haddad"))

    assert {e.canonical_name for e in resolver.entities} == {"Ahmed Al-Masri", "Layla Haddad"}
