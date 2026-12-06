-- The chat turn that made each file (Ali, 2026-11-05: "when restarting i dont want this
-- rectangle to be gone keep it"): a reopened chat shows the file under that answer.
ALTER TABLE chat_artifacts ADD COLUMN message_seq INTEGER;
CREATE INDEX IF NOT EXISTS idx_chat_artifacts_session ON chat_artifacts(session_id, message_seq);
