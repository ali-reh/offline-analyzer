# The database, and why it looks like this

This explains the schema the app actually runs on: where it lives, what each table
is for, and the handful of decisions that look arbitrary until you know what they
protect. Read it with [`0001_init.sql`](../src/offline_analyzer/storage/sqlite/migrations/0001_init.sql)
open beside it, and `0002_entities_keywords_rewrites.sql` after it.

It closes with a comparison against the dbdiagram.io draft, table by table, so the
differences are concrete rather than a matter of taste.

## Where the schema lives

| Thing | File |
|---|---|
| Core schema | `src/offline_analyzer/storage/sqlite/migrations/0001_init.sql` |
| Entities, keywords, rewrites | `src/offline_analyzer/storage/sqlite/migrations/0002_entities_keywords_rewrites.sql` |
| Migration runner | `src/offline_analyzer/storage/sqlite/database.py` |
| Read/write code | `src/offline_analyzer/storage/sqlite/repositories.py` |
| Domain objects | `src/offline_analyzer/core/models.py` |
| Neo4j projection | `src/offline_analyzer/storage/graph/migrations/0001_constraints.cypher` |
| The two-store decision | `docs/adr/0001-sqlite-system-of-record-neo4j-optional.md` |
| Why entities are in SQLite | `docs/adr/0002-entities-in-sqlite-neo4j-derived.md` |

Migrations are **forward-only**. `migrate()` globs `migrations/*.sql` in sorted order,
skips any filename already listed in `schema_migrations`, and runs the rest — each
inside its own transaction, each recorded by filename on success.

Three consequences worth internalising:

1. **`0001_init.sql` is frozen.** Editing it changes nothing on any machine that has
   already run it. Every change is a new `0002_*.sql`, `0003_*.sql`, and so on.
2. **Filename order is apply order.** Number them.
3. **Every migration must be safe to run against a database with data in it.** There
   is no "drop and recreate" path; users have their own documents in there.

Two pragmas are set on every connection in `connect()`, and neither is visible in a
schema diagram:

- `journal_mode=WAL` — readers don't block the writer, so the UI can query while a
  folder is still importing.
- `foreign_keys=ON` — **SQLite ignores foreign keys unless you ask.** Every
  `ON DELETE CASCADE` below is inert without this line.

## Two stores, on purpose

The app ships as one offline `.exe`. Neo4j is a JVM server and cannot be embedded in
a Python executable, so if the core product needed it, the core product wouldn't run.

So SQLite holds everything the app needs to work — documents, pages, chunks,
summaries, both search indexes, job state, the undo log, **and entities**.

ADR 0001 originally put entities in Neo4j. ADR 0002 moved them, because requiring a
JVM server on a machine with the network off meant the entity features were, in
practice, off. The questions the product asks — "what was their title in 2019", "which
documents connect these two names" — are one or two hops, which is a join, not a
traversal.

Neo4j keeps the same model and the `GraphStore` port, and is now **derived**:
projected from the SQLite tables, rebuildable at any time, free to be absent. It earns
its place on deep or variable-length paths, which is a later feature.

The test of the split: with Neo4j absent, everything works. Because the projection is
rebuilt rather than merged, there is no dual-write consistency problem to solve.

## The SQLite tables

### `documents` — one row per file on disk

Identity is `sha256`, not `path`. It's the only `UNIQUE` column in the table, and
that's what makes re-importing a folder cheap: hash first, and if the hash is known,
skip everything else. The same file under two names is one document; a file that
moved is the same document at a new path.

`size_bytes` and `modified_at` are the cheap pre-filter *before* hashing — if
neither changed, there's no reason to read the file at all. They are also two of the
five filters the search screen needs.

`status` is a `DocumentStatus` (`discovered → extracted → chunked → summarized →
indexed → entities_extracted`, plus `failed`) and is indexed, because "show me
everything that failed" and "what still needs summarizing" are both hot queries.
`category` is indexed for the same reason. `error` holds the reason for `failed` —
a status with no explanation sends you to the log files, which for a desktop app
means sending you to the user.

`title`, `language` and `category` are nullable on purpose: they're inferred later
in the pipeline, and a document is a real row from the moment it's discovered.

### `pages` — extracted text, one row per page

```sql
PRIMARY KEY (document_id, number)
```

No surrogate id. A page has no identity of its own — it *is* page N of document D —
and the composite key makes a duplicate page structurally impossible instead of
merely unlikely. `WHERE document_id = ? ORDER BY number` also rides the primary key
index directly, so no secondary index is needed.

`ocr_used` records *how* the text was obtained: pulled from the file, or recognised
from an image. `ocr_confidence` is null when OCR wasn't used, and per-page when it
was. The UI underlines low-confidence text, so this drives real pixels.

### `chunks` — the unit of retrieval

This is the one table with a non-obvious design.

```sql
seq          INTEGER PRIMARY KEY,   -- rowid alias, never reused
id           TEXT NOT NULL UNIQUE,  -- uuid, used everywhere above storage
```

Two keys, deliberately:

- **`seq`** exists because FTS5 and sqlite-vec both join on an integer rowid. Declaring
  it `INTEGER PRIMARY KEY` makes it an explicit alias for the rowid, which pins it:
  `VACUUM` is allowed to renumber an *implicit* rowid, and if it did, every full-text
  and vector row would silently point at the wrong chunk. Nothing would error. Search
  would just start returning the wrong text. An explicit alias prevents it.
- **`id`** is the uuid everything above the storage layer uses. `SearchHit.chunk_id`
  is this, not `seq`. Integer keys never leave `storage/sqlite/`.

`page_start` / `page_end` — a chunk is a *token* window, so it routinely spans a page
boundary. Storing a range, not a page, is what lets a search hit say "page 4–5" and
lets the viewer jump to the right place. Storing a single `page_id` would be a lie
for any chunk that straddles a break.

`token_count` — chunks must fit in one embedding pass. `Settings._chunks_fit_embedding_pass`
validates `chunk_size_tokens` against `n_ctx`/`n_batch`/`n_ubatch` at startup for
exactly this reason; the stored count lets us verify per chunk rather than trust the
splitter.

`UNIQUE (document_id, idx)` — re-chunking a document must replace its chunks, not
add a second set. The repository deletes by `document_id` and re-inserts inside one
transaction; the constraint is what makes a bug there loud instead of silent.

### `summaries` — one row per document

```sql
document_id  TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE
```

The primary key *is* the foreign key, which makes this 1:1 and makes the write an
upsert (`ON CONFLICT(document_id) DO UPDATE`). Re-summarizing replaces; it can't
accumulate.

`short` and `detailed` are both stored because they're both produced — the map-reduce
summarizer generates a card line and a full summary in one pass, and re-running the
model to get the other length would be the single most expensive mistake in the app.

`model` and `created_at` are provenance. When we change the local model, every
summary written by the old one is identifiable and can be invalidated. Without those
two columns there is no answer to "which of these came from the model we replaced".

`keywords` is a JSON array — a deliberate shortcut, and the weakest part of the
current schema. See the note at the end.

### `chunks_fts` + three triggers — keyword search

```sql
CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text, content='chunks', content_rowid='seq',
    tokenize='unicode61 remove_diacritics 2'
);
```

`content='chunks'` makes it an **external-content** table: the text isn't duplicated,
FTS5 reads it back from `chunks` via `seq`. Half the disk, one copy of the truth.

The cost of external content is that FTS5 can't see writes to `chunks`, so the three
triggers (`chunks_ai`, `chunks_ad`, `chunks_au`) do it by hand. Deletes and updates
use the `INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', ...)`
form, which is FTS5's required way of retracting a row — a plain `DELETE` leaves the
index corrupt. If you add a column to `chunks` that should be searchable, all three
triggers change together.

`remove_diacritics 2` is the Unicode-aware setting. It's the reason Arabic text
matches with or without vowel marks, and it is not the default. This setting is a
feature requirement, not a formatting preference.

### `chunk_vectors` — semantic search *(not yet created)*

`search/semantic.py` names a sqlite-vec table `chunk_vectors`, keyed on `chunks.seq`
and queried by cosine distance. It doesn't exist yet — it arrives with Phase 2 #10,
as `0002_*.sql`, and it's the first real migration anyone on this project writes.

`search/hybrid.py` is already implemented and fuses the two rankings with Reciprocal
Rank Fusion (`score = Σ 1/(k + rank)`, k=60), which needs only the *ordering* from
each side — so BM25 scores and cosine distances never have to be made comparable.
That's why both indexes key on `seq`: fusion is a join on chunk identity.

### `jobs` — resumable pipeline

```sql
PRIMARY KEY (document_id, stage)
```

One row per *(document, stage)* — not one row per job run. That single choice is
what makes the pipeline resumable: the table is a grid of "where is every document
in every stage", so resuming after a crash is a query, not a replay log.

`attempts` supports retry limits so one corrupt PDF can't loop forever. `error` holds
the last failure. `updated_at` is the last transition — `created_at` would tell you
when a job was queued, which is exactly the thing nobody needs to know.

Because the primary key is natural, re-running a stage is an upsert and therefore
idempotent. Running the pipeline twice does no harm.

*Status: table exists, no repository yet — Phase 2 #7.*

### `file_moves` — the organizer's undo log

```sql
document_id  TEXT NOT NULL REFERENCES documents(id)   -- note: no cascade
```

**The missing `ON DELETE CASCADE` is the point.** Every other child table cascades.
This one must not: if a document row is deleted, the record that the app moved a
real file on the user's real disk has to survive, or undo becomes a lie. This is the
only table in the schema that outlives its parent.

`undone_at` is a nullable timestamp, not a boolean — null means "still applied", and
a value tells you when it was reversed. A boolean would answer half the question.

`strategy` is what was done to the file, `copy` or `move` (`OrganizeStrategy`), the
same values as `organizer.strategy` in the settings. Undo needs it: a copy is undone by
deleting the new file, a move by putting the file back.

`0006` added three columns. `run_id` groups the rows of one `organize apply`, so
`organize undo` can find the last run; `applied_at` cannot, since every row has its own
timestamp. `status` is `pending` before the file operation and `done` after it, because
copying and moving cannot be rolled back like a transaction, and a run killed half way
must still say which files reached the disk. `sha256` is the file's hash when it was
placed: undo deletes a copy only if it is still that file. `UNIQUE (run_id,
document_id)` means a document is placed at most once per run, and is also how the
repository addresses a row without exposing `id`. `id` is `INTEGER PRIMARY KEY AUTOINCREMENT` — here the
insertion order genuinely is the meaning, because undo runs newest-first, and
`AUTOINCREMENT` guarantees ids are never reused after a delete.

**Open question:** with `PRAGMA foreign_keys=ON` and no `ON DELETE` clause, deleting a
document that has `file_moves` rows fails with `FOREIGN KEY constraint failed`. The log
therefore blocks the delete rather than outliving it. Nothing deletes documents yet;
decide which behaviour is wanted before something does.

*Status: `SqliteFileMoveRepository`, `OrganizeService` and `organize plan | apply | undo` (OA-22).*

### `entities` + `entity_aliases` + `entity_names_fts` — who and what

`entities` is thin on purpose: an id, a type, a canonical name, and

```sql
UNIQUE (entity_type, canonical_name)
```

`nlp/resolution.py` already resolves by exact or alias match within a type before it
creates anything, so "one (type, name) is one entity" was an assumption the code made
silently. The constraint makes it enforceable and turns the resolver's lookup into an
index hit. The trade-off is real and worth knowing: two different people with the same
name cannot be split later without a migration. That is the resolver's behaviour today,
not a new limit imposed by the schema.

SQLite has no array type, so `Entity.aliases` becomes rows in `entity_aliases`. The
canonical name is stored there too, flagged `is_canonical = 1`, so a single index
covers search across both — the same thing the Cypher `ON EACH [e.canonical_name,
e.aliases]` does in one line.

`entity_names_fts` is the same external-content FTS5 pattern as `chunks_fts`, with the
same `remove_diacritics 2` tokenizer and the same three triggers. That setting is why
`Ahmad` finds `Áhmad Al-Máwla`, and why Arabic transliteration variants match each
other — which for these documents is the normal case, not the edge case.

### `mentions` — where an entity appears

One row per occurrence of an entity in one chunk. `char_start`/`char_end` are offsets
into `chunks.text`, which is what lets a mention be highlighted in place rather than
merely listed.

`document_id` is derivable from `chunk_id` and stored anyway. "Which documents mention
this entity" is the hottest entity query, and the denormalisation saves the join. The
cost is an invariant writers must maintain, which is why it is written down here.

### `entity_states` — history, on two timelines

The table that carries the entity-history feature.

```sql
valid_from / valid_to  -- when the fact was true in the world
recorded_at            -- when this system learned it
```

Two separate timelines, and both are needed. A document filed in 2026 can state a fact
that was true in 2019; "what was their title in 2019" and "when did we find out" are
different questions with different answers.

Superseded states are never deleted. `valid_to` is set and `supersedes_id` points at
the row that was replaced — the SQL form of the Cypher `:NEXT` chain, pointing
backwards because the new row is the one that knows what it replaces. The history is
append-only, so the whole timeline stays queryable.

`attributes` is a JSON object, not a fixed column. An entity state is whatever the
extractor found — a title, an address, a status — and a `role_or_title` column would
have fit exactly one of those.

`source_chunk_id` is evidence at chunk level, not document level, because the UI shows
the sentence a claim came from.

```sql
CREATE INDEX idx_entity_states_open ON entity_states(entity_id) WHERE valid_to IS NULL;
```

"What is true now" is the most common read, so it gets a partial index covering only
open states.

### `entity_relations` — connections, with provenance

Every property the Cypher `:RELATED` edge carries: `relation_type`, a validity window,
`confidence`, and `source_document_id`. Without the validity window this table would
list connections but could not date them, and entity history would not work.

The unique key includes `source_document_id`, so the same claim from two documents is
two rows. That is deliberate — provenance is per document, and two independent sources
for one fact is a signal worth keeping rather than collapsing.

`CHECK (source_entity_id <> target_entity_id)` because a self-relation is always a
resolution bug.

### `keywords` + `document_keywords` — the reverse index

`summaries.keywords` is a JSON array, which cannot answer "other documents with this
keyword" without reading every summary. The join table can.

Both exist for now: the JSON column stays as the writer's shortcut and was backfilled
into the join table by `0002`. Once `SqliteSummaryRepository` writes both, a later
migration drops the column. The primary key `(document_id, keyword_id)` serves document
→ keywords; `idx_document_keywords_keyword` serves the reverse.

`keyword` is `UNIQUE COLLATE NOCASE`, which folds `Budget` and `budget`. Note that
SQLite's `NOCASE` folds ASCII only — it does nothing for Arabic, where spelling
variants have to be normalised upstream in `nlp/normalization.py`.

### `entity_duplicate_candidates` — the review queue (OA-24)

The resolver merges what it is sure of and creates what is clearly new. What is left
over is a question: two entities that both cleared the bar for one mention, or a name
that landed between `ner.candidate_threshold` and `ner.match_threshold`. Those pairs
wait here with a `verdict` of `pending`, `merged` or `separate`.

Stored rather than recomputed for one reason: the answer. "Keep separate" is a
judgement about two real people who happen to share a name, and a catch-up run next
week must not offer the pair again as though nobody had looked. `entity_id < other_id`
is enforced by a `CHECK`, so `(a, b)` and `(b, a)` cannot both exist and "have we
already asked?" stays one lookup.

### Reversible merges — `merged_into` and `merged_from` (0008)

Merging two entities is the answer to 0007's duplicate queue, and the one entity
operation that can destroy evidence: fold two people together by mistake and their
mentions, history and connections are now one person's.

So a merge **moves rows rather than rewriting them**, and stamps each moved row with
`merged_from`. The merged entity's row survives, marked `merged_into`, so an id in an
old link still resolves. An unmerge is then a query — "give me back everything
stamped with this id" — rather than a restore from a backup nobody took.

Two consequences worth knowing:

- Reads filter on `merged_into IS NULL`. A merged entity must stop seeding the
  resolver, or the next document would resolve a name straight back onto the
  duplicate somebody just got rid of.
- A name the keeper already answers to is *not* moved, so an unmerge cannot take one
  of the keeper's own aliases away with it.

Searching a folded-away name still finds the person, because the merge moved that
name into the keeper's aliases. That is the point of keeping aliases at all.

### A correction to `entity_names_fts` (0007)

`0002` created this index over `entity_aliases.alias` with `remove_diacritics 2` and
a comment saying that setting is what makes Arabic spellings match each other. It is
not. That option folds Latin, Greek and Cyrillic marks only. Measured on this build:
with `أحمد` indexed, neither `احمد` (plain alef for a hamza carrier) nor `أَحْمَد`
(harakat) matches it.

`0007` moves the index onto a folded column, `entity_aliases.alias_folded`, which the
repository fills through `processing.cleaning`. This is the pattern `chunks_fts`
already uses: fold the copy that is indexed and fold the query, never the text that is
stored or shown. `alias` keeps the spelling the document used, which is what the UI
displays.

### `document_rewrites` — OA-52

The other meaning of "reorganise": not the file's location, but the document's own
writing, restructured. One-to-many, because a document can be rewritten again by a
different model, with `model` and `created_at` for the same provenance reason as
`summaries`.

### Templates and fill projects — 0023 (template filler, TF5)

The template filler's tables. Two lifetimes, kept apart on purpose.

**The library: `templates`, `template_versions`, `template_fields`.** A template is
never deleted, only `archived`, because a project must always be able to reopen the
exact file it was filled from. So nothing cascades from a template, and the schema
refuses to delete a version a project is pinned to. Each new file is a new
`template_versions` row numbered after the last, never a replacement. `sha256` is
indexed but not unique: an upload is checked against it before being stored twice,
and "Duplicate" deliberately makes a second template from the same file.
`template_fields` holds what the field reader found (TF7) or the profile changed
(TF18), in template order. A field's `locations` and a table row's `columns` are
JSON, since they are read and written with the field and never queried on their own.

**A project: `fill_projects` and what it owns.** A project is pinned to
`(template_id, template_version)` by a composite foreign key into
`template_versions(template_id, number)`. A later template edit cannot change it,
and it cannot point at a version that does not exist. Everything else cascades with
it:

- `project_sources`: files and pasted text, extracted but never imported into the
  library (D4). Their pages are JSON here. `error` keeps why a file could not be read.
- `project_fields`: one row per field key. `value` is JSON (text, a list of strings,
  or table rows). `source_id` is `ON DELETE SET NULL`, and the repository sends a
  *found* value back to missing in the same transaction as removing its source,
  because a found value with no source is a guess (`FieldValue` refuses one).
- `project_messages`: the guided conversation, ordered by an explicit `seq`, as in
  `chat_messages`.
- `project_versions`: each generated document, with the values it was filled from as
  JSON (`field_values`), so two versions compare field by field without
  regenerating either.

`fill_projects.status` is `draft`, `ready` or `approved` (TF11). Migration 0024 adds `reopened_by`: what undid the last approval, such as a field's key, `style`, or a removed source's name. The user is told why they have to approve again. It is `NULL` while nothing has.

Files are not stored here. The template copy lives in `data/templates/<id>/`, and a
project's sources and outputs in `data/projects/<id>/`. Paths are stored relative to
the data folder, so moving the library from Settings does not break them.

## The export snapshot — a second, smaller schema

`export --format sqlite` writes `data/output/export.sqlite`, which is **not** a copy
of this database. It holds three plain tables — `documents`, `summaries`, `chunks` —
and nothing operational: no `jobs`, no FTS shadow tables, no vectors, no
`schema_migrations`. What leaves the app is the finished result, so a colleague can
open it in any SQLite browser without meeting the pipeline's bookkeeping. `key_points`
and `keywords` travel as JSON arrays, as they do in `summaries` here.

The file is deleted and rebuilt on every export, because a snapshot is the whole
selection or none of it: appending one run's rows to the last run's would produce a
file that answers no question anyone asked.

*Status: all four formats and `export --format txt | jsonl | csv | sqlite` (OA-23).*

## Conventions

- **`NOT NULL` is the default posture.** A column is nullable only when null is a
  meaningful state: `error` (no failure), `ocr_confidence` (no OCR), `undone_at`
  (not undone), `title`/`language`/`category` (not yet inferred). Everywhere else
  the constraint means the application cannot write a half-built row.
- **Timestamps are ISO-8601 in `TEXT`, always UTC.** SQLite has no date or datetime
  type — `DATETIME` in a `CREATE TABLE` is just `NUMERIC` affinity with a misleading
  name. `_timestamp()` in `repositories.py` normalises to UTC on the way in;
  `datetime.fromisoformat` parses on the way out. ISO-8601 also sorts correctly as
  text, so `ORDER BY created_at` is a plain string sort.
- **Public ids are uuid hex in `TEXT`.** Generated in the domain layer
  (`Field(default_factory=_id)`), so an object is fully identified before it is
  saved and nothing needs a database round-trip to learn its own name.
- **Integer keys stay in the storage layer.** `seq` is an index-performance detail.
  It never appears in a domain model, a service signature, or the UI.
- **Cascades follow derivation.** Pages, chunks, summaries and jobs are *derived
  from* a document and cascade with it. `file_moves` describes something that
  happened in the world, and doesn't.

## The Neo4j projection

Neo4j holds the same model, rebuilt from the SQLite tables above. It is optional
(`graph.enabled`), behind the `GraphStore` port, and nothing depends on it.

```
(:Entity {id, type, canonical_name, aliases})
  -[:HAS_STATE]->(:EntityState {id, attributes_json, valid_from, valid_to, recorded_at})
  (:EntityState)-[:NEXT]->(:EntityState)          version chain, oldest -> newest
  (:EntityState)-[:EVIDENCED_BY]->(:Chunk)
(:Entity)-[:MENTIONED_IN {page, char_start, char_end, confidence}]->(:Document)
(:Entity)-[:RELATED {type, valid_from, valid_to, confidence, document_id}]->(:Entity)
```

The mapping is one to one, which is the point — the SQLite tables were designed to
carry the full model rather than a reduced copy, so the projection is a straight
translation and the decision stays reversible:

| SQLite | Cypher |
|---|---|
| `entity_aliases` rows | `Entity.aliases` array |
| `entity_states.supersedes_id` | `:NEXT` chain, reversed |
| `entity_states.source_chunk_id` | `:EVIDENCED_BY` |
| `mentions` | `:MENTIONED_IN` with its properties |
| `entity_relations` | `:RELATED` with its properties |
| `entity_names_fts` | the `entity_names` fulltext index |

Where Neo4j still wins is variable-length traversal — "everyone within three hops of
this name". That query has no good SQL form, and if it becomes a product requirement,
the projection is where it lands.

## What was merged from the draft

Three ideas were good, and all three are in `0002`:

1. **`summaries.needs_review`** — we had no such flag and Phase 2 #12 specifies the
   state. Added with `confidence` alongside it, since the same task calls for both.
   Note that SQLite cannot attach a `CHECK` through `ALTER TABLE ADD COLUMN`, and a
   full table rebuild is not worth it for a flag that already has `NOT NULL DEFAULT 0`.
2. **`keywords` + `document_keywords`** — added, and backfilled from the existing
   `summaries.keywords` JSON in the same migration.
3. **`document_rewrites`** — this is OA-52, which had no schema at all. Renamed
   `original_document_id` to `document_id` for consistency with every other table, and
   given `model` and `created_at` so a rewrite can say which model produced it.

What was left out: `users`, `posts` and `follows`, which are dbdiagram.io's demo
template rather than anyone's design — the Alice/Bob/Candice rows are the giveaway.
The app is a single-user offline executable and has no user concept anywhere in the
code.

## What is still missing

- **`chunk_vectors`** — the sqlite-vec table for semantic search (Phase 2 #10). It
  needs the extension loaded at migration time, which the runner does not do yet, so
  it is deliberately not in `0002`. This is the next migration someone writes.
- **Repositories for the entity tables** — `0002` creates them; the entities stage
  that fills them is Phase 2 #15 and #16.
- **Pruning orphan entities** — deleting a document cascades away its mentions and
  states, which can leave an entity with aliases but no evidence. That is an
  application concern, not a constraint. See the open note in ADR 0002.

## Appendix: the dbdiagram draft, table by table

The review record for the schema draft that prompted this merge. Its three good ideas
were taken (see below); this is what the rest of it would have cost, and it is here
because the reasoning is more useful than the verdict.

**`documents`** — missing `size_bytes`, `modified_at` (no cheap re-scan path, and no
date filter), `title`, `language`, `category` (three of the five search filters),
`error` (a failed document can't say why), and both indexes (`status`, `category`).
Adds `filename`, which is derivable from the path.

**`pages`** — missing `ocr_used`, and replaces `PRIMARY KEY (document_id, number)`
with a surrogate `id`, so nothing prevents two rows both claiming page 3 of the same
document. Its index on `document_id` is redundant with the composite key it removed.

**`chunks`** — missing `seq` (so FTS5 and sqlite-vec have nothing stable to key on,
and `VACUUM` can break both indexes silently), `page_start`/`page_end` (replaced by
a single `page_id`, which cannot describe a chunk that spans a page break — most of
them), `token_count`, and `UNIQUE (document_id, idx)` (re-ingesting duplicates every
chunk).

**`summaries`** — missing `short`/`detailed` as a pair (one `summary_text` means
re-running the model to get the other length), `model` and `created_at` (no
provenance, so no way to invalidate summaries after a model change), and the
`PRIMARY KEY (document_id)` that makes it 1:1 — the draft allows unlimited summary
rows per document. Its `category` duplicates `documents.category`.

**`jobs`** — has no `document_id` at all, and no foreign key. `id` + `job_type` +
`status` + `created_at` cannot answer "where is this document in the pipeline", which
is the only question the table exists to answer. Missing `stage`, `attempts`,
`error`, `updated_at`, and the natural primary key that makes re-runs idempotent.
Nothing here can resume.

**`file_moves`** — missing `strategy`; replaces `undone_at` with an `is_undone`
boolean, losing *when*; and **adds `ON DELETE CASCADE`**, which deletes the undo log
along with the document. That inverts the one deliberate non-cascade in the schema.

**Absent entirely** — `chunks_fts` and its three triggers (no keyword search, and no
`remove_diacritics 2`, so no Arabic matching), `chunk_vectors` (no semantic search,
therefore no hybrid), and `schema_migrations` (no versioning, so no account of how
the schema reaches a database that already exists).

**Cross-cutting** — `NOT NULL` appears three times in the file, and all three are on
`posts`/`follows`, which are dbdiagram's demo template. Every project column,
including every foreign key, is nullable. Timestamps are typed `DATETIME`/`DATE`,
which SQLite does not have.

**Against the entity model** — the draft had the right instinct (entities in SQLite)
and ADR 0002 agrees with it. But the four tables as drawn drop: `aliases` and the
name search index; `attributes_json` (one fixed `role_or_title` column instead of
arbitrary attributes); `recorded_at` and the `NEXT` chain (so the model is
single-timeline and unordered — **entity history, the headline feature, does not
work**); `EVIDENCED_BY` at chunk level (`source_document_id` points at a whole
document, so no sentence-level evidence); `char_start`/`char_end` on mentions (a
`snippet`, but no offsets, so no in-place highlighting); and on relations, every
property except the type — no validity window, no confidence, no provenance.

That is the difference between moving entities into SQLite and moving *the model* into
SQLite. `0002` does the second: bi-temporality, the supersedes chain, chunk-level
evidence, offsets, confidence, provenance and alias search all survive the move, which
is what keeps the Neo4j projection a straight translation.

Across the whole draft: roughly 20 columns, 6 constraints, 2 indexes and both search
indexes.
