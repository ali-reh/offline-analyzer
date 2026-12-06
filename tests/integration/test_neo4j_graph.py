# ---------------------------------------------------------------------------
# COMMENTED OUT: Neo4j is not in use (OA-25 runs on SQLite, per ADR-0002).
# Kept rather than deleted because it was verified working against a real
# server (16/16 integration tests green) and backlog #16c may still want it.
# To bring it back: uncomment this file and the other blocks marked the same
# way in ports.py, bootstrap.py, entity_service.py and tests/fakes.py.
# ---------------------------------------------------------------------------

# """The entity graph against a real Neo4j (OA-25).

# This is the ticket's "Prove it": `pytest -m integration tests/integration/test_neo4j_graph.py`.

# It needs a server, and it **wipes the database it points at**, so it refuses to run
# unless `OA_NEO4J_TEST_URI` is set. Pointing that at a graph holding real entities
# would destroy them, and a test that can do that by default is a trap rather than a
# safeguard. To run one:

#     docker run --rm -d -p 7687:7687 -p 7474:7474 \
#         -e NEO4J_AUTH=neo4j/testpassword neo4j:5

#     OA_NEO4J_TEST_URI=bolt://localhost:7687 \
#     OA_NEO4J_TEST_PASSWORD=testpassword \
#     pytest -m integration tests/integration/test_neo4j_graph.py
# """

# from __future__ import annotations

# import os
# from collections.abc import Iterator
# from datetime import UTC, datetime
# from pathlib import Path

# import pytest

# from offline_analyzer.config.settings import GraphSection
# from offline_analyzer.core.models import (
#     Chunk,
#     Document,
#     Entity,
#     EntityRelation,
#     EntityState,
#     FileType,
#     Mention,
# )
# from offline_analyzer.storage.graph.entity_repository import Neo4jGraphStore
# from offline_analyzer.storage.graph.neo4j_client import Neo4jClient

# pytestmark = pytest.mark.integration

# YEARS = (2023, 2024, 2025)


# def _section() -> GraphSection:
#     uri = os.environ.get("OA_NEO4J_TEST_URI")
#     if not uri:
#         pytest.skip("Set OA_NEO4J_TEST_URI to run the graph tests (the database is wiped)")
#     return GraphSection(
#         enabled=True,
#         uri=uri,
#         user=os.environ.get("OA_NEO4J_TEST_USER", "neo4j"),
#         password=os.environ.get("OA_NEO4J_TEST_PASSWORD", "testpassword"),
#         database=os.environ.get("OA_NEO4J_TEST_DATABASE", "neo4j"),
#     )


# @pytest.fixture
# def store() -> Iterator[Neo4jGraphStore]:
#     client = Neo4jClient(_section())
#     health = client.health()
#     if not health.reachable:
#         pytest.skip(f"No Neo4j at the configured URI: {health.detail}")
#     client.execute("MATCH (n) DETACH DELETE n")
#     client.ensure_schema()
#     try:
#         yield Neo4jGraphStore(client)
#     finally:
#         client.execute("MATCH (n) DETACH DELETE n")
#         client.close()


# def document(year: int) -> Document:
#     return Document(
#         id=f"doc-{year}",
#         path=Path(f"/in/contract-{year}.pdf"),
#         sha256=f"sha-{year}",
#         file_type=FileType.PDF,
#         size_bytes=1000,
#         modified_at=datetime(year, 6, 1, tzinfo=UTC),
#         title=f"Contract {year}",
#         category="Contract",
#     )


# def chunk(year: int, page: int = 1) -> Chunk:
#     return Chunk(
#         id=f"chunk-{year}",
#         document_id=f"doc-{year}",
#         index=0,
#         text=f"Ahmed Al-Masri, {year}.",
#         page_start=page,
#         page_end=page,
#         token_count=8,
#     )


# def mention(year: int, page: int = 1) -> Mention:
#     return Mention(
#         text="Ahmed Al-Masri",
#         entity_type="PERSON",
#         document_id=f"doc-{year}",
#         chunk_id=f"chunk-{year}",
#         page=page,
#         char_start=0,
#         char_end=14,
#         confidence=0.95,
#     )


# @pytest.fixture
# def ahmed(store: Neo4jGraphStore) -> Entity:
#     """One person, seen in three documents, with a title that changed each year."""
#     person = store.upsert_entity(
#         Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masri", aliases=["A. Al-Masri"])
#     )
#     for n, year in enumerate(YEARS, start=1):
#         store.upsert_document(document(year))
#         store.upsert_chunk(chunk(year, page=n))
#         store.record_mention(person.id, mention(year, page=n))
#         store.record_state(
#             EntityState(
#                 entity_id=person.id,
#                 attributes={"role": f"role-{year}"},
#                 valid_from=datetime(year, 6, 1, tzinfo=UTC),
#                 source_document_id=f"doc-{year}",
#                 source_chunk_id=f"chunk-{year}",
#             )
#         )
#     return person


# # --- the ticket's "Done when" ---------------------------------------------------


# def test_three_documents_give_three_states_with_only_the_latest_open(
#     store: Neo4jGraphStore, ahmed: Entity
# ) -> None:
#     history = store.entity_history(ahmed.id)

#     assert [state.valid_from.year for state in history if state.valid_from] == list(YEARS)
#     assert [state.valid_to is None for state in history] == [False, False, True]
#     # Each closed state ends exactly where the next begins: no gap, no overlap.
#     assert history[0].valid_to == history[1].valid_from
#     assert history[1].valid_to == history[2].valid_from


# def test_the_version_chain_is_linked_oldest_to_newest(
#     store: Neo4jGraphStore, ahmed: Entity
# ) -> None:
#     rows = store._client.execute(
#         """
#         MATCH (:Entity {id: $id})-[:HAS_STATE]->(s:EntityState)-[:NEXT]->(n:EntityState)
#         RETURN s.valid_from AS from_, n.valid_from AS to_
#         ORDER BY s.valid_from
#         """,
#         {"id": ahmed.id},
#     )

#     assert [(r["from_"][:4], r["to_"][:4]) for r in rows] == [("2023", "2024"), ("2024", "2025")]


# def test_the_picture_lists_every_document_that_mentions_it(
#     store: Neo4jGraphStore, ahmed: Entity
# ) -> None:
#     picture = store.entity_picture(ahmed.id)

#     assert picture is not None
#     assert [d.document_id for d in picture.documents] == ["doc-2023", "doc-2024", "doc-2025"]
#     assert [d.title for d in picture.documents] == [
#         "Contract 2023",
#         "Contract 2024",
#         "Contract 2025",
#     ]
#     assert [d.pages for d in picture.documents] == [[1], [2], [3]]
#     assert picture.document_count == 3


# def test_the_timeline_carries_its_source_document_and_page(
#     store: Neo4jGraphStore, ahmed: Entity
# ) -> None:
#     picture = store.entity_picture(ahmed.id)

#     assert picture is not None
#     assert [entry.page for entry in picture.timeline] == [1, 2, 3]
#     assert [entry.state.source_document_id for entry in picture.timeline] == [
#         "doc-2023",
#         "doc-2024",
#         "doc-2025",
#     ]
#     assert picture.current is not None
#     assert picture.current.state.attributes == {"role": "role-2025"}


# def test_the_picture_lists_connections_and_what_they_are(
#     store: Neo4jGraphStore, ahmed: Entity
# ) -> None:
#     acme = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Acme Holdings"))
#     store.record_relation(
#         EntityRelation(
#             source_entity_id=ahmed.id,
#             target_entity_id=acme.id,
#             relation_type="SIGNATORY_OF",
#             valid_from=datetime(2024, 6, 1, tzinfo=UTC),
#             source_document_id="doc-2024",
#             confidence=0.9,
#         )
#     )

#     picture = store.entity_picture(ahmed.id)

#     assert picture is not None
#     [connection] = picture.connections
#     assert connection.canonical_name == "Acme Holdings"
#     assert connection.relation_type == "SIGNATORY_OF"
#     assert connection.direction == "out"
#     # The same edge is visible from the other end, as the other side of the story.
#     other = store.entity_picture(acme.id)
#     assert other is not None and other.connections[0].direction == "in"


# def test_related_at_answers_how_it_stood_on_a_given_day(
#     store: Neo4jGraphStore, ahmed: Entity
# ) -> None:
#     old = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Globex"))
#     new = store.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Acme Holdings"))
#     store.record_relation(
#         EntityRelation(
#             source_entity_id=ahmed.id,
#             target_entity_id=old.id,
#             relation_type="EMPLOYED_BY",
#             valid_from=datetime(2023, 1, 1, tzinfo=UTC),
#             valid_to=datetime(2024, 1, 1, tzinfo=UTC),
#             source_document_id="doc-2023",
#         )
#     )
#     store.record_relation(
#         EntityRelation(
#             source_entity_id=ahmed.id,
#             target_entity_id=new.id,
#             relation_type="EMPLOYED_BY",
#             valid_from=datetime(2024, 1, 1, tzinfo=UTC),
#             source_document_id="doc-2024",
#         )
#     )

#     in_2023 = store.related_at(ahmed.id, datetime(2023, 6, 1, tzinfo=UTC))
#     in_2025 = store.related_at(ahmed.id, datetime(2025, 6, 1, tzinfo=UTC))

#     assert [c.canonical_name for c in in_2023] == ["Globex"]
#     assert [c.canonical_name for c in in_2025] == ["Acme Holdings"]


# def test_state_at_answers_what_was_believed_then(store: Neo4jGraphStore, ahmed: Entity) -> None:
#     then = store.state_at(ahmed.id, datetime(2024, 9, 1, tzinfo=UTC))

#     assert then is not None and then.attributes == {"role": "role-2024"}


# # --- merging --------------------------------------------------------------------


# @pytest.fixture
# def duplicate(store: Neo4jGraphStore, ahmed: Entity) -> Entity:
#     """The same person under a second spelling, as the resolver's duplicate queue
#     would offer them: their own mention, state and connection."""
#     other = store.upsert_entity(
#         Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masry", aliases=["A. Masry"])
#     )
#     store.upsert_document(document(2022))
#     store.upsert_chunk(chunk(2022, page=7))
#     store.record_mention(other.id, mention(2022, page=7))
#     store.record_state(
#         EntityState(
#             entity_id=other.id,
#             attributes={"role": "role-2022"},
#             valid_from=datetime(2022, 6, 1, tzinfo=UTC),
#             source_document_id="doc-2022",
#             source_chunk_id="chunk-2022",
#         )
#     )
#     return other


# def test_merging_two_entities_keeps_every_mention(
#     store: Neo4jGraphStore, ahmed: Entity, duplicate: Entity
# ) -> None:
#     before = store.entity_picture(ahmed.id)
#     assert before is not None and before.document_count == 3

#     receipt = store.merge_entities(ahmed.id, duplicate.id)

#     picture = store.entity_picture(ahmed.id)
#     assert picture is not None
#     assert receipt.mentions_moved == 1
#     assert {d.document_id for d in picture.documents} == {
#         "doc-2022",
#         "doc-2023",
#         "doc-2024",
#         "doc-2025",
#     }
#     assert sum(d.mentions for d in picture.documents) == 4


# def test_merging_moves_aliases_and_states(
#     store: Neo4jGraphStore, ahmed: Entity, duplicate: Entity
# ) -> None:
#     store.merge_entities(ahmed.id, duplicate.id)

#     picture = store.entity_picture(ahmed.id)
#     assert picture is not None
#     assert "Ahmed Al-Masry" in picture.entity.aliases
#     assert "A. Masry" in picture.entity.aliases
#     assert len(picture.timeline) == 4


# def test_searching_a_merged_name_leads_to_where_it_went(
#     store: Neo4jGraphStore, ahmed: Entity, duplicate: Entity
# ) -> None:
#     """The folded-away entity stops being a search result in its own right, but the
#     name it was known by still finds the person: the merge moved it into the
#     keeper's aliases, which is the point of keeping aliases at all. Someone looking
#     up "Ahmed Al-Masry" a year from now should land on Ahmed Al-Masri, not nothing.
#     """
#     store.merge_entities(ahmed.id, duplicate.id)

#     found = store.find_entities("Ahmed Al-Masry")

#     assert [e.canonical_name for e in found] == ["Ahmed Al-Masri"]
#     assert [e.id for e in found] == [ahmed.id]  # the keeper, not the merged node
#     assert [e.canonical_name for e in store.find_entities("Ahmed Al-Masri")] == ["Ahmed Al-Masri"]


# def test_a_merge_can_be_undone(store: Neo4jGraphStore, ahmed: Entity, duplicate: Entity) -> None:
#     """The ticket's "reversible". A wrong merge of two people who share a name is
#     the mistake most worth being able to take back."""
#     store.merge_entities(ahmed.id, duplicate.id)

#     store.unmerge_entities(duplicate.id)

#     kept = store.entity_picture(ahmed.id)
#     restored = store.entity_picture(duplicate.id)
#     assert kept is not None and restored is not None
#     assert {d.document_id for d in kept.documents} == {"doc-2023", "doc-2024", "doc-2025"}
#     assert [d.document_id for d in restored.documents] == ["doc-2022"]
#     assert len(restored.timeline) == 1
#     assert "Ahmed Al-Masry" not in kept.entity.aliases
#     assert store.find_entities("Ahmed Al-Masry") != []


# def test_an_entity_cannot_be_merged_into_itself(store: Neo4jGraphStore, ahmed: Entity) -> None:
#     with pytest.raises(ValueError, match="itself"):
#         store.merge_entities(ahmed.id, ahmed.id)


# def test_unmerging_something_never_merged_is_refused(store: Neo4jGraphStore, ahmed: Entity) -> None:
#     with pytest.raises(ValueError, match="not the result of a merge"):
#         store.unmerge_entities(ahmed.id)


# # --- the client -----------------------------------------------------------------


# def test_migrations_apply_once(store: Neo4jGraphStore) -> None:
#     client = store._client

#     again = client.apply_migrations()

#     assert again == []  # the fixture already applied them
#     names = client.execute("MATCH (m:SchemaMigration) RETURN m.name AS name")
#     assert [r["name"] for r in names] == ["0001_entity_graph"]


# def test_health_reports_a_reachable_server(store: Neo4jGraphStore) -> None:
#     health = store._client.health()

#     assert health.reachable and health.ok
#     assert health.version is not None


# def test_an_unknown_entity_has_no_picture(store: Neo4jGraphStore) -> None:
#     assert store.entity_picture("nobody") is None
