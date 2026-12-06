-- Files attached to one chat (Ali, 2026-11-03: a file added from the chat is "only
-- available for this chat and not for the whole app").
--
-- The file is read the way a document's source is -- the same extractors, OCR
-- included -- and its text is kept here, page by page, so the chat can answer from
-- it after a restart even when the file has moved. Nothing goes into the library:
-- no document row, no chunks, no index. Deleting the chat deletes its files' text.

CREATE TABLE chat_attachments (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    -- The file's name as shown on its chip, and where it was, to open it from a
    -- source link while it is still there.
    name        TEXT NOT NULL,
    path        TEXT NOT NULL,
    -- The text of each page, as a JSON list of strings, first page first.
    pages       TEXT NOT NULL,
    -- Why it could not be read, in plain words; NULL when it was.
    error       TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX idx_chat_attachments_session ON chat_attachments(session_id, created_at);
