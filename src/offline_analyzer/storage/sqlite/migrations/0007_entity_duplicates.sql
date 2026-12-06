-- Possible-duplicate entity pairs (OA-24).
--
-- The resolver merges what it is sure of and creates what is clearly new. What is
-- left over -- two entities that both matched one mention, or a name that landed
-- just under the bar -- is a question, and questions need somewhere to wait.
--
-- Kept rather than recomputed on demand, for one reason: a person's answer. "Keep
-- separate" is a judgement about two real people who happen to share a name, and a
-- catch-up run next week must not offer the pair again as though nobody had looked.

CREATE TABLE entity_duplicate_candidates (
    id          TEXT PRIMARY KEY,
    -- Ordered by the writer so (a, b) and (b, a) cannot both exist; see the UNIQUE
    -- below, which is what makes "already asked" a lookup rather than two lookups.
    entity_id   TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    other_id    TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    score       REAL NOT NULL,
    reason      TEXT NOT NULL,
    verdict     TEXT NOT NULL DEFAULT 'pending',   -- pending | merged | separate
    recorded_at TEXT NOT NULL,
    CHECK (entity_id <> other_id),
    CHECK (entity_id < other_id),
    UNIQUE (entity_id, other_id)
);

-- The review queue: "what is still waiting for me", which is the only read the
-- Entities screen makes of this table on open.
CREATE INDEX idx_entity_duplicates_pending
    ON entity_duplicate_candidates(recorded_at) WHERE verdict = 'pending';

-- --------------------------------------------------------------------------
-- Arabic name search: fold the indexed copy, not just the query
-- --------------------------------------------------------------------------
-- 0002 built entity_names_fts over entity_aliases.alias with
-- `remove_diacritics 2` and a comment saying that is what makes Arabic spellings
-- match each other. It is not: that setting only folds Latin, Greek and Cyrillic
-- marks. Measured on this SQLite build, with أحمد indexed, neither احمد (a plain
-- alef for a hamza carrier) nor أَحْمَد (the same word with harakat) matches it.
--
-- processing/cleaning.py already settled the pattern for chunks_fts: fold the copy
-- that is indexed and fold the query, never the text that is stored or shown. The
-- same applies here, so the index moves to a folded column the writer fills.
-- `alias` keeps the spelling the document used, which is what the UI shows.

ALTER TABLE entity_aliases ADD COLUMN alias_folded TEXT NOT NULL DEFAULT '';

-- Existing rows cannot be folded in SQL -- the mapping lives in Python. There are
-- none to fold on any build reaching this migration, and re-running the entities
-- stage rewrites them, so seeding with the raw alias is a safe floor rather than a
-- silent gap.
UPDATE entity_aliases SET alias_folded = alias WHERE alias_folded = '';

DROP TRIGGER entity_aliases_ai;
DROP TRIGGER entity_aliases_ad;
DROP TRIGGER entity_aliases_au;
DROP TABLE entity_names_fts;

CREATE VIRTUAL TABLE entity_names_fts USING fts5(
    alias_folded,
    content='entity_aliases',
    content_rowid='seq',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER entity_aliases_ai AFTER INSERT ON entity_aliases BEGIN
    INSERT INTO entity_names_fts(rowid, alias_folded) VALUES (new.seq, new.alias_folded);
END;
CREATE TRIGGER entity_aliases_ad AFTER DELETE ON entity_aliases BEGIN
    INSERT INTO entity_names_fts(entity_names_fts, rowid, alias_folded)
        VALUES ('delete', old.seq, old.alias_folded);
END;
CREATE TRIGGER entity_aliases_au AFTER UPDATE ON entity_aliases BEGIN
    INSERT INTO entity_names_fts(entity_names_fts, rowid, alias_folded)
        VALUES ('delete', old.seq, old.alias_folded);
    INSERT INTO entity_names_fts(rowid, alias_folded) VALUES (new.seq, new.alias_folded);
END;

INSERT INTO entity_names_fts(rowid, alias_folded) SELECT seq, alias_folded FROM entity_aliases;
