from __future__ import annotations

import json
import math
import re
import zlib
from collections.abc import Callable, Sequence

from offline_analyzer.core.models import (
    OcrResult,
    OcrWord,
    Template,
    TemplateField,
    TemplateProfile,
    TemplateVersion,
)


class FakeLanguageModel:
    name = "fake"

    def __init__(self, *, token_ratio: int = 2) -> None:
        self.prompts: list[str] = []
        self.token_ratio = token_ratio

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        self.prompts.append(prompt)
        return "fake summary"

    def count_tokens(self, text: str) -> int:
        return len(text) // self.token_ratio


class FakeChatModel:
    """Answers every chat with one scripted reply, streamed a word at a time, and
    keeps each conversation it was sent so a test can read the prompt back.

    A call with a JSON schema -- the follow-up rewrite -- is kept apart, in
    `structured`, and answered with `structured_reply`, so the answer conversations
    read the same whether or not a rewrite ran first.
    """

    name = "fake-chat"

    def __init__(
        self,
        reply: str = "Fake answer [1].",
        *,
        structured_reply: str = "{}",
        token_ratio: int = 2,
    ) -> None:
        self.reply = reply
        self.structured_reply = structured_reply
        self.token_ratio = token_ratio
        self.conversations: list[list[dict[str, str]]] = []
        self.structured: list[list[dict[str, str]]] = []
        #: Whether reasoning was asked for, per answer call.
        self.thinking: list[bool | None] = []

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
        on_token: Callable[[str], None] | None = None,
        think: bool | None = None,
    ) -> str:
        if json_schema is not None:
            self.structured.append([dict(message) for message in messages])
            return self.structured_reply
        self.conversations.append([dict(message) for message in messages])
        self.thinking.append(think)
        if on_token is not None:
            for piece in re.findall(r"\s*\S+", self.reply):
                on_token(piece)
        return self.reply

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        messages = [{"role": "system", "content": system}] if system else []
        return self.chat([*messages, {"role": "user", "content": prompt}], json_schema=json_schema)

    def count_tokens(self, text: str) -> int:
        return len(text) // self.token_ratio


class FakeOcr:
    def __init__(self, text: str = "fake OCR text", confidence: float = 1.0) -> None:
        self.text = text
        self.confidence = confidence
        self.images: list[bytes] = []

    def image_to_text(self, image: bytes) -> OcrResult:
        self.images.append(image)
        return OcrResult(
            text=self.text,
            mean_confidence=self.confidence,
            words=[OcrWord(text=word, confidence=self.confidence) for word in self.text.split()],
        )


class SummarizingFakeModel:
    """A model that answers in whatever shape the caller's schema asks for.

    `FakeLanguageModel` above returns "fake summary" to everything, which cannot
    exercise a map-reduce: the combine step needs section summaries long enough to
    overflow a context, and both JSON steps need JSON. Every prompt is recorded, so a
    test can check that none of them ever grew too large.
    """

    name = "fake"

    def __init__(
        self,
        *,
        section_chars: int = 600,
        confidence: float = 0.9,
        category: str = "Contract",
        token_ratio: int = 2,
        reply: str | None = None,
    ) -> None:
        self.prompts: list[str] = []
        self.schemas: list[dict[str, object] | None] = []
        self.section_chars = section_chars
        self.confidence = confidence
        self.category = category
        self.token_ratio = token_ratio
        # Verbatim reply, for testing what happens when a model ignores its grammar.
        self.reply = reply

    @property
    def free_text_calls(self) -> int:
        """Prompts answered without a schema: one per chunk, plus one per combine."""
        return sum(1 for schema in self.schemas if schema is None)

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        self.prompts.append(prompt)
        self.schemas.append(json_schema)
        if self.reply is not None:
            return self.reply
        if json_schema is None:
            # A section summary, long enough that enough of them will not fit at once.
            return "Section summary. " * (self.section_chars // 17)
        properties = json_schema.get("properties", {})
        if isinstance(properties, dict) and "category" in properties:
            return json.dumps(
                {"category": self.category, "confidence": self.confidence, "reason": "fixture"}
            )
        return json.dumps(
            {
                "short": "A short summary.",
                "detailed": "A longer summary, in prose.",
                "key_points": ["Rent is 4500 USD", "Twelve months", "Sixty days notice"],
                "keywords": ["lease", "rent", "tenant"],
            }
        )

    def count_tokens(self, text: str) -> int:
        return len(text) // self.token_ratio


class FakeEmbedder:
    def __init__(self, dimensions: int = 3) -> None:
        self.dimensions = dimensions
        self.inputs: list[list[str]] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        values = list(texts)
        self.inputs.append(values)
        return [[float(index) for index in range(self.dimensions)] for _ in values]


class BagOfWordsEmbedder:
    """An embedder that actually separates texts, for testing vector search.

    `FakeEmbedder` above returns the same vector for everything, which is fine for
    "was the embedder called" but useless for "did the nearest one come back". This
    hashes each word into a bucket and normalises, so texts sharing words are close
    and texts sharing none are orthogonal. Deterministic across processes: CRC32, not
    Python's per-process randomised hash().

    It is not a language model. It cannot put "rental contract" near "lease
    agreement" -- only the real weights do that, which is what the integration test
    is for. What it can test is the machinery around them.
    """

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions
        self.inputs: list[list[str]] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        values = list(texts)
        self.inputs.append(values)
        return [self._vector(text) for text in values]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in re.findall(r"\w+", text.lower()):
            vector[zlib.crc32(word.encode("utf-8")) % self.dimensions] += 1.0
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            # Cosine distance is undefined against a zero vector; a fixed direction
            # keeps the table happy and stays far from every real text.
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]


# COMMENTED OUT with the rest of Neo4j (OA-25 runs on SQLite, ADR-0002).
# class FakeGraphStore:
#     def __init__(self) -> None:
#         self.entities: list[Entity] = []
#         self.documents: list[Document] = []
#         self.chunks: list[Chunk] = []
#         self.mentions: list[tuple[str, Mention]] = []
#         self.states: list[EntityState] = []
#         self.relations: list[EntityRelation] = []
#
#     def ensure_schema(self) -> None:
#         return None
#
#     def upsert_entity(self, entity: Entity) -> Entity:
#         self.entities.append(entity)
#         return entity
#
#     def upsert_document(self, document: Document) -> None:
#         self.documents.append(document)
#
#     def upsert_chunk(self, chunk: Chunk) -> None:
#         self.chunks.append(chunk)
#
#     def record_mention(self, entity_id: str, mention: Mention) -> None:
#         self.mentions.append((entity_id, mention))
#
#     def record_state(self, state: EntityState) -> None:
#         self.states.append(state)
#
#     def record_relation(self, relation: EntityRelation) -> None:
#         self.relations.append(relation)
#
#     def find_entities(self, name: str, entity_type: str | None = None) -> list[Entity]:
#         return [
#             entity
#             for entity in self.entities
#             if entity.canonical_name == name
#             and (entity_type is None or entity.entity_type == entity_type)
#         ]
#
#     def entity_history(self, entity_id: str) -> list[EntityState]:
#         return [state for state in self.states if state.entity_id == entity_id]


class ScriptedModel:
    """A model that replies from a script, for the entity stage.

    `SummarizingFakeModel` answers by inspecting the schema, which cannot express
    "this chunk finds two people, the next one finds nothing, the third returns
    broken JSON". Replies are consumed in order; once the script runs out the last
    reply repeats, so a test only has to script the chunks it cares about.
    """

    name = "fake"

    def __init__(self, replies: Sequence[str] | str, *, token_ratio: int = 2) -> None:
        self.replies = [replies] if isinstance(replies, str) else list(replies)
        self.prompts: list[str] = []
        self.systems: list[str | None] = []
        self.token_ratio = token_ratio

    @staticmethod
    def entities(*records: dict[str, object]) -> str:
        """One reply carrying these entity records."""
        return json.dumps({"entities": list(records)}, ensure_ascii=False)

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        self.prompts.append(prompt)
        self.systems.append(system)
        index = min(len(self.prompts) - 1, len(self.replies) - 1)
        return self.replies[index] if self.replies else "{}"

    def count_tokens(self, text: str) -> int:
        return len(text) // self.token_ratio


class FakeTemplateRepository:
    """The TemplateRepository port in memory, for the template service's tests."""

    def __init__(self) -> None:
        self.templates: dict[str, Template] = {}
        self.versions: dict[str, TemplateVersion] = {}

    def add(self, template: Template, version: TemplateVersion) -> Template:
        self.templates[template.id] = template.model_copy(update={"versions": []})
        self.versions[version.id] = version.model_copy(update={"number": 1})
        return self._full(template.id)

    def add_version(self, version: TemplateVersion) -> TemplateVersion:
        numbers = [v.number for v in self.versions.values() if v.template_id == version.template_id]
        numbered = version.model_copy(update={"number": max(numbers, default=0) + 1})
        self.versions[numbered.id] = numbered
        return numbered

    def get(self, template_id: str) -> Template | None:
        return self._full(template_id) if template_id in self.templates else None

    def version_by_hash(self, sha256: str) -> TemplateVersion | None:
        same = [v for v in self.versions.values() if v.sha256 == sha256]
        return min(same, key=lambda v: v.created_at) if same else None

    def list_templates(
        self, *, category: str | None = None, include_archived: bool = False
    ) -> list[Template]:
        return sorted(
            (
                t
                for t in self.templates.values()
                if (category is None or t.category == category)
                and (include_archived or not t.archived)
            ),
            key=lambda t: t.updated_at,
            reverse=True,
        )

    def save(self, template: Template) -> Template:
        self.templates[template.id] = template.model_copy(update={"versions": []})
        return template

    def save_fields(self, version_id: str, fields: Sequence[TemplateField]) -> None:
        self.versions[version_id] = self.versions[version_id].model_copy(
            update={"fields": list(fields)}
        )

    def delete(self, template_id: str) -> bool:
        self.versions = {k: v for k, v in self.versions.items() if v.template_id != template_id}
        return self.templates.pop(template_id, None) is not None

    def save_profile(self, version_id: str, profile: TemplateProfile | None) -> None:
        self.versions[version_id] = self.versions[version_id].model_copy(
            update={"profile": profile}
        )

    def _full(self, template_id: str) -> Template:
        versions = sorted(
            (v for v in self.versions.values() if v.template_id == template_id),
            key=lambda v: v.number,
        )
        return self.templates[template_id].model_copy(update={"versions": versions})
