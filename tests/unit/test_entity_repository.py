"""SqliteEntityRepository (OA-24): where entities actually live, per ADR-0002."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DuplicateCandidate,
    DuplicateVerdict,
    Entity,
    FileType,
    Mention,
)
from offline_analyzer.core.ports import EntityRepository
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository


@pytest.fixture
def store(settings: Settings) -> SqliteEntityRepository:
    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    for n in (1, 2):
        document = Document(
            id=f"doc-{n}",
            path=Path(f"/in/{n}.txt"),
            sha256=f"sha-{n}",
            file_type=FileType.TEXT,
            size_bytes=10,
            modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        )
        documents.save_document(
            document,
            chunks=[
                Chunk(
                    id=f"chunk-{n}",
                    document_id=document.id,
                    index=0,
                    text="text",
                    page_start=1,
                    page_end=1,
                    token_count=2,
                )
            ],
        )
    return SqliteEntityRepository(container.database)


def mention(entity_text: str, *, document: str = "doc-1", start: int | None = 0) -> Mention:
    return Mention(
        text=entity_text,
        entity_type="PERSON",
        document_id=document,
        chunk_id=f"chunk-{document[-1]}",
        char_start=start,
        char_end=None if start is None else start + len(entity_text),
        confidence=0.9,
    )


def test_it_satisfies_the_port(store: SqliteEntityRepository) -> None:
    port: EntityRepository = store

    assert port is store


# --- entities and aliases -------------------------------------------------------


def test_an_entity_round_trips_with_its_aliases(store: SqliteEntityRepository) -> None:
    store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed", aliases=["A."]))

    [stored] = store.list_entities()

    assert stored.canonical_name == "Ahmed"
    assert stored.aliases == ["A."]


def test_the_same_name_twice_is_one_entity(store: SqliteEntityRepository) -> None:
    """`UNIQUE (entity_type, canonical_name)` is the resolver's rule made
    enforceable, so a racing second writer gets the winner's id rather than an error."""
    first = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))
    second = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))

    assert first.id == second.id
    assert len(store.list_entities()) == 1


def test_the_same_name_under_two_types_is_two_entities(store: SqliteEntityRepository) -> None:
    store.upsert_entity(Entity(entity_type="LOCATION", canonical_name="Dubai"))
    store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Dubai"))

    assert len(store.list_entities()) == 2
    assert len(store.list_entities("LOCATION")) == 1


def test_aliases_can_be_added_later_and_do_not_duplicate(store: SqliteEntityRepository) -> None:
    entity = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))

    store.add_aliases(entity.id, ["Dr. Ahmed", "Dr. Ahmed"])
    store.add_aliases(entity.id, ["Dr. Ahmed"])

    [stored] = store.list_entities()
    assert stored.aliases == ["Dr. Ahmed"]


# --- name search ----------------------------------------------------------------


def test_an_entity_is_found_by_its_canonical_name(store: SqliteEntityRepository) -> None:
    store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masri"))

    assert [e.canonical_name for e in store.find_entities("Ahmed")] == ["Ahmed Al-Masri"]


def test_an_entity_is_found_by_an_alias(store: SqliteEntityRepository) -> None:
    store.upsert_entity(
        Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masri", aliases=["Abu Omar"])
    )

    assert [e.canonical_name for e in store.find_entities("Abu Omar")] == ["Ahmed Al-Masri"]


def test_arabic_harakat_do_not_stop_a_name_being_found(store: SqliteEntityRepository) -> None:
    """The remove_diacritics 2 tokenizer on entity_names_fts, doing its job."""
    store.upsert_entity(Entity(entity_type="PERSON", canonical_name="أحمد المصري"))

    assert store.find_entities("أَحْمَد") != []


def test_search_can_be_narrowed_to_a_type(store: SqliteEntityRepository) -> None:
    store.upsert_entity(Entity(entity_type="LOCATION", canonical_name="Dubai"))
    store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Dubai"))

    assert [e.entity_type for e in store.find_entities("Dubai", "LOCATION")] == ["LOCATION"]


def test_an_empty_search_finds_nothing_rather_than_everything(
    store: SqliteEntityRepository,
) -> None:
    store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))

    assert store.find_entities("   ") == []


def test_a_name_with_fts_syntax_in_it_is_searched_for_not_parsed(
    store: SqliteEntityRepository,
) -> None:
    store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Smith AND Sons"))

    assert [e.canonical_name for e in store.find_entities("Smith AND Sons")] == ["Smith AND Sons"]


# --- mentions -------------------------------------------------------------------


def test_mentions_are_counted_per_entity_and_per_document(store: SqliteEntityRepository) -> None:
    entity = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))

    store.record_mentions(
        [mention("Ahmed", document="doc-1", start=0), mention("Ahmed", document="doc-1", start=20)],
        [entity.id, entity.id],
    )
    store.record_mentions([mention("Ahmed", document="doc-2")], [entity.id])

    assert store.mention_counts(entity.id) == (3, 2)


def test_re_running_a_document_replaces_rather_than_doubles(
    store: SqliteEntityRepository,
) -> None:
    entity = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))
    store.record_mentions([mention("Ahmed")], [entity.id])

    store.clear_document("doc-1")
    store.record_mentions([mention("Ahmed")], [entity.id])

    assert store.mention_counts(entity.id) == (1, 1)


def test_clearing_one_document_leaves_the_entity_and_other_documents(
    store: SqliteEntityRepository,
) -> None:
    entity = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))
    store.record_mentions([mention("Ahmed", document="doc-1")], [entity.id])
    store.record_mentions([mention("Ahmed", document="doc-2")], [entity.id])

    store.clear_document("doc-1")

    assert store.mention_counts(entity.id) == (1, 1)
    assert len(store.list_entities()) == 1


def test_document_has_mentions_is_what_makes_a_catch_up_restartable(
    store: SqliteEntityRepository,
) -> None:
    entity = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed"))

    assert store.document_has_mentions("doc-1") is False
    store.record_mentions([mention("Ahmed")], [entity.id])
    assert store.document_has_mentions("doc-1") is True


# --- the duplicate queue --------------------------------------------------------


def pair(store: SqliteEntityRepository) -> tuple[str, str]:
    a = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Mohammed Ali"))
    b = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Mohamed Ali"))
    return a.id, b.id


def test_a_candidate_pair_is_queued_and_read_back(store: SqliteEntityRepository) -> None:
    a, b = pair(store)

    queued = store.record_duplicates(
        [DuplicateCandidate(entity_id=a, other_id=b, score=0.9, reason="close")]
    )

    assert queued == 1
    [candidate] = store.list_duplicates()
    assert {candidate.entity_id, candidate.other_id} == {a, b}
    assert candidate.verdict is DuplicateVerdict.PENDING


def test_the_same_pair_in_either_order_is_queued_once(store: SqliteEntityRepository) -> None:
    a, b = pair(store)

    store.record_duplicates([DuplicateCandidate(entity_id=a, other_id=b, score=0.9, reason="x")])
    again = store.record_duplicates(
        [DuplicateCandidate(entity_id=b, other_id=a, score=0.9, reason="x")]
    )

    assert again == 0
    assert len(store.list_duplicates()) == 1


def test_a_pair_someone_kept_separate_is_never_offered_again(
    store: SqliteEntityRepository,
) -> None:
    """The reason this table exists rather than a recomputed list: a catch-up run
    next week must not undo somebody's judgement."""
    a, b = pair(store)
    store.record_duplicates([DuplicateCandidate(entity_id=a, other_id=b, score=0.9, reason="x")])
    [candidate] = store.list_duplicates()
    store.set_duplicate_verdict(candidate.id, DuplicateVerdict.SEPARATE)

    requeued = store.record_duplicates(
        [DuplicateCandidate(entity_id=a, other_id=b, score=0.9, reason="x")]
    )

    assert requeued == 0
    assert store.list_duplicates() == []
    assert len(store.list_duplicates(DuplicateVerdict.SEPARATE)) == 1


def test_deleting_an_entity_takes_its_candidate_rows_with_it(
    store: SqliteEntityRepository, settings: Settings
) -> None:
    a, b = pair(store)
    store.record_duplicates([DuplicateCandidate(entity_id=a, other_id=b, score=0.9, reason="x")])

    with store._database.connection as connection:
        connection.execute("DELETE FROM entities WHERE id = ?", (a,))

    assert store.list_duplicates() == []


# --- a person's corrections (answers.md #2) ------------------------------------------------------


def test_a_rename_keeps_the_old_name_as_another_spelling(store: SqliteEntityRepository) -> None:
    entity = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="A. Masri"))

    renamed = store.update_entity(entity.id, name="Ahmed Al-Masri")

    assert renamed.canonical_name == "Ahmed Al-Masri"
    assert "A. Masri" in renamed.aliases
    assert [e.id for e in store.find_entities("A. Masri")] == [entity.id]  # still leads here


def test_the_type_can_be_changed(store: SqliteEntityRepository) -> None:
    entity = store.upsert_entity(Entity(entity_type="DATE", canonical_name="4500 USD"))

    changed = store.update_entity(entity.id, entity_type="MONEY")

    assert changed.entity_type == "MONEY"
    assert store.list_entities("DATE") == []


def test_a_name_another_entity_has_is_refused(store: SqliteEntityRepository) -> None:
    store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masri"))
    other = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="A. Masri"))

    with pytest.raises(ValueError, match="Merge"):
        store.update_entity(other.id, name="Ahmed Al-Masri")


def test_deleting_removes_its_mentions_and_remembers_every_name(
    store: SqliteEntityRepository,
) -> None:
    entity = store.upsert_entity(
        Entity(entity_type="DATE", canonical_name="4500 USD", aliases=["USD 4,500"])
    )
    store.record_mentions([mention("4500 USD")], [entity.id])

    removed = store.delete_entity(entity.id)

    assert removed == 1
    assert store.list_entities() == []
    assert store.mention_counts(entity.id) == (0, 0)
    assert store.rejected_names() == {("DATE", "4500 usd"), ("DATE", "usd 4,500")}


def test_deleting_takes_what_was_merged_into_it(store: SqliteEntityRepository) -> None:
    keep = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masri"))
    gone = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="A. Masri"))
    store.merge_entities(keep.id, gone.id)

    store.delete_entity(keep.id)

    # Not back as an entity of its own once its keeper is gone.
    assert store.list_entities() == []
    assert ("PERSON", "a. masri") in store.rejected_names()
