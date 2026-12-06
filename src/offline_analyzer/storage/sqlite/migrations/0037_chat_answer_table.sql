-- The list an answer was (ChatAnswer.table), kept with the message: a reopened chat shows
-- the same table of names, not only the opening of it that the text holds.
ALTER TABLE chat_messages ADD COLUMN answer_table TEXT;
