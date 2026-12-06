-- Multi-template workflows (TF31): projects filled from one set of facts -- a CV
-- and its cover letter -- share a workflow id. NULL for a project on its own.
ALTER TABLE fill_projects ADD COLUMN workflow_id TEXT;
CREATE INDEX idx_fill_projects_workflow ON fill_projects(workflow_id);
