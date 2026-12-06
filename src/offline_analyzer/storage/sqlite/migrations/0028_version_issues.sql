-- Output checks (TF22): what reading a generated or exported file back found wrong
-- with it, as JSON. Shown in the project's checklist.
ALTER TABLE project_versions ADD COLUMN issues TEXT NOT NULL DEFAULT '[]';
