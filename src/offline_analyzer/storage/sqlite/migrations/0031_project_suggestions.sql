-- Smart suggestions (TF32): what the model suggests for a document, kept apart
-- from its values. Pending until the user accepts or dismisses one.
CREATE TABLE project_suggestions (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES fill_projects(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    key         TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL,
    proposed    TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  TEXT NOT NULL
);

CREATE INDEX idx_project_suggestions_project ON project_suggestions(project_id);
