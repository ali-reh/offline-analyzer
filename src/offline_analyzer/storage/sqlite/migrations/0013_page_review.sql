-- A person reviewing a page word by word (the Documents screen's review).
--
-- 0010 kept the reader's text when a page was first corrected, and cleared the page's
-- per-word confidences. That made fixing one word erase the doubts about every other
-- word on the page, and made "undo" unable to bring them back. Corrections now keep
-- the words they did not touch; this keeps what the OCR said about every word,
-- written with `original_text` on the page's first change, so undoing the change
-- restores the doubts along with the text.
--
-- NULL for pages changed before this migration: their confidences were already gone.

ALTER TABLE pages ADD COLUMN original_ocr_words TEXT;
