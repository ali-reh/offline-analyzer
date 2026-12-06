-- Key points, which the Documents and Overview screens show as their own list.
--
-- summarize_document.md returns them as a JSON array, the same shape summaries.keywords
-- already uses. Kept as a column rather than folded into `detailed` so the screen can
-- render a list without parsing prose back apart, and so an export can carry them.
--
-- NULL for summaries written before this, which is not the same as a document whose
-- summary genuinely had no key points ('[]').

ALTER TABLE summaries ADD COLUMN key_points TEXT;   -- JSON array
