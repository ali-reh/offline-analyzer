-- Substring search: what an editor's Find does. "vend" finds Vendor, vendors and
-- "Vending", with no `*` to type.
--
-- chunks_fts (0001) indexes whole words, so it cannot answer that. The trigram
-- tokenizer indexes every run of three characters, which lets a MATCH on "vend" find
-- it inside any word, and still rank by bm25.
--
-- What is indexed is oa_search_fold(text), not the raw text: Arabic letter forms
-- folded (إيجار and ايجار alike) and vowel marks dropped, exactly as Python compares
-- them (processing/cleaning.py: `matchable`). The function is registered on every
-- connection the app opens (storage/sqlite/database.py); a tool that writes chunks
-- through a bare sqlite3 shell would not have it, and nothing does.
--
-- Contentless: the text already lives in `chunks`, and a second copy would double
-- the largest table in the file. The search reads the text from `chunks`; this table
-- only answers "which rows", and with contentless_delete a row goes with a plain
-- DELETE. case_sensitive 0 (the default) folds case; "Match case" is applied after,
-- in Python, on the few rows that come back.

CREATE VIRTUAL TABLE chunks_trigram USING fts5(
    text,
    content = '',
    contentless_delete = 1,
    tokenize = 'trigram'
);

CREATE TRIGGER chunks_trigram_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_trigram(rowid, text) VALUES (new.seq, oa_search_fold(new.text));
END;
CREATE TRIGGER chunks_trigram_ad AFTER DELETE ON chunks BEGIN
    DELETE FROM chunks_trigram WHERE rowid = old.seq;
END;
CREATE TRIGGER chunks_trigram_au AFTER UPDATE OF text ON chunks BEGIN
    DELETE FROM chunks_trigram WHERE rowid = old.seq;
    INSERT INTO chunks_trigram(rowid, text) VALUES (new.seq, oa_search_fold(new.text));
END;

-- Everything already imported becomes searchable this way at once.
INSERT INTO chunks_trigram(rowid, text) SELECT seq, oa_search_fold(text) FROM chunks;

-- A saved search remembers Match case and Match whole word with its query: the same
-- words with and without them are different questions. JSON, like `filters`.
ALTER TABLE saved_searches ADD COLUMN match TEXT NOT NULL DEFAULT '{}';
