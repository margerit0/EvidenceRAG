CREATE TABLE library_imports (
    library_id text NOT NULL,
    version text NOT NULL,
    actor_id text NOT NULL REFERENCES users(id),
    base_version text,
    base_generation bigint NOT NULL,
    request_fingerprint text NOT NULL,
    summary text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (library_id, version),
    FOREIGN KEY (library_id, version) REFERENCES library_releases(library_id, version),
    FOREIGN KEY (library_id, base_version) REFERENCES library_releases(library_id, version)
);
CREATE INDEX library_imports_pending ON library_imports
    (library_id, actor_id, base_generation, created_at DESC);
