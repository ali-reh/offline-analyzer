-- Version history (TF20): a version made by restoring an older one says which, so
-- the history can show it and the restore can be undone. NULL for a generated one.
ALTER TABLE project_versions ADD COLUMN restored_from INTEGER;
