-- Save: a checkpoint for a person's changes to a document's text.
--
-- Until now "undo" always went back to what the reader produced (0010, 0013), however
-- much work had been done since. Saving makes the changes so far permanent: the
-- page's `original_text` and `original_ocr_words` are cleared, so nothing before the
-- save can be put back, and the next change keeps the saved page as its own original.
-- Undo then goes back to the last save, never past it.
--
-- `saved_by` and `saved_at` say who saved the page as it stands, and when. Undoing
-- later changes restores them as the page's `corrected_by` and `corrected_at`: the
-- saved page was a person's work, and stays marked as such. NULL while never saved.

ALTER TABLE pages ADD COLUMN saved_by TEXT;
ALTER TABLE pages ADD COLUMN saved_at TEXT;
