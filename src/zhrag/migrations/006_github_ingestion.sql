ALTER TABLE directory_batches ADD COLUMN remote_commit text;
ALTER TABLE directory_batches ADD COLUMN collected_at timestamptz;
ALTER TABLE directory_batches ADD COLUMN remote_skipped jsonb NOT NULL DEFAULT '[]';
ALTER TABLE directory_files ADD COLUMN remote_blob text;
ALTER TABLE directory_files ADD COLUMN remote_url text;

CREATE TABLE github_sources (
    library_id text NOT NULL,
    source_id text NOT NULL,
    actor_id text NOT NULL REFERENCES users(id),
    installation bigint NOT NULL CHECK (installation > 0),
    repository_id bigint NOT NULL CHECK (repository_id > 0),
    owner text NOT NULL,
    repository text NOT NULL,
    branch text NOT NULL,
    directory text NOT NULL,
    interval_seconds integer NOT NULL CHECK (interval_seconds BETWEEN 60 AND 86400),
    next_check timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_checked timestamptz,
    last_batch text,
    pending_commit text,
    pending_batch text,
    lease_until timestamptz,
    attempt bigint NOT NULL DEFAULT 0,
    error text,
    isolated boolean NOT NULL DEFAULT false,
    access_rechecked boolean NOT NULL DEFAULT false,
    PRIMARY KEY (library_id, source_id),
    FOREIGN KEY (library_id, source_id) REFERENCES directory_sources(library_id, id),
    FOREIGN KEY (library_id, last_batch) REFERENCES directory_batches(library_id, id),
    FOREIGN KEY (library_id, pending_batch) REFERENCES directory_batches(library_id, id)
);
CREATE INDEX github_sources_due ON github_sources (next_check);

CREATE TABLE github_release_sources (
    library_id text NOT NULL,
    version text NOT NULL,
    source_id text NOT NULL,
    batch_id text NOT NULL,
    PRIMARY KEY (library_id, version, source_id),
    FOREIGN KEY (library_id, version) REFERENCES library_releases(library_id, version),
    FOREIGN KEY (library_id, source_id) REFERENCES github_sources(library_id, source_id),
    FOREIGN KEY (library_id, batch_id) REFERENCES directory_batches(library_id, id)
);
