ALTER TABLE quick_answer_turns
    ADD COLUMN correction_version text,
    ADD COLUMN correction_action text CHECK (correction_action IN ('source', 'parse', 'faq')),
    ADD COLUMN corrected_at timestamptz,
    ADD FOREIGN KEY (library_id, correction_version) REFERENCES library_releases(library_id, version);

CREATE INDEX quick_answer_feedback_queue ON quick_answer_turns (library_id, feedback_at DESC, id)
    WHERE feedback IS NOT NULL;

CREATE TABLE library_parse_corrections (
    library_id text NOT NULL REFERENCES libraries(id),
    source_key text NOT NULL,
    document_sha256 text NOT NULL,
    metadata_fingerprint text NOT NULL,
    parsed_result jsonb NOT NULL,
    PRIMARY KEY (library_id, source_key, document_sha256, metadata_fingerprint)
);
