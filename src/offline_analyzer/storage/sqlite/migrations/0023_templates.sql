-- The template filler (template-filler-tasks.md, TF5): the template library, and the
-- projects that fill a template from the user's own files.
--
-- Files are not stored here. A template's copy lives in data/templates/<id>/ and a
-- project's sources and generated versions in data/projects/<id>/; these rows hold
-- their paths, relative to the data folder so moving the library (Settings) does not
-- break them, and their sha256.
--
-- Two different lifetimes. A template is never deleted, only archived: a project
-- started from it must always be able to reopen the exact file it was filled from, so
-- nothing here cascades from a template. A project owns everything it was given and
-- everything it produced, and deleting it takes all of that with it.

CREATE TABLE templates (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    -- CV, Contract, ... chosen by the user. NULL until one is chosen.
    category    TEXT,
    file_type   TEXT NOT NULL,              -- docx | pdf (FileType)
    archived    INTEGER NOT NULL DEFAULT 0, -- hidden from the list, never removed
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE INDEX idx_templates_updated ON templates(updated_at DESC);

-- One row per file of a template. A new version is added beside the others, never in
-- place of one. sha256 is not unique: "Duplicate" makes a second template from the
-- same file on purpose. An upload is checked against it before it is stored twice.
CREATE TABLE template_versions (
    id            TEXT PRIMARY KEY,
    template_id   TEXT NOT NULL REFERENCES templates(id),
    number        INTEGER NOT NULL,
    path          TEXT NOT NULL,
    sha256        TEXT NOT NULL,
    original_name TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE (template_id, number)
);

CREATE INDEX idx_template_versions_sha256 ON template_versions(sha256);

-- The fields found in one version (TF7) or edited in its profile (TF18), in the order
-- the template shows them. Where each one sits, and a table row's columns, are JSON:
-- they are read and written with the field, never queried on their own.
CREATE TABLE template_fields (
    seq          INTEGER PRIMARY KEY,
    version_id   TEXT NOT NULL REFERENCES template_versions(id) ON DELETE CASCADE,
    idx          INTEGER NOT NULL,
    key          TEXT NOT NULL,
    label        TEXT NOT NULL,
    kind         TEXT NOT NULL,             -- text | paragraph | date | list | table_row
    required     INTEGER NOT NULL DEFAULT 1,
    leave_blank  INTEGER NOT NULL DEFAULT 0,-- signed by hand: found, never filled
    columns      TEXT NOT NULL DEFAULT '[]',
    locations    TEXT NOT NULL DEFAULT '[]',
    UNIQUE (version_id, key)
);

-- Pinned to one template version by (template_id, number), so a later edit to the
-- template cannot change a project under the user, and a version a project uses
-- cannot disappear.
CREATE TABLE fill_projects (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    template_id      TEXT NOT NULL,
    template_version INTEGER NOT NULL,
    status           TEXT NOT NULL,         -- draft | ready | approved (TF11)
    style            TEXT,                  -- formal | neutral | concise; NULL until chosen
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    FOREIGN KEY (template_id, template_version)
        REFERENCES template_versions(template_id, number)
);

CREATE INDEX idx_fill_projects_template ON fill_projects(template_id, updated_at DESC);
CREATE INDEX idx_fill_projects_updated ON fill_projects(updated_at DESC);

-- What the user gave a project: a file (copied into the project's folder) or pasted
-- text. Extracted, never imported into the library (D4), so its pages are kept here,
-- as JSON. error says why a source could not be read; the row stays so the user
-- sees which one and why.
CREATE TABLE project_sources (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES fill_projects(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,              -- file | pasted
    name        TEXT NOT NULL,
    path        TEXT,                       -- NULL for pasted text
    sha256      TEXT,
    pages       TEXT NOT NULL DEFAULT '[]',
    error       TEXT,
    added_at    TEXT NOT NULL
);

CREATE INDEX idx_project_sources_project ON project_sources(project_id, added_at);

-- One row per field the project holds a value for. value and candidates are JSON:
-- text, a list of strings, or a table's rows. A found value names the source it came
-- from; removing that source sets source_id NULL, and the repository puts the value
-- back to missing in the same transaction, since a found value with no source is a
-- guess (FieldValue).
CREATE TABLE project_fields (
    project_id  TEXT NOT NULL REFERENCES fill_projects(id) ON DELETE CASCADE,
    key         TEXT NOT NULL,
    value       TEXT,
    status      TEXT NOT NULL,              -- found | missing | uncertain | user_entered
    candidates  TEXT NOT NULL DEFAULT '[]',
    source_id   TEXT REFERENCES project_sources(id) ON DELETE SET NULL,
    page        INTEGER,
    quote       TEXT,
    approved    INTEGER NOT NULL DEFAULT 0,
    locked      INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (project_id, key)
);

-- The guided conversation (TF10). seq is an explicit INTEGER PRIMARY KEY, as in
-- chat_messages, so the order of the conversation cannot be renumbered.
CREATE TABLE project_messages (
    seq           INTEGER PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES fill_projects(id) ON DELETE CASCADE,
    role          TEXT NOT NULL,            -- user | assistant
    content       TEXT NOT NULL,
    field_updates TEXT NOT NULL DEFAULT '[]',
    created_at    TEXT NOT NULL
);

CREATE INDEX idx_project_messages_project ON project_messages(project_id, seq);

-- Each generated document, with the values it was filled from as JSON, so two
-- versions can be compared field by field (TF20, TF26) without regenerating either.
CREATE TABLE project_versions (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES fill_projects(id) ON DELETE CASCADE,
    number      INTEGER NOT NULL,
    name        TEXT NOT NULL,
    path        TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    field_values TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL,
    UNIQUE (project_id, number)
);
