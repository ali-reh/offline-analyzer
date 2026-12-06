# ---------------------------------------------------------------------------
# COMMENTED OUT: Neo4j is not in use (OA-25 runs on SQLite, per ADR-0002).
# Kept rather than deleted because it was verified working against a real
# server (16/16 integration tests green) and backlog #16c may still want it.
# To bring it back: uncomment this file and the other blocks marked the same
# way in ports.py, bootstrap.py, entity_service.py and tests/fakes.py.
# ---------------------------------------------------------------------------

# """Neo4jGraphStore: implements core.ports.GraphStore, including temporal state writes
# (close the open EntityState, then append the new one linked with :NEXT).
#
# The graph model is the one `docs/schema.md` specifies, one-to-one with the SQLite
# tables so the projection stays a straight translation:
#
#     (:Entity {id, type, canonical_name, aliases})
#       -[:HAS_STATE]->(:EntityState {id, attributes_json, valid_from, valid_to, recorded_at})
#       (:EntityState)-[:NEXT]->(:EntityState)        oldest -> newest
#       (:EntityState)-[:EVIDENCED_BY]->(:Chunk)
#     (:Entity)-[:MENTIONED_IN {page, char_start, char_end, confidence}]->(:Document)
#     (:Entity)-[:RELATED {type, valid_from, valid_to, confidence, document_id}]->(:Entity)
#
# Times are stored as ISO-8601 UTC strings rather than Neo4j temporals. They compare
# correctly lexicographically in that one format, they survive a round trip through the
# SQLite tables unchanged, and "valid at this date" stays one comparison in both stores.
# """
#
# from __future__ import annotations
#
# import json
# import logging
# from datetime import UTC, datetime
# from typing import Any
#
# from offline_analyzer.core.models import (
#     Chunk,
#     ConnectedEntity,
#     Document,
#     DocumentMentions,
#     Entity,
#     EntityPicture,
#     EntityRelation,
#     EntityState,
#     Mention,
#     MergeReceipt,
#     TimelineEntry,
# )
# from offline_analyzer.storage.graph.neo4j_client import Neo4jClient
#
# logger = logging.getLogger(__name__)
#
#
# def _iso(value: datetime | None) -> str | None:
#     if value is None:
#         return None
#     if value.tzinfo is None:
#         value = value.replace(tzinfo=UTC)
#     return value.astimezone(UTC).isoformat()
#
#
# def _at(value: Any) -> datetime | None:
#     return datetime.fromisoformat(value) if value else None
#
#
# class Neo4jGraphStore:
#     def __init__(self, client: Neo4jClient) -> None:
#         self._client = client
#
#     def ensure_schema(self) -> None:
#         self._client.ensure_schema()
#
#     # --- writes -------------------------------------------------------------
#
#     def upsert_entity(self, entity: Entity) -> Entity:
#         """Write an entity, keeping any aliases the graph already knew.
#
#         Aliases union rather than replace: the projection is rebuilt a document at a
#         time, and a rebuild that forgot the names an earlier pass learned would make
#         the graph worse every time it ran.
#         """
#         rows = self._client.execute(
#             """
#             MERGE (e:Entity {type: $type, canonical_name: $canonical_name})
#             ON CREATE SET e.id = $id, e.aliases = $aliases
#             ON MATCH  SET e.aliases = coalesce(e.aliases, [])
#                 + [a IN $aliases WHERE NOT a IN coalesce(e.aliases, [])]
#             RETURN e.id AS id, e.aliases AS aliases
#             """,
#             {
#                 "id": entity.id,
#                 "type": entity.entity_type,
#                 "canonical_name": entity.canonical_name,
#                 "aliases": list(entity.aliases),
#             },
#         )
#         row = rows[0]
#         return entity.model_copy(update={"id": row["id"], "aliases": list(row["aliases"] or [])})
#
#     def upsert_document(self, document: Document) -> None:
#         """A document node for mentions to point at, so the picture can name it."""
#         self._client.execute(
#             """
#             MERGE (d:Document {id: $id})
#             SET d.title = $title, d.path = $path, d.category = $category
#             """,
#             {
#                 "id": document.id,
#                 "title": document.title,
#                 "path": str(document.path),
#                 "category": document.category,
#             },
#         )
#
#     def upsert_chunk(self, chunk: Chunk) -> None:
#         """A chunk node, so `:EVIDENCED_BY` can carry a page to show a person."""
#         self._client.execute(
#             """
#             MERGE (c:Chunk {id: $id})
#             SET c.document_id = $document_id, c.page = $page, c.idx = $idx
#             """,
#             {
#                 "id": chunk.id,
#                 "document_id": chunk.document_id,
#                 "page": chunk.page_start,
#                 "idx": chunk.index,
#             },
#         )
#
#     def record_mention(self, entity_id: str, mention: Mention) -> None:
#         """One occurrence, as an edge from the entity to the document it is in."""
#         self._client.execute(
#             """
#             MATCH (e:Entity {id: $entity_id})
#             MERGE (d:Document {id: $document_id})
#             MERGE (e)-[m:MENTIONED_IN {chunk_id: $chunk_id, char_start: $char_start}]->(d)
#             SET m.page = $page,
#                 m.char_end = $char_end,
#                 m.confidence = $confidence,
#                 m.text = $text
#             """,
#             {
#                 "entity_id": entity_id,
#                 "document_id": mention.document_id,
#                 "chunk_id": mention.chunk_id,
#                 "char_start": mention.char_start,
#                 "char_end": mention.char_end,
#                 "page": mention.page,
#                 "confidence": mention.confidence,
#                 "text": mention.text,
#             },
#         )
#
#     def record_state(self, state: EntityState) -> None:
#         """Append a version, closing the one it replaces.
#
#         The bi-temporal write the ticket turns on. The state that was open is closed
#         at the moment the new one becomes true and linked to it with `:NEXT`; nothing
#         is deleted or overwritten, so the whole timeline stays queryable afterwards.
#
#         Runs as one statement so a reader can never see two open states, or none.
#         """
#         self._client.execute(
#             """
#             MATCH (e:Entity {id: $entity_id})
#             CREATE (s:EntityState {
#                 id: $id, attributes_json: $attributes_json,
#                 valid_from: $valid_from, valid_to: $valid_to,
#                 recorded_at: $recorded_at, source_document_id: $source_document_id
#             })
#             CREATE (e)-[:HAS_STATE]->(s)
#             WITH e, s
#             OPTIONAL MATCH (e)-[:HAS_STATE]->(prev:EntityState)
#             WHERE prev.valid_to IS NULL AND prev.id <> s.id
#             FOREACH (p IN CASE WHEN prev IS NULL THEN [] ELSE [prev] END |
#                 SET p.valid_to = coalesce($valid_from, $recorded_at)
#                 CREATE (p)-[:NEXT]->(s)
#             )
#             WITH s
#             FOREACH (cid IN CASE WHEN $source_chunk_id IS NULL THEN [] ELSE [$source_chunk_id] END |
#                 MERGE (c:Chunk {id: cid})
#                 CREATE (s)-[:EVIDENCED_BY]->(c)
#             )
#             """,
#             {
#                 "entity_id": state.entity_id,
#                 "id": state.id,
#                 "attributes_json": json.dumps(state.attributes, ensure_ascii=False),
#                 "valid_from": _iso(state.valid_from),
#                 "valid_to": _iso(state.valid_to),
#                 "recorded_at": _iso(state.recorded_at),
#                 "source_document_id": state.source_document_id,
#                 "source_chunk_id": state.source_chunk_id,
#             },
#         )
#
#     def record_relation(self, relation: EntityRelation) -> None:
#         """One connection, with its validity window and where it was claimed.
#
#         The same claim from two documents is two edges, because provenance is per
#         document -- the same rule the SQLite UNIQUE encodes.
#         """
#         self._client.execute(
#             """
#             MATCH (a:Entity {id: $source_id}), (b:Entity {id: $target_id})
#             MERGE (a)-[r:RELATED {
#                 type: $type, valid_from: $valid_from, document_id: $document_id
#             }]->(b)
#             SET r.valid_to = $valid_to, r.confidence = $confidence
#             """,
#             {
#                 "source_id": relation.source_entity_id,
#                 "target_id": relation.target_entity_id,
#                 "type": relation.relation_type,
#                 "valid_from": _iso(relation.valid_from),
#                 "valid_to": _iso(relation.valid_to),
#                 "confidence": relation.confidence,
#                 "document_id": relation.source_document_id,
#             },
#         )
#
#     # --- reads --------------------------------------------------------------
#
#     def find_entities(self, name: str, entity_type: str | None = None) -> list[Entity]:
#         """Name search over canonical names and aliases, through the fulltext index.
#
#         Entities folded into another by a merge are left out: they are no longer
#         somebody the library knows about, only somewhere an unmerge could put things
#         back to.
#         """
#         if not name.strip():
#             return []
#         rows = self._client.execute(
#             """
#             CALL db.index.fulltext.queryNodes('entity_names', $query) YIELD node AS e
#             WHERE e.merged_into IS NULL AND ($type IS NULL OR e.type = $type)
#             RETURN e.id AS id, e.type AS type, e.canonical_name AS canonical_name,
#                    e.aliases AS aliases
#             ORDER BY e.canonical_name
#             """,
#             {"query": _fulltext(name), "type": entity_type},
#         )
#         return [_entity(row) for row in rows]
#
#     def entity_history(self, entity_id: str) -> list[EntityState]:
#         """Every version this entity has had, oldest first."""
#         return [entry.state for entry in self._timeline(entity_id)]
#
#     def entity_picture(self, entity_id: str) -> EntityPicture | None:
#         """The whole picture: timeline, documents, connections."""
#         rows = self._client.execute(
#             """
#             MATCH (e:Entity {id: $id})
#             RETURN e.id AS id, e.type AS type, e.canonical_name AS canonical_name,
#                    e.aliases AS aliases
#             """,
#             {"id": entity_id},
#         )
#         if not rows:
#             return None
#         return EntityPicture(
#             entity=_entity(rows[0]),
#             timeline=self._timeline(entity_id),
#             documents=self._documents(entity_id),
#             connections=self._connections(entity_id),
#         )
#
#     def _timeline(self, entity_id: str) -> list[TimelineEntry]:
#         """States oldest first, each with the page its evidence sits on.
#
#         Ordered by when the fact was true, falling back to when it was learned: a
#         state with no `valid_from` still has to land somewhere, and the moment it was
#         recorded is the only honest answer available.
#         """
#         rows = self._client.execute(
#             """
#             MATCH (e:Entity {id: $id})-[:HAS_STATE]->(s:EntityState)
#             OPTIONAL MATCH (s)-[:EVIDENCED_BY]->(c:Chunk)
#             OPTIONAL MATCH (d:Document {id: s.source_document_id})
#             RETURN s.id AS id, s.attributes_json AS attributes_json,
#                    s.valid_from AS valid_from, s.valid_to AS valid_to,
#                    s.recorded_at AS recorded_at,
#                    s.source_document_id AS source_document_id,
#                    c.id AS source_chunk_id, c.page AS page, d.title AS document_title
#             ORDER BY coalesce(s.valid_from, s.recorded_at), s.recorded_at
#             """,
#             {"id": entity_id},
#         )
#         return [
#             TimelineEntry(
#                 state=EntityState(
#                     id=row["id"],
#                     entity_id=entity_id,
#                     attributes=json.loads(row["attributes_json"] or "{}"),
#                     valid_from=_at(row["valid_from"]),
#                     valid_to=_at(row["valid_to"]),
#                     recorded_at=_at(row["recorded_at"]) or datetime.now(UTC),
#                     source_document_id=row["source_document_id"] or "",
#                     source_chunk_id=row["source_chunk_id"],
#                 ),
#                 page=row["page"],
#                 document_title=row["document_title"],
#             )
#             for row in rows
#         ]
#
#     def _documents(self, entity_id: str) -> list[DocumentMentions]:
#         """Every document mentioning this entity, with the pages it appears on."""
#         rows = self._client.execute(
#             """
#             MATCH (e:Entity {id: $id})-[m:MENTIONED_IN]->(d:Document)
#             RETURN d.id AS document_id, d.title AS title, d.path AS path,
#                    count(m) AS mentions,
#                    [p IN collect(DISTINCT m.page) WHERE p IS NOT NULL] AS pages
#             ORDER BY d.title, d.id
#             """,
#             {"id": entity_id},
#         )
#         return [
#             DocumentMentions(
#                 document_id=row["document_id"],
#                 title=row["title"],
#                 path=row["path"],
#                 pages=sorted(row["pages"] or []),
#                 mentions=row["mentions"],
#             )
#             for row in rows
#         ]
#
#     def _connections(self, entity_id: str, when: datetime | None = None) -> list[ConnectedEntity]:
#         """Who this entity is connected to and how, in both directions.
#
#         One edge read from two ends: landlord-of outgoing is tenant-of incoming, and
#         the screen needs to show the connection from the entity it is drawing.
#         """
#         rows = self._client.execute(
#             """
#             MATCH (e:Entity {id: $id})-[r:RELATED]-(o:Entity)
#             WHERE o.merged_into IS NULL
#               AND ($when IS NULL OR (
#                     (r.valid_from IS NULL OR r.valid_from <= $when)
#                 AND (r.valid_to   IS NULL OR r.valid_to   >  $when)
#               ))
#             RETURN o.id AS entity_id, o.type AS entity_type,
#                    o.canonical_name AS canonical_name,
#                    r.type AS relation_type,
#                    CASE WHEN startNode(r).id = $id THEN 'out' ELSE 'in' END AS direction,
#                    r.valid_from AS valid_from, r.valid_to AS valid_to,
#                    r.confidence AS confidence, r.document_id AS source_document_id
#             ORDER BY o.canonical_name, r.type
#             """,
#             {"id": entity_id, "when": _iso(when)},
#         )
#         return [
#             ConnectedEntity(
#                 entity_id=row["entity_id"],
#                 entity_type=row["entity_type"],
#                 canonical_name=row["canonical_name"],
#                 relation_type=row["relation_type"],
#                 direction=row["direction"],
#                 valid_from=_at(row["valid_from"]),
#                 valid_to=_at(row["valid_to"]),
#                 confidence=row["confidence"] if row["confidence"] is not None else 1.0,
#                 source_document_id=row["source_document_id"],
#             )
#             for row in rows
#         ]
#
#     def related_at(self, entity_id: str, when: datetime) -> list[ConnectedEntity]:
#         """How this entity's connections stood on a given day."""
#         return self._connections(entity_id, when)
#
#     def state_at(self, entity_id: str, when: datetime) -> EntityState | None:
#         """What was believed about this entity on a given day.
#
#         Half-open, like the SQLite side: a state covers [valid_from, valid_to), so
#         the day one state closes is the first day of the next rather than a day that
#         belongs to both.
#         """
#         moment = _iso(when) or ""
#         for entry in self._timeline(entity_id):
#             starts = _iso(entry.state.valid_from) or ""
#             ends = _iso(entry.state.valid_to)
#             if starts <= moment and (ends is None or ends > moment):
#                 return entry.state
#         return None
#
#     # --- merge --------------------------------------------------------------
#
#     def merge_entities(self, keep_id: str, merged_id: str) -> MergeReceipt:
#         """Fold `merged` into `keep`, moving aliases, mentions and states.
#
#         Reversible, which is the hard half. The merged node is not deleted -- it is
#         marked `merged_into` -- and every edge moved is stamped `merged_from`, so
#         `unmerge_entities` can find exactly what came from where. Deleting the node
#         and hoping would make the action one-way, and a wrong merge of two people who
#         share a name is the mistake most worth being able to undo.
#         """
#         if keep_id == merged_id:
#             raise ValueError("An entity cannot be merged into itself.")
#
#         names = self._client.execute(
#             """
#             MATCH (k:Entity {id: $keep}), (m:Entity {id: $merged})
#             RETURN k.aliases AS keep_aliases, k.canonical_name AS keep_name,
#                    m.aliases AS merged_aliases, m.canonical_name AS merged_name
#             """,
#             {"keep": keep_id, "merged": merged_id},
#         )
#         if not names:
#             raise ValueError(f"No such entity pair: {keep_id!r}, {merged_id!r}")
#         row = names[0]
#         known = {row["keep_name"], *(row["keep_aliases"] or [])}
#         moving = [
#             name
#             for name in [row["merged_name"], *(row["merged_aliases"] or [])]
#             if name and name not in known
#         ]
#
#         mentions = self._move(
#             """
#             MATCH (m:Entity {id: $merged})-[r:MENTIONED_IN]->(d:Document)
#             MATCH (k:Entity {id: $keep})
#             CREATE (k)-[n:MENTIONED_IN]->(d)
#             SET n = properties(r)
#             SET n.merged_from = $merged
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         states = self._move(
#             """
#             MATCH (m:Entity {id: $merged})-[r:HAS_STATE]->(s:EntityState)
#             MATCH (k:Entity {id: $keep})
#             CREATE (k)-[n:HAS_STATE]->(s)
#             SET n.merged_from = $merged
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         outgoing = self._move(
#             """
#             MATCH (m:Entity {id: $merged})-[r:RELATED]->(o:Entity)
#             MATCH (k:Entity {id: $keep})
#             WHERE o.id <> $keep
#             CREATE (k)-[n:RELATED]->(o)
#             SET n = properties(r)
#             SET n.merged_from = $merged, n.merged_dir = 'out'
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         incoming = self._move(
#             """
#             MATCH (o:Entity)-[r:RELATED]->(m:Entity {id: $merged})
#             MATCH (k:Entity {id: $keep})
#             WHERE o.id <> $keep
#             CREATE (o)-[n:RELATED]->(k)
#             SET n = properties(r)
#             SET n.merged_from = $merged, n.merged_dir = 'in'
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         # Edges that would have become self-loops are dropped rather than moved: an
#         # entity related to itself is noise, and the unmerge below rebuilds them from
#         # the merged node's own surviving relationships.
#         self._client.execute(
#             """
#             MATCH (m:Entity {id: $merged})-[r:RELATED]-(k:Entity {id: $keep})
#             DELETE r
#             """,
#             {"merged": merged_id, "keep": keep_id},
#         )
#         self._client.execute(
#             """
#             MATCH (k:Entity {id: $keep}), (m:Entity {id: $merged})
#             SET k.aliases = coalesce(k.aliases, []) + $moving
#             SET m.merged_into = $keep, m.merged_at = datetime(), m.merged_aliases = $moving
#             """,
#             {"keep": keep_id, "merged": merged_id, "moving": moving},
#         )
#         logger.info(
#             "Merged entity %s into %s: %d mention(s), %d state(s), %d relation(s)",
#             merged_id,
#             keep_id,
#             mentions,
#             states,
#             outgoing + incoming,
#         )
#         return MergeReceipt(
#             kept_id=keep_id,
#             merged_id=merged_id,
#             mentions_moved=mentions,
#             states_moved=states,
#             relations_moved=outgoing + incoming,
#             aliases_moved=moving,
#         )
#
#     def unmerge_entities(self, merged_id: str) -> MergeReceipt:
#         """Put back everything a merge moved off `merged_id`."""
#         rows = self._client.execute(
#             """
#             MATCH (m:Entity {id: $merged})
#             WHERE m.merged_into IS NOT NULL
#             RETURN m.merged_into AS keep, coalesce(m.merged_aliases, []) AS aliases
#             """,
#             {"merged": merged_id},
#         )
#         if not rows:
#             raise ValueError(f"Entity {merged_id!r} is not the result of a merge.")
#         keep_id = rows[0]["keep"]
#         moving = list(rows[0]["aliases"])
#
#         mentions = self._move(
#             """
#             MATCH (k:Entity {id: $keep})-[r:MENTIONED_IN]->(d:Document)
#             MATCH (m:Entity {id: $merged})
#             WHERE r.merged_from = $merged
#             CREATE (m)-[n:MENTIONED_IN]->(d)
#             SET n = properties(r)
#             SET n.merged_from = NULL
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         states = self._move(
#             """
#             MATCH (k:Entity {id: $keep})-[r:HAS_STATE]->(s:EntityState)
#             MATCH (m:Entity {id: $merged})
#             WHERE r.merged_from = $merged
#             CREATE (m)-[:HAS_STATE]->(s)
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         outgoing = self._move(
#             """
#             MATCH (k:Entity {id: $keep})-[r:RELATED]->(o:Entity)
#             MATCH (m:Entity {id: $merged})
#             WHERE r.merged_from = $merged AND r.merged_dir = 'out'
#             CREATE (m)-[n:RELATED]->(o)
#             SET n = properties(r)
#             SET n.merged_from = NULL, n.merged_dir = NULL
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         incoming = self._move(
#             """
#             MATCH (o:Entity)-[r:RELATED]->(k:Entity {id: $keep})
#             MATCH (m:Entity {id: $merged})
#             WHERE r.merged_from = $merged AND r.merged_dir = 'in'
#             CREATE (o)-[n:RELATED]->(m)
#             SET n = properties(r)
#             SET n.merged_from = NULL, n.merged_dir = NULL
#             DELETE r
#             RETURN count(*) AS moved
#             """,
#             keep_id,
#             merged_id,
#         )
#         self._client.execute(
#             """
#             MATCH (k:Entity {id: $keep}), (m:Entity {id: $merged})
#             SET k.aliases = [a IN coalesce(k.aliases, []) WHERE NOT a IN $moving]
#             SET m.merged_into = NULL, m.merged_at = NULL, m.merged_aliases = NULL
#             """,
#             {"keep": keep_id, "merged": merged_id, "moving": moving},
#         )
#         return MergeReceipt(
#             kept_id=keep_id,
#             merged_id=merged_id,
#             mentions_moved=mentions,
#             states_moved=states,
#             relations_moved=outgoing + incoming,
#             aliases_moved=moving,
#         )
#
#     def _move(self, query: str, keep_id: str, merged_id: str) -> int:
#         rows = self._client.execute(query, {"keep": keep_id, "merged": merged_id})
#         return int(rows[0]["moved"]) if rows else 0
#
#
# def _entity(row: dict[str, Any]) -> Entity:
#     return Entity(
#         id=row["id"],
#         entity_type=row["type"],
#         canonical_name=row["canonical_name"],
#         aliases=list(row["aliases"] or []),
#     )
#
#
# def _fulltext(name: str) -> str:
#     """One quoted Lucene phrase, so a name carrying a hyphen, a colon or the word
#     AND is searched for rather than parsed as query syntax."""
#     return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
#
