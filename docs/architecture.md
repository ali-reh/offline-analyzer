# Architecture

## Layers (dependencies point inward)

```
interfaces/ (CLI, GUI)  ->  bootstrap.py  ->  services/ + pipeline/  ->  core/ (models, ports)
                                                        ^
             adapters implement core.ports:  ingestion/  processing/  llm/  analysis/
                                             search/  nlp/  storage/
```

- **core/**: pure domain models and `Protocol` interfaces. Imports nothing from other layers.
- **services/**: use cases (ingest, summarize, organize, search, export, entities). Depend only on ports.
- **adapters**: PyMuPDF, python-docx/pptx, Tesseract, llama.cpp, SQLite FTS5, sqlite-vec, Neo4j.
- **bootstrap.py**: the only place that picks concrete adapters, based on `Settings`.
- **interfaces/**: thin; a GUI added later reuses the same container.

## Processing pipeline

```
scan (sha256 dedupe) -> extract (+OCR for images / scanned PDF pages) -> clean -> chunk
   -> persist (SQLite) -> index (FTS5 + embeddings) -> summarize (map-reduce) -> classify
   -> [organize plan/apply]  -> [NER -> resolve -> entities]  -> export (txt/jsonl/csv/sqlite)
```

Each stage is recorded per document in the `jobs` table, so an interrupted run resumes where it stopped.

## Storage

| Store | Holds | Why |
|-------|-------|-----|
| SQLite `data/db/analyzer.sqlite3` | documents, pages, chunks, summaries, jobs, file moves, entities, mentions, temporal states, relations | one portable file, no server, ships inside the exe |
| SQLite FTS5 `chunks_fts` | keyword index (BM25) | built in, handles Arabic and English with `unicode61 remove_diacritics` |
| SQLite FTS5 `entity_names_fts` | entity name and alias index | same tokenizer, so Arabic transliteration variants match |
| sqlite-vec `chunk_vectors` | embeddings | semantic search in the same file |
| Neo4j (optional, derived) | a projection of the entity tables | variable-length traversal; rebuildable, may be absent |

The full schema, and the reasoning behind each table, is in [schema.md](schema.md).

## Search

- keyword: FTS5 BM25
- semantic: Qwen3-Embedding + sqlite-vec cosine
- hybrid (default): Reciprocal Rank Fusion of both lists (`search/hybrid.py`)

## Entity history model

Bi-temporal: `valid_from`/`valid_to` say when a fact was true (taken from document dates),
`recorded_at` says when the system learned it. States are appended, never overwritten —
`valid_to` is set on the old row and `supersedes_id` points back at it.

Entities live in SQLite (ADR 0002). Current state, and the state at a given date:

```sql
SELECT * FROM entity_states WHERE entity_id = ? AND valid_to IS NULL;

SELECT * FROM entity_states WHERE entity_id = ?
  AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?);
```

Neo4j is a separate server (Neo4j Desktop or Community, `bolt://localhost:7687`), so it
stays optional (`graph.enabled`) and is now a **projection** of those tables, rebuilt from
them and free to be absent. It earns its place on variable-length traversal — "everyone
within three hops of this name" — which has no good SQL form. The Cypher model it projects
into is in `storage/graph/migrations/0001_constraints.cypher`.

Every entity feature works without it.

## Offline and packaging rules

- No network calls at runtime. Ollama, if used, must be `127.0.0.1`.
- Heavy libraries are imported lazily inside adapters, so the CLI starts fast and slim builds work.
- `config/paths.py` resolves `config/`, `models/`, `data/` next to the exe when frozen.
  Prompts and migrations are bundled inside the exe as read-only resources.
