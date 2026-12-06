"""EntityService (OA-24): the entities stage, end to end against a real database.

Covers the ticket's two remaining "Done when" clauses: every document produces
entities, and a catch-up run picks up documents imported before the stage existed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import LlmSection, NerSection, Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DuplicateCandidate,
    DuplicateVerdict,
    Entity,
    FileType,
)
from offline_analyzer.nlp.ner.llm_ner import LlmEntityExtractor
from offline_analyzer.services.entity_service import EntityService
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository
from tests.fakes import ScriptedModel

AHMED = ScriptedModel.entities(
    {"text": "Ahmed Al-Masri", "type": "PERSON", "confidence": 0.95},
    {"text": "Acme Holdings", "type": "ORGANIZATION", "confidence": 0.9},
)
ARABIC = ScriptedModel.entities({"text": "أحمد المصري", "type": "PERSON", "confidence": 0.93})
NOTHING = ScriptedModel.entities()


@pytest.fixture
def documents(settings: Settings) -> SqliteDocumentRepository:
    return SqliteDocumentRepository(build_container(settings).database)


@pytest.fixture
def store(settings: Settings, documents: SqliteDocumentRepository) -> SqliteEntityRepository:
    return SqliteEntityRepository(build_container(settings).database)


def add(documents: SqliteDocumentRepository, name: str, *, chunks: int = 1) -> Document:
    document = Document(
        id=name,
        path=Path(f"/in/{name}.txt"),
        sha256=f"sha-{name}",
        file_type=FileType.TEXT,
        size_bytes=100,
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title=name,
    )
    documents.save_document(
        document,
        chunks=[
            Chunk(
                id=f"{name}-chunk-{n}",
                document_id=document.id,
                index=n,
                text="Ahmed Al-Masri signed for Acme Holdings.",
                page_start=n + 1,
                page_end=n + 1,
                token_count=8,
            )
            for n in range(chunks)
        ],
    )
    return document


def build(
    documents: SqliteDocumentRepository,
    store: SqliteEntityRepository,
    replies: list[str] | str = AHMED,
    **ner: object,
) -> EntityService:
    section = NerSection(entity_types=["PERSON", "ORGANIZATION", "LOCATION"], **ner)
    return EntityService(
        documents=documents,
        entities=store,
        extractor=LlmEntityExtractor(ScriptedModel(replies), llm=LlmSection(), ner=section),
        match_threshold=section.match_threshold,
        candidate_threshold=section.candidate_threshold,
    )


# --- one document ---------------------------------------------------------------


def test_a_document_produces_entities_and_mentions(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "lease")

    report = build(documents, store).extract(document)

    assert report.mentions == 2
    assert report.entities_created == 2
    assert {e.canonical_name for e in store.list_entities()} == {
        "Ahmed Al-Masri",
        "Acme Holdings",
    }


def test_every_chunk_is_read(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "long", chunks=3)

    report = build(documents, store).extract(document)

    assert report.mentions == 6  # two per chunk


def test_a_document_with_no_chunks_is_not_an_error(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "empty", chunks=0)

    report = build(documents, store).extract(document)

    assert report.mentions == 0
    assert store.list_entities() == []


def test_one_person_in_two_documents_is_one_entity(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    """The whole point of seeding the resolver from the library rather than the
    document: a question about a person spans documents nobody picked."""
    service = build(documents, store)

    service.extract(add(documents, "first"))
    service.extract(add(documents, "second"))

    people = [e for e in store.list_entities() if e.entity_type == "PERSON"]
    assert len(people) == 1
    assert store.mention_counts(people[0].id) == (2, 2)


def test_re_running_a_document_replaces_its_mentions(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "lease")
    service = build(documents, store)
    service.extract(document)

    service.extract(document)

    [person] = [e for e in store.list_entities() if e.entity_type == "PERSON"]
    assert store.mention_counts(person.id) == (1, 1)


def test_arabic_entities_reach_the_store(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "arabic")

    build(documents, store, ARABIC).extract(document)

    assert [e.canonical_name for e in store.list_entities()] == ["أحمد المصري"]


def test_a_broken_reply_costs_that_document_no_entities_and_no_crash(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "garbled")

    report = build(documents, store, "not json").extract(document)

    assert report.mentions == 0
    assert store.list_entities() == []


def test_the_stage_returns_nothing_and_raises_nothing(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "lease")

    assert build(documents, store).stage(document) is None


# --- duplicates -----------------------------------------------------------------


def test_a_near_miss_is_queued_for_review(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    service = build(
        documents,
        store,
        [AHMED, ScriptedModel.entities({"text": "Ahmed Al-Masry", "type": "PERSON"})],
        match_threshold=0.99,
        candidate_threshold=0.70,
    )

    service.extract(add(documents, "first"))
    report = service.extract(add(documents, "second"))

    assert report.duplicates_queued == 1
    [candidate] = store.list_duplicates()
    names = {e.id: e.canonical_name for e in store.list_entities()}
    assert {names[candidate.entity_id], names[candidate.other_id]} == {
        "Ahmed Al-Masri",
        "Ahmed Al-Masry",
    }


def test_a_queued_pair_points_at_entities_that_exist(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    """The resolver mints an id before the store has spoken; a candidate row naming
    the discarded id would reference an entity nobody can open."""
    service = build(
        documents,
        store,
        ScriptedModel.entities(
            {"text": "Ahmed Al-Masri", "type": "PERSON"},
            {"text": "Ahmed Al-Masry", "type": "PERSON"},
        ),
        match_threshold=0.99,
        candidate_threshold=0.70,
    )

    service.extract(add(documents, "lease"))

    known = {e.id for e in store.list_entities()}
    for candidate in store.list_duplicates():
        assert candidate.entity_id in known
        assert candidate.other_id in known


def queue_chain(store: SqliteEntityRepository) -> list[DuplicateCandidate]:
    """Pairs (a, b), (b, c) and (a, c), all pending, as the resolver would leave them."""
    for entity_id, name in (("a", "Ahmed Al-Masri"), ("b", "Ahmed Al-Masry"), ("c", "Ahmad Masri")):
        store.upsert_entity(Entity(id=entity_id, entity_type="PERSON", canonical_name=name))
    store.record_duplicates(
        [
            DuplicateCandidate(entity_id=first, other_id=second, score=0.8, reason="name")
            for first, second in (("a", "b"), ("b", "c"), ("a", "c"))
        ]
    )
    return sorted(store.list_duplicates(), key=lambda c: (c.entity_id, c.other_id))


def test_confirming_a_pair_follows_an_entity_that_was_merged_away(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    """With (a, b) and (b, c) pending, merging a+b hides b. Confirming b+c then folded
    c onto the hidden b, and c's names and mentions dropped out of every list."""
    ab, _, bc = queue_chain(store)
    service = build(documents, store)
    service.confirm_duplicate(ab.id, DuplicateVerdict.MERGED)

    receipt = service.confirm_duplicate(bc.id, DuplicateVerdict.MERGED)

    assert receipt is not None and (receipt.kept_id, receipt.merged_id) == ("a", "c")
    [only] = store.list_entities()
    assert only.id == "a"
    assert {"Ahmed Al-Masry", "Ahmad Masri"} <= set(only.aliases)


def test_confirming_a_pair_already_joined_by_other_merges_just_answers_it(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    ab, ac, bc = queue_chain(store)
    service = build(documents, store)
    service.confirm_duplicate(ab.id, DuplicateVerdict.MERGED)
    service.confirm_duplicate(bc.id, DuplicateVerdict.MERGED)

    assert service.confirm_duplicate(ac.id, DuplicateVerdict.MERGED) is None
    assert store.list_duplicates() == []


# --- the catch-up run -----------------------------------------------------------


def test_backfill_does_not_reread_a_document_that_names_nobody(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    """The done-marker was "has mentions", so a receipt that names nobody went back
    through the model on every backfill, forever."""
    add(documents, "receipt")
    model = ScriptedModel(NOTHING)
    section = NerSection(entity_types=["PERSON"])
    service = EntityService(
        documents=documents,
        entities=store,
        extractor=LlmEntityExtractor(model, llm=LlmSection(), ner=section),
        match_threshold=section.match_threshold,
        candidate_threshold=section.candidate_threshold,
    )

    first = service.backfill()
    second = service.backfill()

    assert [r.document_id for r in first.documents] == ["receipt"]
    assert second.documents == []
    assert len(model.prompts) == 1


def test_backfill_processes_documents_that_predate_the_stage(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    """The ticket's restartability clause: a library imported before this stage
    existed is caught up without re-importing anything."""
    for name in ("old-1", "old-2", "old-3"):
        add(documents, name)

    report = build(documents, store).backfill()

    assert len(report.documents) == 3
    assert report.mentions == 6
    assert {e.canonical_name for e in store.list_entities()} == {
        "Ahmed Al-Masri",
        "Acme Holdings",
    }


def test_backfill_skips_documents_that_already_have_entities(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    service = build(documents, store)
    done = add(documents, "done")
    service.extract(done)
    add(documents, "pending")

    report = service.backfill()

    assert [r.document_id for r in report.documents] == ["pending"]


def test_running_backfill_twice_does_nothing_the_second_time(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    """Cheap to re-run is the point: an interrupted catch-up resumes by being
    started again, not by remembering where it stopped."""
    add(documents, "a")
    add(documents, "b")
    service = build(documents, store)

    first = service.backfill()
    second = service.backfill()

    assert len(first.documents) == 2
    assert second.documents == []


def test_backfill_can_be_limited_to_a_slice(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    for name in ("a", "b", "c"):
        add(documents, name)
    service = build(documents, store)

    report = service.backfill(documents.list_all()[:2])

    assert len(report.documents) == 2
    assert service.backfill().documents != []  # the third is still waiting


def test_backfill_on_an_empty_library(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    report = build(documents, store).backfill()

    assert report.documents == [] and report.mentions == 0


# --- a deleted entity stays deleted (answers.md #2) ---------------------------------------------


def test_a_deleted_entity_is_not_found_again(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    document = add(documents, "lease")
    service = build(documents, store)
    service.extract(document)
    [person] = [e for e in store.list_entities() if e.entity_type == "PERSON"]

    store.delete_entity(person.id)
    report = service.extract(document)  # the same text, read again, as a backfill would

    assert {e.canonical_name for e in store.list_entities()} == {"Acme Holdings"}
    assert report.dropped == 1


def test_a_rejected_name_is_caught_whatever_its_case(
    documents: SqliteDocumentRepository, store: SqliteEntityRepository
) -> None:
    entity = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="AHMED AL-MASRI"))
    store.delete_entity(entity.id)

    build(documents, store).extract(add(documents, "lease"))

    assert [e.entity_type for e in store.list_entities()] == ["ORGANIZATION"]
