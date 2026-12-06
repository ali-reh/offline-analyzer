-- Entities move into SQLite as the system of record (ADR-0002, supersedes ADR-0001),
-- plus three additions from the schema review: summary review flags, normalised
-- keywords, and document rewrites (OA-52).
--
-- Neo4j keeps the same model and is now derived: it is rebuilt from these tables and
-- may be absent. Column names follow core/models.py, not the Cypher property names.

-- --------------------------------------------------------------------------
-- Entities
-- --------------------------------------------------------------------------

CREATE TABLE entities (
    id              TEXT PRIMARY KEY,
    entity_type     TEXT NOT NULL,
    canonical_name  TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    -- nlp/resolution.py resolves by exact/alias match within a type before it
    -- creates anything, so one (type, name) is already assumed to be one entity.
    -- This makes that assumption enforceable and the lookup an index hit.
    -- Trade-off: two different people with identical names cannot be split later
    -- without a migration. That is the resolver's behaviour today, not a new limit.
    UNIQUE (entity_type, canonical_name)
);

CREATE INDEX idx_entities_type ON entities(entity_type);

-- SQLite has no array type, so Entity.aliases becomes rows. The canonical name is
-- stored here too (is_canonical = 1) so that one index covers name search over both,
-- mirroring the Cypher `FOR (e:Entity) ON EACH [e.canonical_name, e.aliases]`.
CREATE TABLE entity_aliases (
    seq           INTEGER PRIMARY KEY,   -- rowid alias for entity_names_fts
    entity_id     TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    alias         TEXT NOT NULL,
    is_canonical  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (entity_id, alias)
);

CREATE INDEX idx_entity_aliases_entity ON entity_aliases(entity_id);
CREATE INDEX idx_entity_aliases_alias ON entity_aliases(alias);

-- Name search. Same external-content pattern and tokenizer as chunks_fts: the
-- diacritics setting is what makes Arabic spellings match each other.
CREATE VIRTUAL TABLE entity_names_fts USING fts5(
    alias,
    content='entity_aliases',
    content_rowid='seq',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER entity_aliases_ai AFTER INSERT ON entity_aliases BEGIN
    INSERT INTO entity_names_fts(rowid, alias) VALUES (new.seq, new.alias);
END;
CREATE TRIGGER entity_aliases_ad AFTER DELETE ON entity_aliases BEGIN
    INSERT INTO entity_names_fts(entity_names_fts, rowid, alias)
        VALUES ('delete', old.seq, old.alias);
END;
CREATE TRIGGER entity_aliases_au AFTER UPDATE ON entity_aliases BEGIN
    INSERT INTO entity_names_fts(entity_names_fts, rowid, alias)
        VALUES ('delete', old.seq, old.alias);
    INSERT INTO entity_names_fts(rowid, alias) VALUES (new.seq, new.alias);
END;

-- --------------------------------------------------------------------------
-- Mentions: one occurrence of an entity in one chunk
-- --------------------------------------------------------------------------

CREATE TABLE mentions (
    id           TEXT PRIMARY KEY,
    entity_id    TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    -- Derivable from chunk_id, kept because "documents mentioning X" is the hottest
    -- entity query and this saves the join. Writers must keep it consistent with
    -- the chunk's own document_id.
    document_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id     TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    text         TEXT NOT NULL,          -- the surface form actually found
    page         INTEGER,
    char_start   INTEGER,                -- offsets into chunks.text, for highlighting
    char_end     INTEGER,
    confidence   REAL NOT NULL DEFAULT 1.0,
    attributes   TEXT NOT NULL DEFAULT '{}',   -- JSON object
    -- Backstop against double extraction. NULLs compare distinct in SQLite, so this
    -- only bites when offsets are present; re-running a document should still delete
    -- its mentions first, the way re-chunking does.
    UNIQUE (entity_id, chunk_id, char_start)
);

CREATE INDEX idx_mentions_entity ON mentions(entity_id);
CREATE INDEX idx_mentions_document ON mentions(document_id);
CREATE INDEX idx_mentions_chunk ON mentions(chunk_id);

-- --------------------------------------------------------------------------
-- Entity states: bi-temporal history
-- --------------------------------------------------------------------------
--   valid_from / valid_to : when the fact was true in the world
--   recorded_at           : when this system learned it
-- Superseded states are never deleted; valid_to is set and supersedes_id links the
-- chain, so the whole timeline stays queryable. supersedes_id is the SQL form of the
-- Cypher :NEXT chain, pointing backwards because the new row knows what it replaces.

CREATE TABLE entity_states (
    id                  TEXT PRIMARY KEY,
    entity_id           TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    attributes          TEXT NOT NULL DEFAULT '{}',   -- JSON object, not one fixed column
    valid_from          TEXT,
    valid_to            TEXT,
    recorded_at         TEXT NOT NULL,
    supersedes_id       TEXT REFERENCES entity_states(id) ON DELETE SET NULL,
    source_document_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    -- Chunk-level evidence: the UI shows the sentence a claim came from.
    source_chunk_id     TEXT REFERENCES chunks(id) ON DELETE SET NULL,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);

CREATE INDEX idx_entity_states_entity ON entity_states(entity_id, valid_from);
-- "What is true now" is the most common read, so it gets its own partial index.
CREATE INDEX idx_entity_states_open ON entity_states(entity_id) WHERE valid_to IS NULL;
CREATE INDEX idx_entity_states_document ON entity_states(source_document_id);

-- --------------------------------------------------------------------------
-- Entity relations
-- --------------------------------------------------------------------------

CREATE TABLE entity_relations (
    id                  TEXT PRIMARY KEY,
    source_entity_id    TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    target_entity_id    TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relation_type       TEXT NOT NULL,
    valid_from          TEXT,
    valid_to            TEXT,
    confidence          REAL NOT NULL DEFAULT 1.0,
    source_document_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    recorded_at         TEXT NOT NULL,
    CHECK (source_entity_id <> target_entity_id),
    -- The same claim from the same document is one edge; the same claim from two
    -- documents is two rows, because provenance is per document.
    UNIQUE (source_entity_id, target_entity_id, relation_type, valid_from, source_document_id)
);

CREATE INDEX idx_entity_relations_source ON entity_relations(source_entity_id);
CREATE INDEX idx_entity_relations_target ON entity_relations(target_entity_id);
CREATE INDEX idx_entity_relations_document ON entity_relations(source_document_id);

-- --------------------------------------------------------------------------
-- Summaries: review state (Phase 2 #12)
-- --------------------------------------------------------------------------
-- ALTER TABLE ADD COLUMN cannot carry a CHECK in SQLite, and a table rebuild is not
-- worth it for a flag that already has NOT NULL DEFAULT 0. Treat 0/1 as the contract.

ALTER TABLE summaries ADD COLUMN needs_review INTEGER NOT NULL DEFAULT 0;
ALTER TABLE summaries ADD COLUMN confidence REAL;   -- NULL for summaries written before this

CREATE INDEX idx_summaries_needs_review ON summaries(needs_review) WHERE needs_review = 1;

-- --------------------------------------------------------------------------
-- Keywords: normalised, so "other documents with this keyword" is an index hit
-- --------------------------------------------------------------------------
-- summaries.keywords (JSON) stays for now as the writer's shortcut and is backfilled
-- below. Once SqliteSummaryRepository writes both, a later migration drops it.
-- NOCASE folds ASCII only; Arabic case-folding is a non-issue, but Arabic spelling
-- variants still need normalisation upstream in nlp/normalization.py.

CREATE TABLE keywords (
    id       INTEGER PRIMARY KEY,
    keyword  TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE document_keywords (
    document_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    keyword_id   INTEGER NOT NULL REFERENCES keywords(id) ON DELETE CASCADE,
    PRIMARY KEY (document_id, keyword_id)
);

-- The primary key serves document -> keywords; this serves the reverse.
CREATE INDEX idx_document_keywords_keyword ON document_keywords(keyword_id);

INSERT OR IGNORE INTO keywords (keyword)
SELECT DISTINCT TRIM(je.value)
FROM summaries, json_each(summaries.keywords) AS je
WHERE TRIM(je.value) <> '';

INSERT OR IGNORE INTO document_keywords (document_id, keyword_id)
SELECT s.document_id, k.id
FROM summaries s
JOIN json_each(s.keywords) AS je
JOIN keywords k ON k.keyword = TRIM(je.value);

-- --------------------------------------------------------------------------
-- Document rewrites (OA-52 / Phase 2 #13b)
-- --------------------------------------------------------------------------
-- The other meaning of "reorganise": the document's own writing, restructured.
-- One-to-many, because a document can be rewritten again by a different model.

CREATE TABLE document_rewrites (
    id               TEXT PRIMARY KEY,
    document_id      TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    structured_text  TEXT NOT NULL,
    language         TEXT,
    model            TEXT NOT NULL,      -- provenance, same reason as summaries.model
    created_at       TEXT NOT NULL
);

CREATE INDEX idx_document_rewrites_document ON document_rewrites(document_id, created_at DESC);
