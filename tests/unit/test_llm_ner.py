"""LlmEntityExtractor (OA-24): reading entities out of a model that cannot be trusted.

Half of these are about the model misbehaving, because that is the failure mode this
module exists for: the "parser" is a language model, and one bad chunk in a 400-page
contract must cost that chunk's entities, never the document.
"""

from __future__ import annotations

import json

import pytest

from offline_analyzer.config.settings import LlmSection, NerSection
from offline_analyzer.core.models import Chunk
from offline_analyzer.core.ports import EntityExtractor
from offline_analyzer.nlp.ner.llm_ner import CANONICAL_HINT, LlmEntityExtractor, extract_all
from tests.fakes import ScriptedModel

ENGLISH = "Ahmed Al-Masri signed for Acme Holdings in Dubai on 3 March 2024."
ARABIC = "وقع أحمد المصري نيابة عن شركة أكمي القابضة في دبي."


def chunk(text: str = ENGLISH, *, index: int = 0, document_id: str = "doc-1") -> Chunk:
    return Chunk(
        id=f"chunk-{index}",
        document_id=document_id,
        index=index,
        text=text,
        page_start=1,
        page_end=1,
        token_count=20,
    )


def build(replies: list[str] | str, **ner: object) -> tuple[LlmEntityExtractor, ScriptedModel]:
    model = ScriptedModel(replies)
    extractor = LlmEntityExtractor(
        model,
        llm=LlmSection(),
        ner=NerSection(**{"entity_types": ["PERSON", "ORGANIZATION", "LOCATION", "DATE"], **ner}),
    )
    return extractor, model


def test_it_satisfies_the_port() -> None:
    extractor, _ = build("{}")
    port: EntityExtractor = extractor

    assert port is extractor


# --- English and Arabic ---------------------------------------------------------


def test_english_entities_come_back_typed_and_placed() -> None:
    extractor, _ = build(
        ScriptedModel.entities(
            {"text": "Ahmed Al-Masri", "type": "PERSON", "confidence": 0.95},
            {"text": "Acme Holdings", "type": "ORGANIZATION", "confidence": 0.9},
            {"text": "Dubai", "type": "LOCATION", "confidence": 0.88},
        )
    )

    mentions = extractor.extract(chunk())

    assert [(m.text, m.entity_type) for m in mentions] == [
        ("Ahmed Al-Masri", "PERSON"),
        ("Acme Holdings", "ORGANIZATION"),
        ("Dubai", "LOCATION"),
    ]
    # Offsets point back into the chunk, which is what highlighting needs.
    first = mentions[0]
    assert ENGLISH[first.char_start : first.char_end] == "Ahmed Al-Masri"
    assert first.document_id == "doc-1" and first.chunk_id == "chunk-0"


def test_arabic_names_survive_exactly_as_written() -> None:
    """The reason this is a prompt and not an off-the-shelf NER model."""
    extractor, _ = build(
        ScriptedModel.entities(
            {"text": "أحمد المصري", "type": "PERSON", "confidence": 0.93},
            {"text": "شركة أكمي القابضة", "type": "ORGANIZATION", "confidence": 0.9},
        )
    )

    mentions = extractor.extract(chunk(ARABIC))

    assert [m.text for m in mentions] == ["أحمد المصري", "شركة أكمي القابضة"]
    assert ARABIC[mentions[0].char_start : mentions[0].char_end] == "أحمد المصري"


def test_the_prompt_carries_the_allowed_types_and_the_text() -> None:
    extractor, model = build(ScriptedModel.entities())

    extractor.extract(chunk())

    [prompt] = model.prompts
    # DATE is configured here but is a value, not an entity: it never reaches the prompt.
    assert "Allowed types: PERSON, ORGANIZATION, LOCATION." in prompt
    assert ENGLISH in prompt


# --- a model that misbehaves ----------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        '{"entities": [',  # cut off mid-array
        "",
        '{"entities": "Ahmed"}',  # right key, wrong shape
        "[1, 2, 3]",  # a list of non-objects
        '{"result": []}',  # no entities key
    ],
    ids=["prose", "truncated", "empty", "wrong-type", "scalars", "missing-key"],
)
def test_an_unreadable_reply_costs_that_chunk_and_nothing_else(reply: str) -> None:
    extractor, _ = build(reply)

    assert extractor.extract(chunk()) == []


def test_one_broken_chunk_does_not_stop_the_document() -> None:
    extractor, _ = build(
        [
            ScriptedModel.entities({"text": "Ahmed Al-Masri", "type": "PERSON"}),
            "}{ broken",
            ScriptedModel.entities({"text": "Dubai", "type": "LOCATION"}),
        ]
    )

    mentions = extract_all(extractor, [chunk(index=0), chunk(index=1), chunk(index=2)])

    assert [m.text for m in mentions] == ["Ahmed Al-Masri", "Dubai"]


def test_a_type_nobody_asked_for_is_dropped() -> None:
    """One invented "COMPANY" beside "ORGANIZATION" splits every question about
    companies in two, so it never reaches the table."""
    extractor, _ = build(
        ScriptedModel.entities(
            {"text": "Acme Holdings", "type": "COMPANY"},
            {"text": "Ahmed", "type": "PERSON"},
            {"text": "Tuesday", "type": ""},
        )
    )

    mentions = extractor.extract(chunk())

    assert [m.text for m in mentions] == ["Ahmed"]


def test_a_known_type_in_the_wrong_case_is_kept() -> None:
    extractor, _ = build(ScriptedModel.entities({"text": "Ahmed", "type": "person"}))

    [mention] = extractor.extract(chunk())

    assert mention.entity_type == "PERSON"  # stored in the configured spelling


def test_an_entity_with_no_text_is_dropped() -> None:
    extractor, _ = build(
        ScriptedModel.entities({"text": "  ", "type": "PERSON"}, {"type": "PERSON"})
    )

    assert extractor.extract(chunk()) == []


def test_a_paraphrased_name_is_kept_without_offsets() -> None:
    """The model was told to quote the text and did not. The mention is still real;
    there is just no honest place to highlight it."""
    extractor, _ = build(ScriptedModel.entities({"text": "Ahmed al Masri", "type": "PERSON"}))

    [mention] = extractor.extract(chunk())

    assert mention.char_start is None and mention.char_end is None


# --- confidence -----------------------------------------------------------------


def test_entities_below_the_threshold_are_dropped() -> None:
    extractor, _ = build(
        ScriptedModel.entities(
            {"text": "Ahmed", "type": "PERSON", "confidence": 0.95},
            {"text": "Maybe Person", "type": "PERSON", "confidence": 0.2},
        ),
        min_confidence=0.6,
    )

    assert [m.text for m in extractor.extract(chunk())] == ["Ahmed"]


def test_a_percentage_confidence_is_read_as_one() -> None:
    """A model asked for 0..1 sometimes answers 95. Treating that as 95.0 would clamp
    to 1.0 and silently promote a guess to a certainty."""
    extractor, _ = build(
        ScriptedModel.entities({"text": "Ahmed", "type": "PERSON", "confidence": 95})
    )

    [mention] = extractor.extract(chunk())

    assert mention.confidence == pytest.approx(0.95)


def test_a_missing_confidence_means_the_model_did_not_doubt_itself() -> None:
    extractor, _ = build(ScriptedModel.entities({"text": "Ahmed", "type": "PERSON"}))

    [mention] = extractor.extract(chunk())

    assert mention.confidence == 1.0


# --- attributes -----------------------------------------------------------------


def test_attributes_and_the_canonical_hint_are_carried() -> None:
    extractor, _ = build(
        ScriptedModel.entities(
            {
                "text": "Mr. Al-Masri",
                "type": "PERSON",
                "canonical_name": "Ahmed Al-Masri",
                "attributes": {"role": "signatory", "since": "2024-03-03"},
            }
        )
    )

    [mention] = extractor.extract(chunk())

    assert mention.attributes["role"] == "signatory"
    assert mention.attributes[CANONICAL_HINT] == "Ahmed Al-Masri"


def test_attributes_that_are_not_an_object_are_dropped() -> None:
    extractor, _ = build(
        ScriptedModel.entities({"text": "Ahmed", "type": "PERSON", "attributes": "signatory"})
    )

    [mention] = extractor.extract(chunk())

    assert mention.attributes == {}


def test_a_bare_list_reply_is_accepted() -> None:
    """Some models skip the wrapper object. The entities are still there."""
    extractor, _ = build(json.dumps([{"text": "Ahmed", "type": "PERSON"}]))

    assert [m.text for m in extractor.extract(chunk())] == ["Ahmed"]


def test_an_empty_chunk_never_reaches_the_model() -> None:
    extractor, model = build(ScriptedModel.entities({"text": "Ahmed", "type": "PERSON"}))

    assert extractor.extract(chunk("   \n  ")) == []
    assert model.prompts == []


# --- dates and amounts are values, not entities (answers.md #2) --------------------------------

PRICED = "Ahmed Al-Masri pays 4500 USD a month from 1 March 2024."


def test_dates_and_amounts_are_never_filed_as_entities() -> None:
    extractor, _ = build(
        ScriptedModel.entities(
            {"text": "Ahmed Al-Masri", "type": "PERSON", "confidence": 0.9},
            {"text": "4500 USD", "type": "DATE", "confidence": 0.9},
            {"text": "1 March 2024", "type": "DATE", "confidence": 0.9},
            {"text": "4500 USD", "type": "MONEY", "confidence": 0.9},
        ),
        # An older config that still lists them.
        entity_types=["PERSON", "DATE", "MONEY"],
    )

    mentions = extractor.extract(chunk(PRICED))

    assert [(m.text, m.entity_type) for m in mentions] == [("Ahmed Al-Masri", "PERSON")]
    assert extractor.entity_types == ("PERSON",)


def test_they_ride_along_as_attributes_of_the_entity() -> None:
    extractor, _ = build(
        ScriptedModel.entities(
            {
                "text": "Ahmed Al-Masri",
                "type": "PERSON",
                "confidence": 0.9,
                "attributes": {"rent": "4500 USD", "from": "1 March 2024"},
            }
        )
    )

    [mention] = extractor.extract(chunk(PRICED))

    assert mention.attributes["rent"] == "4500 USD"
    assert mention.attributes["from"] == "1 March 2024"


def test_a_number_filed_as_a_name_is_dropped() -> None:
    extractor, _ = build(
        ScriptedModel.entities({"text": "4500", "type": "ORGANIZATION", "confidence": 0.9})
    )
    assert extractor.extract(chunk(PRICED)) == []


def test_the_prompt_defines_the_types_and_sends_values_to_attributes() -> None:
    extractor, model = build(ScriptedModel.entities(), entity_types=["PERSON", "DATE"])
    extractor.extract(chunk(PRICED))
    [prompt] = model.prompts
    assert "- PERSON: a named individual person" in prompt
    assert "- DATE" not in prompt
    assert "Allowed types: PERSON." in prompt
    assert "Dates and amounts are not entities" in prompt
