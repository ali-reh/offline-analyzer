"""NER via the local Qwen model and prompts/extract_entities.md. Multilingual, including Arabic.

Off-the-shelf NER models are trained on Latin-script news and miss Arabic personal
and company names, which is most of what this library holds. The local instruct model
already reads Arabic, so entity extraction is a prompt rather than a second set of
weights to ship.

The cost of that choice is that the "parser" is a language model, so this module is
mostly about not trusting it: a chunk whose reply is broken JSON, or carries a type
nobody asked for, is a chunk with no entities -- never a failed document.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Sequence
from typing import Any

from offline_analyzer.config.settings import LlmSection, NerSection
from offline_analyzer.core.models import Chunk, Mention
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.prompts.loader import render

logger = logging.getLogger(__name__)

SYSTEM = (
    "You find named entities in text, in any language, and answer only with JSON. "
    "You never translate a name: return it exactly as the text writes it."
)

#: Where the model's suggested full name is kept on a Mention. The resolver reads it
#: as a hint; `mentions.attributes` is a free-form JSON object, so it costs no schema.
CANONICAL_HINT = "canonical_name"

#: One line per type for the prompt. Without them the model had only the bare type
#: names to go on, and filed "4500 USD" as a DATE.
DEFINITIONS: dict[str, str] = {
    "PERSON": 'a named individual person ("Noura Al-Sabah", "Mr. Haddad"). Not a job title alone.',
    "ORGANIZATION": "a named company, ministry, court, bank or other body "
    '("Al-Mutawa Trading Company").',
    "LOCATION": "a named place: country, city, district, building or address.",
    "EVENT": "a named occurrence such as a meeting, signing or project "
    '("the 2023 annual general meeting").',
    "PRODUCT": "a named product, model or service.",
}

#: Values, not things: a date or an amount has no history of its own. They are
#: kept as attributes of the entity they belong to ("rent": "4500 USD", "signed":
#: "1 March 2024") and never filed as entities, whatever ner.entity_types lists.
VALUE_TYPES = frozenset({"DATE", "MONEY", "TIME", "PERCENT", "QUANTITY", "NUMBER"})

ENTITY_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "type": {"type": "string"},
                    "canonical_name": {"type": "string"},
                    "confidence": {"type": "number"},
                    "attributes": {"type": "object"},
                },
                "required": ["text", "type"],
            },
        }
    },
    "required": ["entities"],
}


class LlmEntityExtractor:
    """The `entities` stage's reader: one chunk in, its mentions out."""

    def __init__(self, model: LanguageModel, *, llm: LlmSection, ner: NerSection) -> None:
        self._model = model
        self._llm = llm
        self._ner = ner

    @property
    def entity_types(self) -> tuple[str, ...]:
        """The types asked for, less the values (VALUE_TYPES) an older config may list."""
        return tuple(t for t in self._ner.entity_types if t.upper() not in VALUE_TYPES)

    def extract(self, chunk: Chunk) -> list[Mention]:
        """Every mention in one chunk, or none when the model's reply is unusable."""
        if not chunk.text.strip():
            return []
        prompt = render(
            "extract_entities",
            text=chunk.text,
            entity_types=", ".join(self.entity_types),
            definitions="\n".join(
                f"- {entity_type}: {DEFINITIONS.get(entity_type.upper(), 'as the name says.')}"
                for entity_type in self.entity_types
            ),
        )
        reply = self._model.complete(
            prompt,
            system=SYSTEM,
            max_tokens=self._llm.max_tokens,
            temperature=self._llm.temperature,
            json_schema=ENTITY_SCHEMA,
        )
        return self._mentions(reply, chunk)

    def _mentions(self, reply: str, chunk: Chunk) -> list[Mention]:
        records = _records(reply)
        if records is None:
            # One unreadable chunk in a 400-page contract is not a failed import.
            logger.warning(
                "Unreadable entity reply for chunk %s of %s: %r",
                chunk.index,
                chunk.document_id,
                reply[:200],
            )
            return []

        allowed = {entity_type.casefold(): entity_type for entity_type in self.entity_types}
        mentions: list[Mention] = []
        for record in records:
            mention = self._mention(record, chunk, allowed)
            if mention is not None:
                mentions.append(mention)
        return mentions

    def _mention(self, record: object, chunk: Chunk, allowed: dict[str, str]) -> Mention | None:
        if not isinstance(record, dict):
            return None
        text = str(record.get("text", "")).strip()
        raw_type = str(record.get("type", "")).strip()
        if not text or not raw_type:
            return None

        # A type nobody asked for is dropped rather than stored: `entities` is
        # queried by type, and one invented "COMPANY" beside "ORGANIZATION" splits
        # every question about companies in two.
        entity_type = allowed.get(raw_type.casefold())
        if entity_type is None:
            logger.debug("Dropping %r: %r is not an allowed type", text, raw_type)
            return None

        # The model's own confidence filters little; the shape of the text is a check
        # it cannot talk its way past.
        if not plausible(entity_type, text):
            logger.debug("Dropping %r: does not look like a %s", text, entity_type)
            return None

        confidence = _confidence(record.get("confidence"))
        if confidence < self._ner.min_confidence:
            return None

        attributes = _attributes(record.get("attributes"))
        # The model's idea of the full name -- "Mr. Al-Masri" in the text, "Ahmed
        # Al-Masri" here. Only a suggestion: the resolver decides what an entity is
        # called, so it rides in attributes rather than becoming a Mention field.
        suggested = str(record.get("canonical_name", "")).strip()
        if suggested:
            attributes.setdefault(CANONICAL_HINT, suggested)

        start, end = _offsets(chunk.text, text)
        return Mention(
            text=text,
            entity_type=entity_type,
            document_id=chunk.document_id,
            chunk_id=chunk.id,
            page=chunk.page_start,
            char_start=start,
            char_end=end,
            confidence=confidence,
            attributes=attributes,
        )


def _records(reply: str) -> Sequence[object] | None:
    """The `entities` array, or None when the reply cannot be read as one."""
    try:
        data = json.loads(reply)
    except json.JSONDecodeError:
        return None
    if isinstance(data, list):  # a model that skipped the wrapper object
        return data
    if not isinstance(data, dict):
        return None
    entities = data.get("entities")
    return entities if isinstance(entities, list) else None


def _confidence(value: object) -> float:
    """Clamped to 0..1. A model asked for a probability sometimes answers 95, and a
    missing confidence means the model did not doubt itself."""
    try:
        confidence = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1.0
    if confidence > 1.0 and confidence <= 100.0:
        confidence /= 100.0
    return min(max(confidence, 0.0), 1.0)


def _attributes(value: object) -> dict[str, Any]:
    """Only a JSON object survives; anything else is dropped rather than wrapped,
    because `mentions.attributes` is read back as an object by everything."""
    return {str(key): item for key, item in value.items()} if isinstance(value, dict) else {}


def _offsets(haystack: str, needle: str) -> tuple[int | None, int | None]:
    """Where the surface form sits in the chunk, for in-place highlighting.

    The model is asked for the text exactly as written, but it paraphrases anyway;
    when it has, there is no honest offset to record and both ends stay None.
    """
    start = haystack.find(needle)
    return (None, None) if start < 0 else (start, start + len(needle))


def extract_all(extractor: LlmEntityExtractor, chunks: Iterable[Chunk]) -> list[Mention]:
    """Every mention in a document, chunk by chunk, in chunk order."""
    return [mention for chunk in chunks for mention in extractor.extract(chunk)]


# --- does the text fit the type? -------------------------------------------------

_LETTER = re.compile(r"[^\W\d_]")


def plausible(entity_type: str, text: str) -> bool:
    """Whether `text` could be an entity at all: a name has letters, so "4500" or
    "12/03" is a value the model mislabelled. Loose on purpose -- the model reads
    names better than any pattern; this only catches what is plainly not one."""
    return bool(_LETTER.search(text))
