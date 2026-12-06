-- Fixes from the review of OA-24/OA-25 and the substring index (0012).

-- --------------------------------------------------------------------------
-- Merge journal: what a merge moved, so an unmerge can put exactly that back
-- --------------------------------------------------------------------------
-- 0008 stamped every moved row with one `merged_from` column. Two things broke:
--
-- * Chained merges overwrote it. Merge M into K, then K into J, and M's rows were
--   re-stamped K; unmerging M found nothing, unmerging K took M's rows with it.
-- * A relation has two ends and one stamp, so after a chain nobody could say which
--   end to move back.
--
-- One row here per column value a merge changed. Unmerging M rewrites exactly the
-- columns listed under M back to M, wherever the row has travelled since. `merged_from`
-- stays on the rows as a note of the first merge that moved them, and is what an
-- unmerge falls back to for a merge recorded before this table existed.

CREATE TABLE entity_merge_moves (
    seq          INTEGER PRIMARY KEY,
    merged_id    TEXT NOT NULL,   -- the entity that was folded away
    table_name   TEXT NOT NULL,   -- mentions | entity_states | entity_relations | entity_aliases
    row_key      TEXT NOT NULL,   -- the row's id (entity_aliases: its seq)
    column_name  TEXT NOT NULL    -- entity_id | source_entity_id | target_entity_id
);

CREATE INDEX idx_entity_merge_moves_merged ON entity_merge_moves(merged_id);
CREATE INDEX idx_entity_merge_moves_row ON entity_merge_moves(table_name, row_key, column_name);

-- --------------------------------------------------------------------------
-- Which documents have been through the entity stage
-- --------------------------------------------------------------------------
-- `entities backfill` used "has any mentions" as its done-marker, so a document
-- that honestly names nobody -- a receipt, a scan of a form -- went back through the
-- model on every run. This records the run itself.
--
-- A deleted chunk takes its mentions with it (mentions.chunk_id cascades), so the
-- marker goes too: the document has lost evidence and belongs back in the queue.
-- Re-chunking that keeps unchanged chunks (ingest_service._chunk) deletes only the
-- ones that changed, and the correction path re-extracts those straight away.

CREATE TABLE entity_extractions (
    document_id   TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    extracted_at  TEXT NOT NULL
);

CREATE TRIGGER chunks_entity_extraction_ad AFTER DELETE ON chunks BEGIN
    DELETE FROM entity_extractions WHERE document_id = old.document_id;
END;

-- Every document that already has mentions went through the stage under the old rule.
INSERT INTO entity_extractions (document_id, extracted_at)
SELECT DISTINCT document_id, strftime('%Y-%m-%dT%H:%M:%fZ', 'now') FROM mentions;

-- --------------------------------------------------------------------------
-- Rebuild the substring index with accents folded
-- --------------------------------------------------------------------------
-- oa_search_fold (processing/cleaning.py: `matchable`) now drops precomposed accents
-- as well as separate marks, so "cafe" finds "Café" as chunks_fts always did. Rows
-- indexed before hold the accented form; re-fold all of them.

INSERT INTO chunks_trigram(chunks_trigram) VALUES ('delete-all');
INSERT INTO chunks_trigram(rowid, text) SELECT seq, oa_search_fold(text) FROM chunks;
