-- Projects, artifacts and chat names (Ali, 2026-11-05: the chat "the same design as
-- Claude": projects, pinned projects, templates as artifacts, chats named by the AI).
--
-- A project is a set of chats with its own knowledge -- documents of the library -- and
-- instructions; a chat in it answers from its documents and follows its instructions.
-- Deleting a project keeps its chats (they go back to the recents) and its documents.

CREATE TABLE chat_projects (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    instructions  TEXT NOT NULL DEFAULT '',
    pinned        INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE chat_project_documents (
    project_id   TEXT NOT NULL REFERENCES chat_projects(id) ON DELETE CASCADE,
    document_id  TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    PRIMARY KEY (project_id, document_id)
);

ALTER TABLE chat_sessions ADD COLUMN project_id TEXT REFERENCES chat_projects(id) ON DELETE SET NULL;
-- Who named the chat: "question" (its first question, as before), "model" (the AI, from
-- its first exchange) or "user" (renamed by hand -- never named again).
ALTER TABLE chat_sessions ADD COLUMN title_source TEXT NOT NULL DEFAULT 'question';

-- What chats made: a template designed or changed and saved, a document made (a deck,
-- a report), a correlation report. Opened again from the Artifacts page.
CREATE TABLE chat_artifacts (
    id           TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    title        TEXT NOT NULL,
    -- The file it is, for a document or a report; NULL for a template.
    path         TEXT,
    template_id  TEXT,
    session_id   TEXT REFERENCES chat_sessions(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL
);

CREATE INDEX idx_chat_sessions_project ON chat_sessions(project_id, updated_at);
CREATE INDEX idx_chat_artifacts_created ON chat_artifacts(created_at);
