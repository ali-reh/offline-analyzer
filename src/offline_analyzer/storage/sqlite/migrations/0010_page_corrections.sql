-- OCR corrections (OA-28).
--
-- The design underlines words the reader was unsure of. Without a write path those
-- underlines are decoration: they point at a mistake nobody can fix.
--
-- A correction replaces `pages.text` and keeps what was there in `original_text`, so
-- the machine's reading is never destroyed by a person's. That matters more here
-- than in most edits: the original is evidence of what the document actually says,
-- and a correction is somebody's opinion of it, however well founded.

-- NULL means "never corrected", so the text in `pages.text` is the original. Set on
-- the *first* correction only -- correcting a page twice must still recover the OCR
-- output, not the first correction, or "the original is recoverable" quietly stops
-- being true on the second edit.
ALTER TABLE pages ADD COLUMN original_text TEXT;

-- Who and when, both NULL until someone corrects the page. No foreign key: this app
-- has no user table, and the name is whatever the UI knows -- a Windows account, or
-- "unknown" on a shared machine.
ALTER TABLE pages ADD COLUMN corrected_by TEXT;
ALTER TABLE pages ADD COLUMN corrected_at TEXT;

-- "Which pages has somebody corrected" is how the UI badges a document and how a
-- reviewer finds their own edits. Partial, because corrected pages are the rare ones.
CREATE INDEX idx_pages_corrected
    ON pages(corrected_at) WHERE corrected_at IS NOT NULL;
