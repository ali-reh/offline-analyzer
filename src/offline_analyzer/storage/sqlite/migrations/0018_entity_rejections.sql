-- Entities a person deleted, remembered so they are not found again.
--
-- The extractor makes mistakes ("4500 USD" filed as a DATE), and the Entities screen
-- can now delete one. Deleting the row alone would not hold: the next import, or
-- `entities backfill`, reads the same text and recreates it. So the names are kept
-- here -- the canonical name and every alias, folded the way entity_aliases folds
-- them -- and the resolver drops a mention that matches one, as the "keep separate"
-- verdict keeps a duplicate from being offered again.

CREATE TABLE entity_rejections (
    entity_type  TEXT NOT NULL,
    name_folded  TEXT NOT NULL,   -- processing.cleaning.rejection_key(name)
    name         TEXT NOT NULL,   -- as it was written, for a person reading the list
    rejected_at  TEXT NOT NULL,
    PRIMARY KEY (entity_type, name_folded)
);
