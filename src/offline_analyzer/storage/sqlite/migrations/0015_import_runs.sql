-- The Overview's "last import" card (OA-37): one row per import, so it is still
-- there after a restart. The counts are how the run ended; a password entered
-- afterwards changes the document, not this record of what the run did.

CREATE TABLE import_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    files INTEGER NOT NULL,
    imported INTEGER NOT NULL,
    skipped INTEGER NOT NULL,
    needs_password INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    cancelled INTEGER NOT NULL DEFAULT 0
);
