-- What each saved answer did, for measuring and, one day, training (trainplan.md
-- Phase 6).
--
-- The chat tables keep the question, the answer and its citations: enough to show a
-- conversation again, not enough to learn from it. The route the router chose is the
-- router's dataset; the rewritten question is the rewriter's; the passages retrieved
-- and then not cited are the retriever's hard negatives; the model, its settings and
-- the prompts' digests say which version of the app gave the answer; the latency says
-- what it cost. All of it is in the ChatTrace an answer fills, and was thrown away.
--
-- Separate tables, not more columns on chat_messages: forgetting what was gathered
-- is DELETE FROM chat_signals -- the passages go with it -- and the conversations
-- stay exactly as they were. Deleting a chat deletes its signals, through the
-- cascade from chat_messages.
--
-- Only answers that arrived are recorded: a stopped or failed answer is not saved as
-- a message, so it has no row here either.

CREATE TABLE chat_signals (
    -- The answer's own row in chat_messages.
    message_seq     INTEGER PRIMARY KEY REFERENCES chat_messages(seq) ON DELETE CASCADE,
    question        TEXT NOT NULL,      -- as asked
    rewritten       TEXT,               -- what a follow-up was searched as; NULL if asked outright
    intent          TEXT,               -- the router's call (chat_router.Intent)
    route_subject   TEXT,
    answer_path     TEXT NOT NULL,      -- document | library | router_rows
    model           TEXT NOT NULL,
    entities        TEXT NOT NULL,      -- JSON: the records sent with the passages, by name
    calls           TEXT NOT NULL,      -- JSON: each model call, its settings, size and ms
    params          TEXT NOT NULL,      -- JSON: the chat settings it was asked under
    scope           TEXT,               -- JSON: the filters, NULL for the whole library
    prompts         TEXT NOT NULL,      -- JSON: each prompt file's digest
    cited_ns        TEXT NOT NULL,      -- JSON: the passage numbers the answer cited
    latency_ms      INTEGER NOT NULL,
    -- A person's verdict, from the thumbs in the chat screen (Phase 7): 1 for up, -1
    -- for down, NULL until rated. The only negative signal there will be.
    rating          INTEGER CHECK (rating IN (-1, 1)),
    rated_at        TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX idx_chat_signals_rated ON chat_signals(rating) WHERE rating IS NOT NULL;

-- Every passage the answer was given, not only the ones it cited. Whole, as citations
-- are stored: a re-import rewrites a document's chunks, and a training example has to
-- keep the text the model actually read.
CREATE TABLE chat_signal_passages (
    message_seq     INTEGER NOT NULL REFERENCES chat_signals(message_seq) ON DELETE CASCADE,
    n               INTEGER NOT NULL,   -- its number in the prompt, [n]
    chunk_id        TEXT,
    document_id     TEXT NOT NULL,
    title           TEXT NOT NULL,
    page_start      INTEGER NOT NULL,
    page_end        INTEGER NOT NULL,
    similarity      REAL,               -- the meaning search's cosine, when it found it
    cited           INTEGER NOT NULL,   -- 1 when the answer cited it
    text            TEXT NOT NULL,
    PRIMARY KEY (message_seq, n)
);
