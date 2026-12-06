-- Done on the Organize screen (OA-38): a person confirms the files are where they
-- belong. Every run applied until then becomes final -- not only the last, or Undo
-- would reach back to the one before -- and Undo last run has nothing left to take.
-- NULL while a row can still be undone.

ALTER TABLE file_moves ADD COLUMN finalized_at TEXT;
