-- Saved searches (OA-27).
--
-- The design's "Save this search" button, given somewhere to put things. A saved
-- search stores the *question*, never the answer: query, mode and filters, so
-- running it next month searches the library as it is then. Storing result ids
-- would turn a saved search into a stale bookmark that quietly stops matching
-- documents imported since.
--
-- Shipped in the first version rather than deferred (backlog open decision 2): the
-- storage is one table and the screen already has the button.

CREATE TABLE saved_searches (
    id          TEXT PRIMARY KEY,
    -- What a person typed to name it. UNIQUE and NOCASE because re-saving under a
    -- name you already used means "update that one", not "keep two called Contracts".
    -- NOCASE folds ASCII only; Arabic has no case, so this is the same rule as
    -- `keywords.keyword`.
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    query       TEXT NOT NULL,
    mode        TEXT NOT NULL DEFAULT 'hybrid',   -- keyword | semantic | hybrid
    -- SearchFilters as JSON rather than six columns. The filter bar is still growing
    -- (the design lists type, category, language, status and a date range), and a
    -- column per filter would make every new one a migration. Nothing queries inside
    -- this: it is read back whole and handed to SearchService.
    filters     TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL
);

-- The Search screen lists these newest first, and there is no other read.
CREATE INDEX idx_saved_searches_created ON saved_searches(created_at DESC);
