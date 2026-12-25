CREATE TABLE github_apps (
    library_id text NOT NULL REFERENCES libraries(id),
    app_id bigint NOT NULL CHECK (app_id BETWEEN 1 AND 9007199254740991),
    name text NOT NULL,
    fingerprint text NOT NULL,
    encrypted_private_key text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (library_id, app_id)
);

ALTER TABLE github_sources ADD COLUMN app_id bigint;
ALTER TABLE github_sources ADD CONSTRAINT github_sources_app_fk
    FOREIGN KEY (library_id, app_id) REFERENCES github_apps(library_id, app_id);
