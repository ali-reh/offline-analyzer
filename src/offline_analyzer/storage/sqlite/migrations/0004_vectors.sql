-- Vector index for semantic search (sqlite-vec).
--
-- The ticket calls this 0002_vectors.sql, but 0002 is already taken by
-- 0002_entities_keywords_rewrites.sql and migrations are applied and recorded by
-- filename, so it lands at 0004 instead.
--
-- Keyed on chunks.seq, which 0001_init.sql made an explicit INTEGER PRIMARY KEY so
-- VACUUM cannot renumber it. vec0 tables take no foreign keys, so nothing cascades
-- here: SemanticSearch replaces a document's vectors when it re-embeds, and its
-- queries join back to `chunks`, so a vector whose chunk has been deleted can never
-- surface as a result.
--
-- FLOAT[1024] is embeddings.dimensions from the shipped config. A vec0 table's width
-- is fixed at creation and cannot be altered, so changing that setting means dropping
-- this table and re-embedding; SemanticSearch checks the two agree and says so rather
-- than writing vectors of the wrong width.
--
-- This migration only runs where sqlite-vec is installed. Without it the file is
-- skipped and left unrecorded, so installing the `search` extra and re-running picks
-- it up.

CREATE VIRTUAL TABLE chunk_vectors USING vec0(
    chunk_seq INTEGER PRIMARY KEY,
    embedding FLOAT[1024] distance_metric=cosine
);
