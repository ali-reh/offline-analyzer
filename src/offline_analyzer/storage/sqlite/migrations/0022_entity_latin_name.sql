-- A name written in Arabic script, in Latin letters: "Sara Khalil" for سارة خليل.
--
-- An answer in English or French writes the name that way first, with the Arabic
-- after it. The documents never wrote it in Latin letters, so it is the model's
-- spelling, asked once and kept here; NULL until an answer has needed it. Not an
-- alias: aliases are how the documents write a name, and the resolver matches new
-- mentions against them.

ALTER TABLE entities ADD COLUMN latin_name TEXT;
