CREATE TABLE directory_sources (
    library_id text NOT NULL REFERENCES libraries(id),
    id text NOT NULL,
    name text NOT NULL,
    PRIMARY KEY (library_id, id)
);

CREATE TABLE directory_batches (
    library_id text NOT NULL,
    id text NOT NULL,
    source_id text NOT NULL,
    actor_id text NOT NULL REFERENCES users(id),
    request_fingerprint text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (library_id, id),
    FOREIGN KEY (library_id, source_id) REFERENCES directory_sources(library_id, id)
);
CREATE INDEX directory_batches_recent ON directory_batches (library_id, actor_id, created_at DESC);

CREATE TABLE directory_files (
    library_id text NOT NULL,
    batch_id text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    path text NOT NULL,
    normalized_path text NOT NULL,
    size integer NOT NULL CHECK (size >= 0),
    original_sha256 text,
    status text NOT NULL DEFAULT 'awaiting_upload'
        CHECK (status IN ('awaiting_upload', 'queued', 'processing', 'ready', 'failed')),
    attempt integer NOT NULL DEFAULT 0,
    lease_until timestamptz,
    error text,
    parsed_text text,
    parser_version text,
    document_sha256 text,
    metadata_fingerprint text,
    chunks integer,
    PRIMARY KEY (library_id, batch_id, ordinal),
    UNIQUE (library_id, batch_id, normalized_path),
    FOREIGN KEY (library_id, batch_id) REFERENCES directory_batches(library_id, id),
    CHECK ((status = 'awaiting_upload') = (original_sha256 IS NULL)),
    CHECK ((status = 'processing') = (lease_until IS NOT NULL))
);
CREATE INDEX directory_files_queue ON directory_files (library_id, batch_id, ordinal)
    WHERE status IN ('queued', 'processing');
