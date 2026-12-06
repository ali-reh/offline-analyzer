# ---------------------------------------------------------------------------
# COMMENTED OUT: Neo4j is not in use (OA-25 runs on SQLite, per ADR-0002).
# Kept rather than deleted because it was verified working against a real
# server (16/16 integration tests green) and backlog #16c may still want it.
# To bring it back: uncomment this file and the other blocks marked the same
# way in ports.py, bootstrap.py, entity_service.py and tests/fakes.py.
# ---------------------------------------------------------------------------

# """Neo4jGraphStore and Neo4jClient without a server (OA-25).
#
# What these can check is the half that is Python: which statements run, with which
# parameters, and what happens when the graph is absent. What they cannot check is
# whether the Cypher is valid -- only a real server settles that, which is what
# tests/integration/test_neo4j_graph.py is for.
# """
#
# from __future__ import annotations
#
# from datetime import UTC, datetime
# from pathlib import Path
# from typing import Any
#
# import pytest
#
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
# from offline_analyzer.core.ports import GraphStore
# from offline_analyzer.storage.graph.entity_repository import Neo4jGraphStore, _fulltext
# from offline_analyzer.storage.graph.neo4j_client import MIGRATIONS, Neo4jClient
#
#
# class RecordingClient:
#     """A Neo4jClient stand-in that records statements and replays scripted rows."""
#
#     def __init__(self, rows: list[list[dict[str, Any]]] | None = None) -> None:
#         self.calls: list[tuple[str, dict[str, Any]]] = []
#         self._rows = rows or []
#
#     def execute(self, query: str, parameters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
#         self.calls.append((" ".join(query.split()), parameters or {}))
#         return self._rows.pop(0) if self._rows else []
#
#     def ensure_schema(self) -> None:
#         self.calls.append(("ensure_schema", {}))
#
#     @property
#     def queries(self) -> str:
#         return "\n".join(query for query, _ in self.calls)
#
#
# def store(
#     rows: list[list[dict[str, Any]]] | None = None,
# ) -> tuple[Neo4jGraphStore, RecordingClient]:
#     client = RecordingClient(rows)
#     return Neo4jGraphStore(client), client  # type: ignore[arg-type]
#
#
# def test_it_satisfies_the_port() -> None:
#     graph, _ = store()
#     port: GraphStore = graph
#
#     assert port is graph
#
#
# --- the bi-temporal write ------------------------------------------------------
#
#
# def test_recording_a_state_closes_the_open_one_and_links_it() -> None:
#     """The heart of the ticket, as far as it can be seen from this side: one
#     statement that closes the previous state and chains the new one with :NEXT."""
#     graph, client = store()
#
#     graph.record_state(
#         EntityState(
#             entity_id="e1",
#             attributes={"role": "director"},
#             valid_from=datetime(2024, 6, 1, tzinfo=UTC),
#             source_document_id="doc-1",
#             source_chunk_id="chunk-1",
#         )
#     )
#
#     [(query, params)] = client.calls
#     assert "prev.valid_to IS NULL" in query
#     assert "CREATE (p)-[:NEXT]->(s)" in query
#     assert "SET p.valid_to = coalesce($valid_from, $recorded_at)" in query
#     assert params["valid_from"] == "2024-06-01T00:00:00+00:00"
#     assert params["attributes_json"] == '{"role": "director"}'
#
#
# def test_a_state_with_no_chunk_skips_the_evidence_edge() -> None:
#     graph, client = store()
#
#     graph.record_state(EntityState(entity_id="e1", attributes={}, source_document_id="doc-1"))
#
#     [(_, params)] = client.calls
#     assert params["source_chunk_id"] is None
#
#
# def test_naive_times_are_read_as_utc_not_local() -> None:
#     """A naive datetime shifted by the machine's offset would put a fact in the wrong
#     year for anyone east of UTC, silently."""
#     graph, client = store()
#
#     graph.record_state(
#         EntityState(
#             entity_id="e1",
#             attributes={},
#             valid_from=datetime(2024, 1, 1, 0, 0),
#             source_document_id="doc-1",
#         )
#     )
#
#     [(_, params)] = client.calls
#     assert params["valid_from"] == "2024-01-01T00:00:00+00:00"
#
#
# def test_arabic_survives_into_the_attributes_json() -> None:
#     graph, client = store()
#
#     graph.record_state(
#         EntityState(entity_id="e1", attributes={"role": "مدير"}, source_document_id="doc-1")
#     )
#
#     [(_, params)] = client.calls
#     assert "مدير" in params["attributes_json"]
#     assert "\\u" not in params["attributes_json"]
#
#
# --- the other writes -----------------------------------------------------------
#
#
# def test_a_mention_is_keyed_so_the_same_one_twice_is_one_edge() -> None:
#     graph, client = store()
#
#     graph.record_mention(
#         "e1",
#         Mention(
#             text="Ahmed",
#             entity_type="PERSON",
#             document_id="doc-1",
#             chunk_id="chunk-1",
#             page=4,
#             char_start=10,
#             char_end=15,
#         ),
#     )
#
#     [(query, params)] = client.calls
#     assert "MERGE (e)-[m:MENTIONED_IN {chunk_id: $chunk_id, char_start: $char_start}]" in query
#     assert params["page"] == 4
#
#
# def test_upserting_an_entity_keeps_the_aliases_the_graph_already_had() -> None:
#     graph, client = store([[{"id": "stored-id", "aliases": ["A.", "Abu Omar"]}]])
#
#     result = graph.upsert_entity(
#         Entity(entity_type="PERSON", canonical_name="Ahmed", aliases=["A."])
#     )
#
#     assert result.id == "stored-id"
#     assert result.aliases == ["A.", "Abu Omar"]
#     assert "ON MATCH" in client.queries
#
#
# def test_a_relation_carries_its_window_and_provenance() -> None:
#     graph, client = store()
#
#     graph.record_relation(
#         EntityRelation(
#             source_entity_id="a",
#             target_entity_id="b",
#             relation_type="SIGNATORY_OF",
#             valid_from=datetime(2024, 1, 1, tzinfo=UTC),
#             source_document_id="doc-1",
#             confidence=0.8,
#         )
#     )
#
#     [(query, params)] = client.calls
#     assert "MERGE (a)-[r:RELATED" in query
#     assert params["document_id"] == "doc-1" and params["confidence"] == 0.8
#
#
# def test_documents_and_chunks_get_nodes_for_the_picture_to_name() -> None:
#     graph, client = store()
#
#     graph.upsert_document(
#         Document(
#             id="doc-1",
#             path=Path("/in/lease.pdf"),
#             sha256="sha",
#             file_type=FileType.PDF,
#             size_bytes=1,
#             modified_at=datetime(2024, 1, 1, tzinfo=UTC),
#             title="Lease",
#         )
#     )
#     graph.upsert_chunk(
#         Chunk(
#             id="c1",
#             document_id="doc-1",
#             index=0,
#             text="t",
#             page_start=3,
#             page_end=3,
#             token_count=1,
#         )
#     )
#
#     assert client.calls[0][1]["title"] == "Lease"
#     assert client.calls[1][1]["page"] == 3
#
#
# --- reads ----------------------------------------------------------------------
#
#
# def test_an_empty_name_search_never_reaches_the_server() -> None:
#     graph, client = store()
#
#     assert graph.find_entities("   ") == []
#     assert client.calls == []
#
#
# def test_merged_entities_are_left_out_of_search_and_connections() -> None:
#     graph, client = store([[]])
#
#     graph.find_entities("Ahmed")
#
#     assert "e.merged_into IS NULL" in client.queries
#
#
# def test_related_at_passes_the_day_as_a_bound() -> None:
#     graph, client = store([[]])
#
#     graph.related_at("e1", datetime(2024, 6, 1, tzinfo=UTC))
#
#     query, params = client.calls[0]
#     assert "r.valid_from IS NULL OR r.valid_from <= $when" in query
#     assert params["when"] == "2024-06-01T00:00:00+00:00"
#
#
# def test_an_unknown_entity_has_no_picture() -> None:
#     graph, _ = store([[]])
#
#     assert graph.entity_picture("nobody") is None
#
#
# --- merge guards ---------------------------------------------------------------
#
#
# def test_an_entity_cannot_be_merged_into_itself() -> None:
#     graph, client = store()
#
#     with pytest.raises(ValueError, match="itself"):
#         graph.merge_entities("e1", "e1")
#     assert client.calls == []
#
#
# def test_merging_an_unknown_pair_is_refused_before_anything_moves() -> None:
#     graph, client = store([[]])
#
#     with pytest.raises(ValueError, match="No such entity pair"):
#         graph.merge_entities("e1", "e2")
#     assert len(client.calls) == 1  # only the lookup
#
#
# def test_unmerging_something_never_merged_is_refused() -> None:
#     graph, _ = store([[]])
#
#     with pytest.raises(ValueError, match="not the result of a merge"):
#         graph.unmerge_entities("e1")
#
#
# def test_a_merge_stamps_what_it_moves_so_it_can_be_undone() -> None:
#     graph, client = store(
#         [
#             [
#                 {
#                     "keep_aliases": ["A."],
#                     "keep_name": "Ahmed Al-Masri",
#                     "merged_aliases": ["A. Masry"],
#                     "merged_name": "Ahmed Al-Masry",
#                 }
#             ],
#             [{"moved": 2}],  # mentions
#             [{"moved": 1}],  # states
#             [{"moved": 0}],  # relations out
#             [{"moved": 0}],  # relations in
#         ]
#     )
#
#     receipt = graph.merge_entities("keep", "merged")
#
#     assert receipt.mentions_moved == 2 and receipt.states_moved == 1
#     assert receipt.aliases_moved == ["Ahmed Al-Masry", "A. Masry"]
#     # Everything moved carries where it came from, which is what unmerge reads back.
#     assert (
#         client.queries.count("merged_from = $merged")
#         + client.queries.count("n.merged_from = $merged")
#         >= 4
#     )
#
#
# def test_a_merge_does_not_re_add_a_name_the_keeper_already_has() -> None:
#     graph, _ = store(
#         [
#             [
#                 {
#                     "keep_aliases": ["Ahmed Al-Masry"],
#                     "keep_name": "Ahmed Al-Masri",
#                     "merged_aliases": [],
#                     "merged_name": "Ahmed Al-Masry",
#                 }
#             ],
#             [{"moved": 0}],
#             [{"moved": 0}],
#             [{"moved": 0}],
#             [{"moved": 0}],
#         ]
#     )
#
#     receipt = graph.merge_entities("keep", "merged")
#
#     assert receipt.aliases_moved == []
#
#
# --- the client -----------------------------------------------------------------
#
#
# def test_health_reports_rather_than_raises_when_there_is_no_server() -> None:
#     """Health is asked for exactly when something may be down."""
#     client = Neo4jClient(GraphSection(uri="bolt://127.0.0.1:1", password="x"))
#
#     health = client.health()
#
#     assert health.reachable is False and health.ok is False
#     assert health.detail
#
#
# def test_the_migrations_are_named_and_idempotent_on_their_face() -> None:
#     names = [name for name, _ in MIGRATIONS]
#
#     assert names == sorted(names)
#     assert len(names) == len(set(names))
#     for _, statements in MIGRATIONS:
#         for statement in statements:
#             assert "IF NOT EXISTS" in statement
#
#
# @pytest.mark.parametrize(
#     ("name", "expected"),
#     [
#         ("Ahmed", '"Ahmed"'),
#         ("Smith AND Sons", '"Smith AND Sons"'),
#         ('He said "hi"', '"He said \\"hi\\""'),
#         ("back\\slash", '"back\\\\slash"'),
#     ],
# )
# def test_a_name_is_searched_for_not_parsed_as_query_syntax(name: str, expected: str) -> None:
#     assert _fulltext(name) == expected
#
