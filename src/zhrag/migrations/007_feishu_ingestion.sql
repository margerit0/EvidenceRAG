ALTER TABLE directory_batches ADD COLUMN remote_kind text;
ALTER TABLE directory_batches ADD COLUMN remote_present jsonb NOT NULL DEFAULT '[]';
ALTER TABLE directory_files ADD COLUMN remote_format text;
ALTER TABLE directory_files ADD COLUMN remote_mounts jsonb;

CREATE TABLE feishu_sources (
    library_id text NOT NULL,
    source_id text NOT NULL,
    actor_id text NOT NULL REFERENCES users(id),
    app_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('wiki', 'drive')),
    root_token text NOT NULL,
    web_host text NOT NULL,
    interval_seconds integer NOT NULL CHECK (interval_seconds BETWEEN 60 AND 86400),
    next_check timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_checked timestamptz,
    last_batch text,
    checkpoint jsonb,
    lease_until timestamptz,
    attempt bigint NOT NULL DEFAULT 0,
    error text,
    error_step text,
    error_path text,
    isolated boolean NOT NULL DEFAULT false,
    access_rechecked boolean NOT NULL DEFAULT false,
    PRIMARY KEY (library_id, source_id),
    FOREIGN KEY (library_id, source_id) REFERENCES directory_sources(library_id, id),
    FOREIGN KEY (library_id, last_batch) REFERENCES directory_batches(library_id, id)
);
CREATE INDEX feishu_sources_due ON feishu_sources (next_check);

CREATE TABLE feishu_release_sources (
    library_id text NOT NULL,
    version text NOT NULL,
    source_id text NOT NULL,
    batch_id text NOT NULL,
    PRIMARY KEY (library_id, version, source_id),
    FOREIGN KEY (library_id, version) REFERENCES library_releases(library_id, version),
    FOREIGN KEY (library_id, source_id) REFERENCES feishu_sources(library_id, source_id),
    FOREIGN KEY (library_id, batch_id) REFERENCES directory_batches(library_id, id)
);

CREATE VIEW remote_ingestion_sources AS
    SELECT library_id, source_id, last_batch, isolated, 'github'::text AS kind FROM github_sources
    UNION ALL
    SELECT library_id, source_id, last_batch, isolated, 'feishu'::text AS kind FROM feishu_sources;
