"""History, connections and reversible merging in SQLite (OA-25).

The ticket's "Done when", against the store ADR-0002 makes the system of record:
three documents from 2023, 2024 and 2025 give one entity three states with only the
latest open; the picture lists every document that mentions it and its connections;
merging two entities keeps every mention.

`tests/integration/test_neo4j_graph.py` asserts the same behaviour of the Neo4j
projection, and needs a server. These need nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    Entity,
    EntityRelation,
    EntityState,
    FileType,
    Mention,
)
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository

YEARS = (2023, 2024, 2025)


@pytest.fixture
def store(settings: Settings) -> SqliteEntityRepository:
    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    for n, year in enumerate(YEARS, start=1):
        document = Document(
            id=f"doc-{year}",
            path=Path(f"/in/contract-{year}.pdf"),
            sha256=f"sha-{year}",
            file_type=FileType.PDF,
            size_bytes=1000,
            modified_at=datetime(year, 6, 1, tzinfo=UTC),
            title=f"Contract {year}",
        )
        documents.save_document(
            document,
            chunks=[
                Chunk(
                    id=f"chunk-{year}",
                    document_id=document.id,
                    index=0,
                    text=f"Ahmed Al-Masri, {year}.",
                    page_start=n,
                    page_end=n,
                    token_count=8,
                )
            ],
        )
    return SqliteEntityRepository(container.database)


def mention(year: int, page: int) -> Mention:
    return Mention(
        text="Ahmed Al-Masri",
        entity_type="PERSON",
        document_id=f"doc-{year}",
        chunk_id=f"chunk-{year}",
        page=page,
        char_start=0,
        char_end=14,
        confidence=0.95,
    )


@pytest.fixture
def ahmed(store: SqliteEntityRepository) -> Entity:
    """One person in three documents, whose role changed each year."""
    person = store.upsert_entity(
        Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masri", aliases=["A. Al-Masri"])
    )
    for n, year in enumerate(YEARS, start=1):
        store.record_mentions([mention(year, n)], [person.id])
        store.record_state(
            EntityState(
                entity_id=person.id,
                attributes={"role": f"role-{year}"},
                valid_from=datetime(year, 6, 1, tzinfo=UTC),
                source_document_id=f"doc-{year}",
                source_chunk_id=f"chunk-{year}",
            )
        )
    return person


# --- history --------------------------------------------------------------------


def test_three_documents_give_three_states_with_only_the_latest_open(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    history = store.entity_history(ahmed.id)

    assert [s.valid_from.year for s in history if s.valid_from] == list(YEARS)
    assert [s.valid_to is None for s in history] == [False, False, True]
    # Each closed state ends exactly where the next begins: no gap, no overlap.
    assert history[0].valid_to == history[1].valid_from
    assert history[1].valid_to == history[2].valid_from


def test_the_version_chain_points_backwards_through_supersedes(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    """`supersedes_id` is the SQL form of the Cypher `:NEXT` chain, reversed: the
    new row knows what it replaced."""
    history = store.entity_history(ahmed.id)
    rows = {
        r["id"]: r["supersedes_id"]
        for r in store._database.connection.execute("SELECT id, supersedes_id FROM entity_states")
    }

    assert rows[history[0].id] is None
    assert rows[history[1].id] == history[0].id
    assert rows[history[2].id] == history[1].id


def test_state_at_answers_what_was_believed_then(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    assert store.state_at(ahmed.id, datetime(2024, 9, 1, tzinfo=UTC)) is not None
    assert store.state_at(ahmed.id, datetime(2024, 9, 1, tzinfo=UTC)).attributes == {
        "role": "role-2024"
    }
    assert store.state_at(ahmed.id, datetime(2030, 1, 1, tzinfo=UTC)).attributes == {
        "role": "role-2025"
    }
    assert store.state_at(ahmed.id, datetime(2000, 1, 1, tzinfo=UTC)) is None


def test_the_boundary_day_belongs_to_the_newer_state(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    """Half-open [valid_from, valid_to): the day one state closes is the first day
    of the next, not a day that belongs to both."""
    on_the_day = store.state_at(ahmed.id, datetime(2024, 6, 1, tzinfo=UTC))

    assert on_the_day is not None and on_the_day.attributes == {"role": "role-2024"}


def test_an_entity_with_no_states_has_an_empty_history(
    store: SqliteEntityRepository,
) -> None:
    lonely = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Nobody"))

    assert store.entity_history(lonely.id) == []


# --- the picture ----------------------------------------------------------------


def test_the_picture_lists_every_document_that_mentions_it(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    picture = store.entity_picture(ahmed.id)

    assert picture is not None
    assert [d.document_id for d in picture.documents] == ["doc-2023", "doc-2024", "doc-2025"]
    assert [d.title for d in picture.documents] == [
        "Contract 2023",
        "Contract 2024",
        "Contract 2025",
    ]
    assert [d.pages for d in picture.documents] == [[1], [2], [3]]
    assert picture.document_count == 3


def test_the_timeline_carries_its_source_document_and_page(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    picture = store.entity_picture(ahmed.id)

    assert picture is not None
    assert [entry.page for entry in picture.timeline] == [1, 2, 3]
    assert [entry.document_title for entry in picture.timeline] == [
        "Contract 2023",
        "Contract 2024",
        "Contract 2025",
    ]
    assert picture.current is not None
    assert picture.current.state.attributes == {"role": "role-2025"}


def test_the_picture_lists_connections_and_what_they_are(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    acme = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Acme Holdings"))
    store.record_relation(
        EntityRelation(
            source_entity_id=ahmed.id,
            target_entity_id=acme.id,
            relation_type="SIGNATORY_OF",
            valid_from=datetime(2024, 6, 1, tzinfo=UTC),
            source_document_id="doc-2024",
            confidence=0.9,
        )
    )

    picture = store.entity_picture(ahmed.id)
    other = store.entity_picture(acme.id)

    assert picture is not None and other is not None
    [connection] = picture.connections
    assert connection.canonical_name == "Acme Holdings"
    assert connection.relation_type == "SIGNATORY_OF"
    assert connection.direction == "out"
    # One edge read from two ends.
    assert other.connections[0].direction == "in"
    assert other.connections[0].canonical_name == "Ahmed Al-Masri"


def test_related_at_answers_how_it_stood_on_a_given_day(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    old = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Globex"))
    new = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Acme"))
    store.record_relation(
        EntityRelation(
            source_entity_id=ahmed.id,
            target_entity_id=old.id,
            relation_type="EMPLOYED_BY",
            valid_from=datetime(2023, 1, 1, tzinfo=UTC),
            valid_to=datetime(2024, 1, 1, tzinfo=UTC),
            source_document_id="doc-2023",
        )
    )
    store.record_relation(
        EntityRelation(
            source_entity_id=ahmed.id,
            target_entity_id=new.id,
            relation_type="EMPLOYED_BY",
            valid_from=datetime(2024, 1, 1, tzinfo=UTC),
            source_document_id="doc-2024",
        )
    )

    in_2023 = store.related_at(ahmed.id, datetime(2023, 6, 1, tzinfo=UTC))
    in_2025 = store.related_at(ahmed.id, datetime(2025, 6, 1, tzinfo=UTC))

    assert [c.canonical_name for c in in_2023] == ["Globex"]
    assert [c.canonical_name for c in in_2025] == ["Acme"]


def test_the_same_claim_from_one_document_twice_is_one_connection(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    acme = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Acme"))
    relation = EntityRelation(
        source_entity_id=ahmed.id,
        target_entity_id=acme.id,
        relation_type="SIGNATORY_OF",
        valid_from=datetime(2024, 6, 1, tzinfo=UTC),
        source_document_id="doc-2024",
    )

    store.record_relation(relation)
    store.record_relation(relation)

    picture = store.entity_picture(ahmed.id)
    assert picture is not None and len(picture.connections) == 1


def test_an_unknown_entity_has_no_picture(store: SqliteEntityRepository) -> None:
    assert store.entity_picture("nobody") is None


# --- merging --------------------------------------------------------------------


@pytest.fixture
def duplicate(store: SqliteEntityRepository, ahmed: Entity) -> Entity:
    """The same person under a second spelling, as the duplicate queue would offer
    them: their own mention, state and connection."""
    other = store.upsert_entity(
        Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masry", aliases=["A. Masry"])
    )
    store.record_mentions(
        [
            Mention(
                text="Ahmed Al-Masry",
                entity_type="PERSON",
                document_id="doc-2023",
                chunk_id="chunk-2023",
                page=1,
                char_start=50,
                char_end=64,
            )
        ],
        [other.id],
    )
    store.record_state(
        EntityState(
            entity_id=other.id,
            attributes={"role": "role-other"},
            valid_from=datetime(2022, 6, 1, tzinfo=UTC),
            source_document_id="doc-2023",
            source_chunk_id="chunk-2023",
        )
    )
    return other


def test_merging_two_entities_keeps_every_mention(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    before = store.mention_counts(ahmed.id)[0] + store.mention_counts(duplicate.id)[0]

    receipt = store.merge_entities(ahmed.id, duplicate.id)

    assert receipt.mentions_moved == 1
    assert store.mention_counts(ahmed.id)[0] == before == 4
    assert store.mention_counts(duplicate.id)[0] == 0


def test_merging_moves_aliases_and_states(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    store.merge_entities(ahmed.id, duplicate.id)

    picture = store.entity_picture(ahmed.id)
    assert picture is not None
    assert "Ahmed Al-Masry" in picture.entity.aliases
    assert "A. Masry" in picture.entity.aliases
    assert len(picture.timeline) == 4


def test_a_merged_entity_stops_seeding_the_resolver(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """Otherwise the next document resolves a name straight back onto the duplicate
    somebody just got rid of."""
    store.merge_entities(ahmed.id, duplicate.id)

    assert [e.canonical_name for e in store.list_entities()] == ["Ahmed Al-Masri"]


def test_searching_a_merged_name_leads_to_where_it_went(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """The name still finds the person: the merge moved it into the keeper's
    aliases, which is what keeping aliases is for."""
    store.merge_entities(ahmed.id, duplicate.id)

    found = store.find_entities("Ahmed Al-Masry")

    assert [e.id for e in found] == [ahmed.id]


def test_a_merge_can_be_undone(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """The ticket's "reversible"."""
    store.merge_entities(ahmed.id, duplicate.id)

    store.unmerge_entities(duplicate.id)

    assert store.mention_counts(ahmed.id)[0] == 3
    assert store.mention_counts(duplicate.id)[0] == 1
    assert len(store.entity_history(duplicate.id)) == 1
    kept = store.entity_picture(ahmed.id)
    assert kept is not None and "Ahmed Al-Masry" not in kept.entity.aliases
    assert {e.canonical_name for e in store.list_entities()} == {
        "Ahmed Al-Masri",
        "Ahmed Al-Masry",
    }


def test_merging_moves_connections_in_both_directions(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    acme = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Acme"))
    store.record_relation(
        EntityRelation(
            source_entity_id=duplicate.id,
            target_entity_id=acme.id,
            relation_type="SIGNATORY_OF",
            source_document_id="doc-2023",
        )
    )
    store.record_relation(
        EntityRelation(
            source_entity_id=acme.id,
            target_entity_id=duplicate.id,
            relation_type="EMPLOYS",
            source_document_id="doc-2023",
        )
    )

    receipt = store.merge_entities(ahmed.id, duplicate.id)

    assert receipt.relations_moved == 2
    picture = store.entity_picture(ahmed.id)
    assert picture is not None
    assert {c.direction for c in picture.connections} == {"out", "in"}


def test_a_connection_between_the_two_is_hidden_not_made_a_self_loop(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """They are one entity now, and entity_relations has a CHECK forbidding a row
    from pointing at itself. The row stays with the hidden entity rather than being
    deleted, so an unmerge brings it back."""
    store.record_relation(
        EntityRelation(
            source_entity_id=ahmed.id,
            target_entity_id=duplicate.id,
            relation_type="SAME_AS",
            source_document_id="doc-2023",
        )
    )

    store.merge_entities(ahmed.id, duplicate.id)

    picture = store.entity_picture(ahmed.id)
    assert picture is not None and picture.connections == []
    store.unmerge_entities(duplicate.id)
    picture = store.entity_picture(ahmed.id)
    assert picture is not None
    assert [c.relation_type for c in picture.connections] == ["SAME_AS"]


def test_a_name_the_keeper_already_has_is_not_moved(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    """Otherwise an unmerge would take one of the keeper's own names away with it."""
    other = store.upsert_entity(
        Entity(entity_type="PERSON", canonical_name="A. Al-Masri", aliases=[])
    )

    receipt = store.merge_entities(ahmed.id, other.id)

    assert receipt.aliases_moved == []
    store.unmerge_entities(other.id)
    kept = store.entity_picture(ahmed.id)
    assert kept is not None and "A. Al-Masri" in kept.entity.aliases


def test_an_entity_cannot_be_merged_into_itself(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    with pytest.raises(ValueError, match="itself"):
        store.merge_entities(ahmed.id, ahmed.id)


def test_merging_an_unknown_pair_is_refused(store: SqliteEntityRepository, ahmed: Entity) -> None:
    with pytest.raises(ValueError, match="No such entity pair"):
        store.merge_entities(ahmed.id, "nobody")


def test_unmerging_something_never_merged_is_refused(
    store: SqliteEntityRepository, ahmed: Entity
) -> None:
    with pytest.raises(ValueError, match="not the result of a merge"):
        store.unmerge_entities(ahmed.id)


def signatory(store: SqliteEntityRepository, entity_id: str, acme_id: str) -> None:
    store.record_relation(
        EntityRelation(
            source_entity_id=entity_id,
            target_entity_id=acme_id,
            relation_type="SIGNATORY_OF",
            valid_from=datetime(2023, 1, 1, tzinfo=UTC),
            source_document_id="doc-2023",
        )
    )


def test_two_duplicates_making_the_same_claim_can_be_merged(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """The pairs the duplicate queue offers are exactly the ones that share claims.
    Moving the duplicate's copy onto the keeper broke the UNIQUE on entity_relations
    and rolled the whole merge back, so the pair could never be merged."""
    acme = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Acme"))
    signatory(store, ahmed.id, acme.id)
    signatory(store, duplicate.id, acme.id)

    receipt = store.merge_entities(ahmed.id, duplicate.id)

    assert receipt.relations_moved == 0  # the keeper already says it
    picture = store.entity_picture(ahmed.id)
    assert picture is not None and len(picture.connections) == 1
    store.unmerge_entities(duplicate.id)
    back = store.entity_picture(duplicate.id)
    assert back is not None and [c.canonical_name for c in back.connections] == ["Acme"]


def third(store: SqliteEntityRepository) -> Entity:
    """A third spelling, with one mention of its own."""
    other = store.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmad Masri"))
    store.record_mentions(
        [
            Mention(
                text="Ahmad Masri",
                entity_type="PERSON",
                document_id="doc-2024",
                chunk_id="chunk-2024",
                page=2,
                char_start=90,
                char_end=101,
            )
        ],
        [other.id],
    )
    return other


def test_a_chain_of_merges_unwinds_from_the_first(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """Merge M into K, then K into J. The second merge used to re-stamp M's rows as
    K's, so unmerging M found nothing to give back."""
    m = third(store)
    store.merge_entities(duplicate.id, m.id)
    store.merge_entities(ahmed.id, duplicate.id)
    assert store.mention_counts(ahmed.id)[0] == 5

    receipt = store.unmerge_entities(m.id)

    assert receipt.mentions_moved == 1
    assert store.mention_counts(m.id)[0] == 1
    assert store.mention_counts(ahmed.id)[0] == 4
    store.unmerge_entities(duplicate.id)
    assert [store.mention_counts(e.id)[0] for e in (ahmed, duplicate, m)] == [3, 1, 1]


def test_a_chain_of_merges_unwinds_from_the_last(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """Unmerging K first takes M's rows back to K -- M is still merged into K -- and
    leaves M's own unmerge able to take them the rest of the way."""
    m = third(store)
    store.merge_entities(duplicate.id, m.id)
    store.merge_entities(ahmed.id, duplicate.id)

    store.unmerge_entities(duplicate.id)
    assert store.mention_counts(duplicate.id)[0] == 2  # its own and M's
    store.unmerge_entities(m.id)

    assert [store.mention_counts(e.id)[0] for e in (ahmed, duplicate, m)] == [3, 1, 1]
    assert {e.canonical_name for e in store.list_entities()} == {
        "Ahmed Al-Masri",
        "Ahmed Al-Masry",
        "Ahmad Masri",
    }


def test_an_entity_already_merged_away_cannot_be_merged_again(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    """Its rows would land on, or come from, an entity no list shows."""
    m = third(store)
    store.merge_entities(ahmed.id, duplicate.id)

    with pytest.raises(ValueError, match="already merged"):
        store.merge_entities(duplicate.id, m.id)
    assert store.current_id(duplicate.id) == ahmed.id


# --- from a document's side -------------------------------------------------------


def test_a_document_lists_who_it_mentions(store: SqliteEntityRepository, ahmed: Entity) -> None:
    [found] = store.entities_in_document("doc-2024")

    assert found.entity.id == ahmed.id
    assert found.entity.aliases == ["A. Al-Masri"]
    assert (found.mentions, found.pages) == (1, [2])


def test_a_document_with_no_mentions_lists_nobody(store: SqliteEntityRepository) -> None:
    assert store.entities_in_document("doc-2025") == []


def test_merged_entities_are_listed_once_under_the_one_kept(
    store: SqliteEntityRepository, ahmed: Entity, duplicate: Entity
) -> None:
    assert {e.entity.id for e in store.entities_in_document("doc-2023")} == {ahmed.id, duplicate.id}

    store.merge_entities(ahmed.id, duplicate.id)

    [found] = store.entities_in_document("doc-2023")
    assert found.entity.id == ahmed.id
    assert found.mentions == 2
