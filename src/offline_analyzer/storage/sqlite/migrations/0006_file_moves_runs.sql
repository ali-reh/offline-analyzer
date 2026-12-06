-- The organizer's undo log, made undoable (OA-22).
--
-- run_id   Groups the rows of one `organize apply`, so `organize undo` can find "the
--          last run". applied_at cannot do it: every row gets its own timestamp.
--          Nullable only because ALTER TABLE cannot add NOT NULL without a default;
--          the repository always sets it, and no rows were written before this.
-- status   pending before the file operation, done after it. Copying and moving
--          cannot be rolled back like a transaction, so a run killed half way must
--          leave a log that says which files actually reached the disk.
-- sha256   The file's hash when it was placed. Undo deletes a copy only if it is
--          still that file, never one a person has since edited.
--
-- strategy keeps its column and now means what the settings mean: copy or move.

ALTER TABLE file_moves ADD COLUMN run_id TEXT;
ALTER TABLE file_moves ADD COLUMN status TEXT NOT NULL DEFAULT 'pending';
ALTER TABLE file_moves ADD COLUMN sha256 TEXT;

-- One row per document per run; also the lookup key for mark_done / mark_undone,
-- since the integer id stays in the storage layer.
CREATE UNIQUE INDEX idx_file_moves_run_document ON file_moves(run_id, document_id);