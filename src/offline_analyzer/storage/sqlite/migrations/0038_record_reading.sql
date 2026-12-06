-- What is read of a document for the rows (services/records.py) grew: beside its tables,
-- a document written under headings -- a field report with "Facts", "Speeches",
-- "Incidents" -- is kept as one row of its own, a heading a column, so that "were there
-- incidents in 2015?" is read from every report and not from the passages a search sends
-- (Ali's test of the archive, 2026-11-11: answered "none", with ten in the reports).
-- `reading` says which reading of the documents a row was kept by: a document kept by an
-- earlier one is read again the next time the rows are asked for.
ALTER TABLE record_documents ADD COLUMN reading INTEGER NOT NULL DEFAULT 1;
