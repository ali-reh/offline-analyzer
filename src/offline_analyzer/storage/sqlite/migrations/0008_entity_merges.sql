-- Reversible entity merges (OA-25).
--
-- Merging two entities is the answer to the duplicate queue 0007 added, and it is
-- the one entity operation that can destroy evidence: fold two people together by
-- mistake and their mentions, history and connections are now one person's. So the
-- merge moves rows rather than rewriting them, and every row it moves remembers
-- where it came from.
--
-- That makes an unmerge a query -- "give me back everything stamped with this id" --
-- rather than a restore from a backup nobody took. The merged entity's row survives
-- too, marked with `merged_into`, so the id in an old link still resolves.

ALTER TABLE entities ADD COLUMN merged_into TEXT REFERENCES entities(id) ON DELETE SET NULL;

-- Partial, because the interesting rows are the few that were merged, and every
-- read of the entity list filters the merged ones out.
CREATE INDEX idx_entities_merged_into
    ON entities(merged_into) WHERE merged_into IS NOT NULL;

-- Which merge moved this row, NULL for rows that were never moved. Not a foreign
-- key to entities(id): the point is to survive, and ON DELETE CASCADE would erase
-- exactly the bookkeeping an unmerge needs.
ALTER TABLE mentions          ADD COLUMN merged_from TEXT;
ALTER TABLE entity_states     ADD COLUMN merged_from TEXT;
ALTER TABLE entity_relations  ADD COLUMN merged_from TEXT;
ALTER TABLE entity_aliases    ADD COLUMN merged_from TEXT;

CREATE INDEX idx_mentions_merged_from
    ON mentions(merged_from) WHERE merged_from IS NOT NULL;
CREATE INDEX idx_entity_states_merged_from
    ON entity_states(merged_from) WHERE merged_from IS NOT NULL;
CREATE INDEX idx_entity_relations_merged_from
    ON entity_relations(merged_from) WHERE merged_from IS NOT NULL;
