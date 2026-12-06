-- Chats that survive closing the app.
--
-- Task 6 kept the conversation in memory and said saving it could come later; this is
-- later. Without it, closing the window loses the thread, and a follow-up question
-- ("what about the other one?") has nothing to resolve against after a restart.
--
-- Two tables rather than one JSON blob per chat: the sidebar lists sessions without
-- reading any message, and appending a turn writes one row instead of rewriting the
-- whole conversation.

CREATE TABLE chat_sessions (
    id          TEXT PRIMARY KEY,
    -- Taken from the first question asked, so the list reads like the conversations
    -- rather than like a column of timestamps. NULL until the first turn.
    title       TEXT,
    created_at  TEXT NOT NULL,
    -- Moves with every turn: the list is ordered by it, so the chat someone is in
    -- the middle of stays at the top.
    updated_at  TEXT NOT NULL
);

CREATE INDEX idx_chat_sessions_updated ON chat_sessions(updated_at DESC);

-- seq is an explicit INTEGER PRIMARY KEY (rowid alias) so VACUUM cannot renumber it:
-- it is the order of the conversation, and a reordered chat is a different chat.
CREATE TABLE chat_messages (
    seq         INTEGER PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role        TEXT NOT NULL,              -- user | assistant
    content     TEXT NOT NULL,
    -- The passages an answer cited, as JSON, so a reopened chat still shows its
    -- source chips. Stored whole rather than as chunk ids: a chunk is rewritten on
    -- every re-import, and a citation has to keep pointing at what was actually said.
    -- NULL on a question, and on an answer that cited nothing.
    citations   TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX idx_chat_messages_session ON chat_messages(session_id, seq);
