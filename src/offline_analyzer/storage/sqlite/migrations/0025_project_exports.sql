-- What was exported from a project, where and when (TF13). The exported file is the
-- user's, outside the data folder, so path is absolute and the row is history: the
-- file may since have been moved or deleted, and that is not the app's to track.
-- Removing a project or a version takes its history with it.

CREATE TABLE project_exports (
    id             TEXT PRIMARY KEY,
    project_id     TEXT NOT NULL REFERENCES fill_projects(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    format         TEXT NOT NULL,           -- docx | pdf
    path           TEXT NOT NULL,
    exported_at    TEXT NOT NULL,
    FOREIGN KEY (project_id, version_number)
        REFERENCES project_versions(project_id, number) ON DELETE CASCADE
);

CREATE INDEX idx_project_exports_project ON project_exports(project_id, exported_at);
