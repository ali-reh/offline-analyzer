"""NER over chunks -> resolve to entities -> write mentions and the duplicate queue.

This is the `entities` pipeline stage. It runs for every document, because the
question it answers -- "what does the library know about this person" -- cannot be
asked of a selection somebody remembered to make.

Relations and the bi-temporal state chain are OA-25's, not this ticket's: what lands
here is entities, aliases and mentions, which is what those are built from.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import EntitySearchUnavailable
from offline_analyzer.core.models import (
    Chunk,
    ConnectedEntity,
    Document,
    DuplicateCandidate,
    DuplicateVerdict,
    EntityPicture,
    EntityRelation,
    EntityState,
    Mention,
    MergeReceipt,
    SearchFilters,
    SearchMode,
    SearchResult,
)
from offline_analyzer.core.ports import (
    DocumentRepository,
    EntityExtractor,
    EntityRepository,
    LanguageModel,
)
from offline_analyzer.nlp.ner.llm_ner import CANONICAL_HINT, LlmEntityExtractor
from offline_analyzer.nlp.resolution import EntityResolver
from offline_analyzer.pipeline.stages import StageFunction
from offline_analyzer.processing.cleaning import fold_for_search, rejection_key
from offline_analyzer.services.search_service import SearchService

logger = logging.getLogger(__name__)


class EntityReport(BaseModel):
    """What one document's entity stage produced."""

    document_id: str
    mentions: int = 0
    entities_created: int = 0
    duplicates_queued: int = 0
    #: Mentions the model found but the resolver could not turn into a name.
    dropped: int = 0


class BackfillReport(BaseModel):
    """A catch-up run over documents imported before this stage existed."""

    documents: list[EntityReport] = Field(default_factory=list)

    @property
    def mentions(self) -> int:
        return sum(report.mentions for report in self.documents)

    @property
    def entities_created(self) -> int:
        return sum(report.entities_created for report in self.documents)

    @property
    def duplicates_queued(self) -> int:
        return sum(report.duplicates_queued for report in self.documents)


class EntityService:
    def __init__(
        self,
        *,
        documents: DocumentRepository,
        entities: EntityRepository,
        extractor: EntityExtractor,
        match_threshold: float,
        candidate_threshold: float,
        search: SearchService | None = None,
    ) -> None:
        self._documents = documents
        self._entities = entities
        self._extractor = extractor
        self._match_threshold = match_threshold
        self._candidate_threshold = candidate_threshold
        # None on a build that only extracts entities. Searching inside one needs
        # the ordinary search, because it must behave exactly like it.
        self._search = search

    def extract(self, document: Document) -> EntityReport:
        """Find every name in one document and file it.

        The document's existing mentions go first, so re-running the stage -- after a
        crash, or in a catch-up run that overlaps -- replaces what it said rather
        than doubling it. Entities survive that: other documents still point at them.
        """
        chunks = self._documents.get_chunks(document.id)
        if not chunks:
            logger.debug("%s has no chunks; nothing to extract from", document.id)
            return EntityReport(document_id=document.id)
        return self._file(document, chunks, replace=True)

    def extract_chunks(self, document: Document, chunks: Sequence[Chunk]) -> EntityReport:
        """Find the names in some of a document's chunks -- the ones an OCR
        correction just rewrote -- and file them beside what the others already hold.

        The chunks it replaced took their mentions with them; the unchanged chunks
        kept theirs. So nothing is cleared first, and the model reads only what
        changed instead of the whole document.
        """
        if not chunks:
            self._entities.mark_extracted(document.id)
            return EntityReport(document_id=document.id)
        return self._file(document, chunks, replace=False)

    def is_extracted(self, document_id: str) -> bool:
        return self._entities.is_extracted(document_id)

    def _file(self, document: Document, chunks: Sequence[Chunk], *, replace: bool) -> EntityReport:
        """Extract, resolve and store the mentions in `chunks`. With `replace`, the
        document's existing mentions are cleared first."""
        mentions = [mention for chunk in chunks for mention in self._extractor.extract(chunk)]
        # Seeded from the whole library, not from this document: one person named in
        # four contracts has to come back as one entity, which is the entire point.
        resolver = EntityResolver(
            self._entities.list_entities(),
            match_threshold=self._match_threshold,
            candidate_threshold=self._candidate_threshold,
        )

        if replace:
            self._entities.clear_document(document.id)
        report = EntityReport(document_id=document.id)
        resolved: list[Mention] = []
        entity_ids: list[str] = []
        candidates: list[DuplicateCandidate] = []

        # Names a person deleted from the Entities screen: never filed again.
        rejected = self._entities.rejected_names()
        for mention in mentions:
            if _rejected(mention, rejected):
                report.dropped += 1
                continue
            resolution = resolver.resolve(mention)
            if resolution is None or (
                resolution.created
                and (mention.entity_type, rejection_key(resolution.entity.canonical_name))
                in rejected
            ):
                report.dropped += 1
                continue
            stored = self._entities.upsert_entity(resolution.entity)
            if resolution.created:
                report.entities_created += 1
            elif resolution.new_alias is not None:
                self._entities.add_aliases(stored.id, [resolution.new_alias])
            resolved.append(mention)
            entity_ids.append(stored.id)
            for candidate in resolution.candidates:
                candidates.append(
                    candidate.model_copy(
                        update={
                            "entity_id": _swap(candidate.entity_id, resolution.entity.id, stored.id)
                        }
                    )
                )

        self._entities.record_mentions(resolved, entity_ids)
        report.mentions = len(resolved)
        report.duplicates_queued = self._entities.record_duplicates(candidates)
        # Last, so a run that failed part way is not taken for a finished one.
        self._entities.mark_extracted(document.id)
        logger.info(
            "Entities for %s: %d mention(s), %d new entit(ies), %d duplicate(s) queued",
            document.id,
            report.mentions,
            report.entities_created,
            report.duplicates_queued,
        )
        return report

    def stage(self, document: Document) -> None:
        """The pipeline stage. Returns nothing: the runner records the outcome, and a
        failure here has to read like any other stage failure."""
        self.extract(document)

    # --- the graph (OA-25) --------------------------------------------------

    # COMMENTED OUT with the rest of Neo4j (OA-25 runs on SQLite, ADR-0002).
    #     def _project(
    #         self,
    #         document: Document,
    #         chunks: Sequence[Chunk],
    #         mentions: Sequence[Mention],
    #         entity_ids: Sequence[str],
    #     ) -> None:
    #         """Mirror this document's entities and mentions into the graph.
    #
    #         Best effort on purpose: the graph is the second place this information
    #         lands, so a Neo4j that is down must cost the graph and not the import. The
    #         SQLite write above has already happened and is what everything else reads.
    #         """
    #         if self._graph is None:
    #             return
    #         try:
    #             self._graph.upsert_document(document)
    #             for chunk in chunks:
    #                 self._graph.upsert_chunk(chunk)
    #             for entity in self._entities.list_entities():
    #                 self._graph.upsert_entity(entity)
    #             for mention, entity_id in zip(mentions, entity_ids, strict=True):
    #                 self._graph.record_mention(entity_id, mention)
    #         except Exception as exc:
    #             logger.warning("Could not project %s into the graph: %s", document.id, exc)

    def picture(self, entity_id: str) -> EntityPicture | None:
        """Everything the Entities screen draws for one name.

        Read from SQLite, per ADR-0002: the graph is derived and may be absent, so a
        screen that read it would go blank on a machine with no Neo4j.
        """
        return self._entities.entity_picture(entity_id)

    def related_at(self, entity_id: str, when: datetime) -> list[ConnectedEntity]:
        """How this entity's connections stood on a given day."""
        return self._entities.related_at(entity_id, when)

    def history(self, entity_id: str) -> list[EntityState]:
        """Every version this entity has had, oldest first."""
        return self._entities.entity_history(entity_id)

    def record_state(self, state: EntityState) -> None:
        """Note a new version of what is known, closing the one it replaces."""
        self._entities.record_state(state)

    def record_relation(self, relation: EntityRelation) -> None:
        self._entities.record_relation(relation)

    def merge(self, keep_id: str, merged_id: str) -> MergeReceipt:
        """Fold one entity into another. Reversible; see `unmerge`.

        SQLite decides, the graph follows. A merge that succeeded here and failed to
        project is a stale graph, which is rebuildable; the reverse would be a
        judgement recorded nowhere anybody reads.
        """
        receipt = self._entities.merge_entities(keep_id, merged_id)
        return receipt

    def unmerge(self, merged_id: str) -> MergeReceipt:
        receipt = self._entities.unmerge_entities(merged_id)
        return receipt

    # COMMENTED OUT with the rest of Neo4j (OA-25 runs on SQLite, ADR-0002).
    #     def _mirror(self, write: Callable[[GraphStore], object]) -> None:
    #         """Apply a write to the graph too, if there is one.
    #
    #         Best effort, like `_project`: the graph is derived, so a Neo4j that is down
    #         costs a rebuild rather than the operation.
    #         """
    #         if self._graph is None:
    #             return
    #         try:
    #             write(self._graph)
    #         except Exception as exc:
    #             logger.warning("Could not mirror into the graph: %s", exc)

    def confirm_duplicate(
        self, candidate_id: str, verdict: DuplicateVerdict
    ) -> MergeReceipt | None:
        """Answer one of the resolver's questions.

        "Merge" folds the pair together in the graph; "keep separate" records the
        judgement so a later catch-up run does not ask again. Either way the queue
        row is answered, which is what stops it coming back.
        """
        pending = {c.id: c for c in self._entities.list_duplicates(None)}
        candidate = pending.get(candidate_id)
        if candidate is None:
            raise ValueError(f"No duplicate candidate {candidate_id!r}.")

        receipt = None
        if verdict is DuplicateVerdict.MERGED:
            # The pair was recorded before any of this queue was answered, so either
            # side may since have been merged away. Merging onto that hidden entity
            # buried the other one's mentions, states and names where no list shows
            # them: given (A, B) and (B, C), merging A+B and then B+C lost C. The pair
            # is followed to the entities its ids stand for now.
            keep = self._entities.current_id(candidate.entity_id)
            merged = self._entities.current_id(candidate.other_id)
            if keep is None or merged is None:
                raise ValueError(f"Duplicate candidate {candidate_id!r} names a missing entity.")
            if keep != merged:  # equal: an earlier merge already joined them
                receipt = self.merge(keep, merged)
        self._entities.set_duplicate_verdict(candidate_id, verdict)
        return receipt

    # --- searching inside one entity (OA-51) --------------------------------

    def search_within(
        self,
        entity_id: str,
        query: str,
        *,
        mode: SearchMode = SearchMode.HYBRID,
        filters: SearchFilters | None = None,
        top_k: int | None = None,
    ) -> list[SearchResult]:
        """Ask one question inside one name.

        Two sources, one list. The documents that mention the entity, searched the
        ordinary way; and the entity's own record -- the roles it has held, who it is
        connected to and when -- which no document may spell out but which is a real
        answer to a question asked inside the entity.

        A matched fact resolves to the chunk that evidenced it, so it comes back as
        an ordinary `SearchResult` and the screen keeps one result list.
        """
        if self._search is None:
            raise EntitySearchUnavailable("Searching inside an entity needs the search service.")

        # Set last, so a caller passing filters cannot drop the one narrowing that a
        # search inside an entity cannot be without.
        narrowed = (filters or SearchFilters()).model_copy(update={"entity_id": entity_id})
        documents = self._search.search(query, mode=mode, filters=narrowed, top_k=top_k)

        facts = self._search.results_for_chunks(self._matching_facts(entity_id, query))
        if not facts:
            return documents

        # Facts first: they are the entity's own record, and a question asked inside
        # an entity is usually about that record. A chunk already returned as a
        # document hit is not repeated -- one row per chunk, whichever found it.
        seen = {result.chunk_id for result in facts}
        return facts + [result for result in documents if result.chunk_id not in seen]

    def _matching_facts(self, entity_id: str, query: str) -> list[tuple[str, str]]:
        """(chunk id, what the fact says) for every fact this query matches.

        The entity's states carry the chunk that evidenced them. A relation cites
        only the document that claimed it, so it resolves to that document's first
        chunk -- the nearest honest place to point a reader.
        """
        wanted = _tokens(query)
        picture = self._entities.entity_picture(entity_id) if wanted else None
        if picture is None:
            return []

        found: list[tuple[str, str]] = []
        for entry in picture.timeline:
            said = _describe_state(entry.state)
            if entry.state.source_chunk_id and _matches(said, wanted):
                found.append((entry.state.source_chunk_id, said))
        for connection in picture.connections:
            said = _describe_connection(connection)
            if not _matches(said, wanted):
                continue
            chunk = self._first_chunk(connection.source_document_id)
            if chunk is not None:
                found.append((chunk, said))
        return found

    def _first_chunk(self, document_id: str | None) -> str | None:
        if document_id is None:
            return None
        chunks = self._documents.get_chunks(document_id)
        return chunks[0].id if chunks else None

    def backfill(self, documents: Sequence[Document] | None = None) -> BackfillReport:
        """Process documents that have no entities yet.

        The catch-up path for a library imported before this stage existed. Cheap to
        re-run: a document already through the stage is skipped, so an interrupted
        backfill resumes by being started again rather than by remembering anything.

        "Through the stage" is recorded per document (`is_extracted`), not read off
        its mentions. It used to be "has any mentions", so a document that honestly
        names nobody went back through the model on every run, forever.
        """
        report = BackfillReport()
        for document in documents if documents is not None else self._documents.list_all():
            if self._entities.is_extracted(document.id):
                continue
            report.documents.append(self.extract(document))
        logger.info(
            "Backfill: %d document(s), %d mention(s), %d new entit(ies)",
            len(report.documents),
            report.mentions,
            report.entities_created,
        )
        return report


def _rejected(mention: Mention, rejected: set[tuple[str, str]]) -> bool:
    """Whether the mention names something a person deleted: its text, or the full
    name the model suggested for it."""
    names = [mention.text, str(mention.attributes.get(CANONICAL_HINT, ""))]
    return any((mention.entity_type, rejection_key(name)) in rejected for name in names if name)


def _swap(value: str, old: str, new: str) -> str:
    """The resolver names a freshly created entity by the id it minted; the store may
    already have that entity under a different id. Point the candidate at the stored
    one, or a review row would reference an entity nobody can open."""
    return new if value == old else value


def build_entity_stage(
    settings: Settings,
    documents: DocumentRepository,
    entities: EntityRepository,
    model: LanguageModel | None,
    search: SearchService | None = None,
) -> StageFunction | None:
    """The stage function, or None when this build cannot run it.

    Two separate reasons to get None, both ordinary configuration rather than a
    wiring bug: `ner.enabled = false`, and a machine with no language model. The
    pipeline then leaves the stage out instead of failing every document on it.
    """
    if model is None or not settings.ner.enabled:
        return None
    return build_entity_service(settings, documents, entities, model, search).stage


def build_entity_service(
    settings: Settings,
    documents: DocumentRepository,
    entities: EntityRepository,
    model: LanguageModel,
    search: SearchService | None = None,
) -> EntityService:
    return EntityService(
        documents=documents,
        entities=entities,
        extractor=LlmEntityExtractor(model, llm=settings.llm, ner=settings.ner),
        match_threshold=settings.ner.match_threshold,
        candidate_threshold=settings.ner.candidate_threshold,
        search=search,
    )


#: A fact the entity itself records scores above any text match. Asked inside an
#: entity, "what was their role" is answered by the record, not by a page that
#: happens to use the word.
FACT_SCORE = 1.0


def _tokens(text: str) -> set[str]:
    """The query as comparable words: folded the way the search index folds, so an
    Arabic name typed with a different hamza still matches a recorded fact."""
    return {fold_for_search(word.casefold()) for word in re.findall(r"\w+", text, re.UNICODE)}


def _matches(said: str, wanted: set[str]) -> bool:
    """Every word of the query appears in the fact. All of them, not any: "signatory
    2019" should not answer with a signatory from 2024."""
    return wanted <= _tokens(said)


def _describe_state(state: EntityState) -> str:
    """One recorded version of the entity, in words a person can read and a query can
    match -- including the years it was true, because "in 2024" is half the question."""
    parts = [f"{key}: {value}" for key, value in state.attributes.items()]
    parts.append(_years(state.valid_from, state.valid_to))
    return ", ".join(part for part in parts if part)


def _describe_connection(connection: ConnectedEntity) -> str:
    direction = "to" if connection.direction == "out" else "from"
    said = f"{connection.relation_type.replace('_', ' ')} {direction} {connection.canonical_name}"
    years = _years(connection.valid_from, connection.valid_to)
    return f"{said}, {years}" if years else said


def _years(valid_from: datetime | None, valid_to: datetime | None) -> str:
    """Every year the fact covered, so a query naming one of them matches.

    Spelled out rather than given as a range because the match is word-by-word: a
    fact true from 2019 to 2021 has to answer "2020", which "2019-2021" would not.
    An open-ended fact runs to this year, not forever.
    """
    if valid_from is None:
        return ""
    last = (valid_to or datetime.now(UTC)).year
    return " ".join(str(year) for year in range(valid_from.year, last + 1))
