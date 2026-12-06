-- The user's own facts (TF29): saved from approved project values, offered to the
-- next project, edited and deleted from Settings. One row per key.
CREATE TABLE user_profile (
    key         TEXT PRIMARY KEY,
    label       TEXT NOT NULL,
    value       TEXT NOT NULL,              -- JSON: text, a list, or table rows
    updated_at  TEXT NOT NULL
);
