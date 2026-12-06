-- Per-word OCR confidence (Phase 2 #4).
--
-- pages.ocr_confidence is one number for a whole page, which answers "was this scan
-- any good" but not "which words should the UI underline". A page's words are always
-- read and written together, and are never queried across documents, so a JSON array
-- on the page is enough -- the same shortcut summaries.keywords and
-- entity_states.attributes already take.
--
-- NULL means the page was not OCR'd, or was read by an engine that reports no
-- per-word score. An empty array means it was read and produced no words.

ALTER TABLE pages ADD COLUMN ocr_words TEXT;   -- JSON: [{"text": ..., "confidence": ...}]
