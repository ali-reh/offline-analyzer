-- When a person last changed a document in the library: a new category, a new
-- summary, saved text corrections, a finished review, a move by Organize.
--
-- Not modified_at: that is the file's own date on disk, which Organize files by year
-- and the date filter searches, and which a category change must not move. NULL
-- until the first change; the import's own writes do not set it, or every document
-- would read as changed the day it was imported.

ALTER TABLE documents ADD COLUMN changed_at TEXT;
