-- A file attached in a chat goes with the message it was sent with (Ali, 2026-11-03:
-- "the attachment is for the request, not the whole chat", and it can still be
-- talked about in later messages of that chat).
--
-- NULL while the file waits over the question box, not sent yet; then the user
-- message's seq. The chip is shown in that message, and the answer to it is told
-- these files came with the question.

ALTER TABLE chat_attachments ADD COLUMN message_seq INTEGER;
