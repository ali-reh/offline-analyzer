-- Approval before generation (TF11). A project is draft while a required field is
-- missing or uncertain, ready once none is, and approved when the user says so.
-- Changing anything after approval sets it back to ready; reopened_by says what
-- changed -- a field's key, "style", or a removed source's name -- so the user is
-- told why they have to approve again. NULL while nothing has undone an approval.

ALTER TABLE fill_projects ADD COLUMN reopened_by TEXT;
