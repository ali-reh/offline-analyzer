-- The documents' tables kept as rows, and the day each document is dated, so that a
-- question whose answer is every row of a period ("who took part between 2010 and
-- 2015?") is read from all of them and not from the eighteen passages a search sends
-- (Ali, 2026-11-11: "each question can return thousands of names").
CREATE TABLE IF NOT EXISTS record_documents (
    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    day         TEXT,            -- the day the document is dated, ISO; NULL when it gives none
    head        TEXT NOT NULL,   -- its title and opening lines, folded: "in Saida" is looked for here
    indexed_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_record_documents_day ON record_documents(day);

CREATE TABLE IF NOT EXISTS record_tables (
    id          INTEGER PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page        INTEGER NOT NULL,
    position    INTEGER NOT NULL,   -- which table of the page, from 1
    header      TEXT NOT NULL,      -- JSON list, as the document writes it
    kind        TEXT NOT NULL       -- the header folded: tables with the same columns are one kind
);
CREATE INDEX IF NOT EXISTS idx_record_tables_document ON record_tables(document_id);
CREATE INDEX IF NOT EXISTS idx_record_tables_kind ON record_tables(kind);

CREATE TABLE IF NOT EXISTS record_rows (
    table_id INTEGER NOT NULL REFERENCES record_tables(id) ON DELETE CASCADE,
    row      INTEGER NOT NULL,      -- from 1, under the header
    day      TEXT,                  -- the row's own date when a cell is one, else the document's
    cells    TEXT NOT NULL,         -- JSON list, as the document writes them
    PRIMARY KEY (table_id, row)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_record_rows_day ON record_rows(day);

-- A cell of a few words (a name, a place, an office), folded, to find the rows that
-- hold what a question names.
CREATE TABLE IF NOT EXISTS record_cells (
    value    TEXT NOT NULL,
    table_id INTEGER NOT NULL REFERENCES record_tables(id) ON DELETE CASCADE,
    row      INTEGER NOT NULL,
    col      INTEGER NOT NULL,
    PRIMARY KEY (value, table_id, row, col)
) WITHOUT ROWID;
