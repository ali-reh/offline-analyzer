# ADR 0002: Entities live in SQLite; Neo4j becomes a derived graph

- Status: accepted
- Date: 2026-09-21
- Supersedes: [ADR 0001](0001-sqlite-system-of-record-neo4j-optional.md) in part —
  SQLite stays the system of record, and that now includes entities.

## Context
ADR 0001 put the entity graph and entity history in Neo4j, behind `GraphStore` and
`graph.enabled`. It also noted the consequence: "entity features need Neo4j installed
locally."

For an offline desktop executable that is a heavy requirement. Neo4j is a JVM server;
asking someone who has been handed a folder of documents on a machine with the network
off to install and run one means the entity features are, in practice, off. That is
half the product behind a dependency most users will not clear.

The questions the product actually asks are one or two hops — "what was this person's
title in 2019", "which documents connect these two names", "who else appears in this
contract". Those are joins, not traversals. Neo4j earns its place on deep or
variable-length paths, which is a later feature, not the first release.

ADR 0001 also already said entity data "can be rebuilt from SQLite chunks by
re-running the entities stage", which means the graph was never the only copy.

## Decision
The entity model moves into SQLite as the system of record: `entities`,
`entity_aliases`, `mentions`, `entity_states`, `entity_relations`, in
`0002_entities_keywords_rewrites.sql`.

Neo4j keeps the same model, keeps the `GraphStore` port and the `graph.enabled` flag,
and becomes **derived**: projected from these tables, rebuildable at any time, and
free to be absent. When it is present it serves graph-shaped queries. When it is not,
every entity feature still works.

The SQLite tables carry the full model, not a reduced one. Specifically they keep:

- **bi-temporality** — `valid_from`/`valid_to` (true in the world) separate from
  `recorded_at` (when we learned it), with `supersedes_id` as the SQL form of the
  Cypher `:NEXT` chain;
- **chunk-level evidence** — `entity_states.source_chunk_id` and `mentions.chunk_id`,
  so the UI can show the sentence a claim came from;
- **mention offsets** — `char_start`/`char_end` for in-place highlighting;
- **provenance and confidence** on states, relations and mentions;
- **alias search** — `entity_aliases` plus an FTS5 index with the same
  `remove_diacritics 2` tokenizer as `chunks_fts`, which is what makes Arabic
  transliteration variants match.

A reduced copy would have made this decision reversible in name only.

## Consequences
- Entity extraction, history, alias search and per-entity search all run with zero
  servers, on the same connection as everything else, inside one transaction.
- `Neo4jGraphStore` is now a projection. Its integration test stays skipped until it
  is implemented, and it is no longer on the critical path for Phase 2 #15 and #16.
- Deep or variable-length traversal is not available without Neo4j. If that becomes a
  product requirement, the projection is the place it lands.
- Writes go to one store, so there is no dual-write consistency problem to solve —
  the projection is rebuilt, never merged.
- **Open:** deleting a document cascades away its mentions and states, which can leave
  an entity with aliases but no evidence. Pruning those is an application concern
  (a step in the entities stage), not a constraint. Worth a task before Phase 2 #16.
