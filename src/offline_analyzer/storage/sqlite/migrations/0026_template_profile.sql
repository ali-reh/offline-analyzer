-- A template version's profile (TF18): its sections, what each field expects, and
-- whether the user edited it. JSON, read and written whole with the version. NULL
-- until the version has been analysed.
ALTER TABLE template_versions ADD COLUMN profile TEXT;
