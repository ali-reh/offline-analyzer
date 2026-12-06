-- How far a rewrite was allowed to go (OA-52).
--
-- `document_rewrites` from 0002 records what a rewrite produced and which model made
-- it, but not how much licence that model was given. That matters here more than it
-- usually would: "how far may a rewrite go -- layout only, or renumbering clauses"
-- is an open business decision, and a rewritten contract nobody can trace back to a
-- level is a rewritten contract nobody can sign off.
--
-- Defaulted rather than backfilled: no rewrite exists yet on any build reaching this.

ALTER TABLE document_rewrites ADD COLUMN level TEXT NOT NULL DEFAULT 'tidy';
