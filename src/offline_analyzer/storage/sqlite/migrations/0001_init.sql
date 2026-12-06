CREATE TABLE documents (
    id           TEXT PRIMARY KEY,
    path         TEXT NOT NULL,
    sha256       TEXT NOT NULL UNIQUE,
    file_type    TEXT NOT NULL,
    size_bytes   INTEGER NOT NULL,
    modified_at  TEXT NOT NULL,
    title        TEXT,
    language     TEXT,
    category     TEXT,
    status       TEXT NOT NULL,
    error        TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX idx_documents_status ON documents(status);
CREATE INDEX idx_documents_category ON documents(category);

CREATE TABLE pages (
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    number          INTEGER NOT NULL,
    text            TEXT NOT NULL,
    ocr_used        INTEGER NOT NULL DEFAULT 0,
    ocr_confidence  REAL,
    PRIMARY KEY (document_id, number)
);

-- seq is an explicit INTEGER PRIMARY KEY (rowid alias) so VACUUM cannot renumber it;
-- chunks_fts and the sqlite-vec table key on it.
CREATE TABLE chunks (
    seq          INTEGER PRIMARY KEY,
    id           TEXT NOT NULL UNIQUE,
    document_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    idx          INTEGER NOT NULL,
    text         TEXT NOT NULL,
    page_start   INTEGER NOT NULL,
    page_end     INTEGER NOT NULL,
    token_count  INTEGER NOT NULL,
    UNIQUE (document_id, idx)
);

CREATE TABLE summaries (
    document_id  TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    short        TEXT NOT NULL,
    detailed     TEXT NOT NULL,
    keywords     TEXT NOT NULL DEFAULT '[]',   -- JSON array
    model        TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

-- Full-text index kept in sync with chunks by triggers.
CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text,
    content='chunks',
    content_rowid='seq',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.seq, new.text);
END;
CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.seq, old.text);
END;
CREATE TRIGGER chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.seq, old.text);
    INSERT INTO chunks_fts(rowid, text) VALUES (new.seq, new.text);
END;

-- Resumable pipeline: one row per (document, stage).
CREATE TABLE jobs (
    document_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    stage        TEXT NOT NULL,
    status       TEXT NOT NULL,              -- pending | running | done | failed
    attempts     INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (document_id, stage)
);

-- Undo log for the organizer.
CREATE TABLE file_moves (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id  TEXT NOT NULL REFERENCES documents(id),
    source       TEXT NOT NULL,
    destination  TEXT NOT NULL,
    strategy     TEXT NOT NULL,
    applied_at   TEXT NOT NULL,
    undone_at    TEXT
);
