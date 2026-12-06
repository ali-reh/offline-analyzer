# ADR 0001: SQLite as system of record, Neo4j as optional entity graph

- Status: superseded in part by [ADR 0002](0002-entities-in-sqlite-neo4j-derived.md)
  (2026-09-21) — SQLite is still the system of record, and entities are now part of it.
  Everything below about the two-store split still holds; only the location of the
  entity tables changed.
- Date: 2026-09-15

## Context
The app ships as an offline, portable executable. Neo4j needs a separate JVM server and
cannot be embedded in a Python exe.

## Decision
SQLite (FTS5 + sqlite-vec) holds all documents, chunks and search indexes. Neo4j stores only
the entity graph and entity history, behind the `GraphStore` port, enabled by `graph.enabled`.

## Consequences
- Core features (extract, summarize, organize, search, export) work with zero servers.
- Entity features need Neo4j installed locally; `system doctor` reports whether it is reachable.
- Entity data can be rebuilt from SQLite chunks by re-running the entities stage.
