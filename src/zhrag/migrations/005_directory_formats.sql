ALTER TABLE directory_files
    ADD COLUMN revision_id text,
    ADD COLUMN parsed_result jsonb,
    ADD COLUMN cloud_job text,
    ADD COLUMN cloud_model text,
    ADD COLUMN next_attempt timestamptz NOT NULL DEFAULT 'epoch';

CREATE INDEX directory_files_revision ON directory_files (library_id, revision_id);

CREATE TABLE directory_ocr_budget (
    day date PRIMARY KEY,
    submitted integer NOT NULL CHECK (submitted >= 0)
);
