CREATE TABLE feishu_apps (
    library_id text NOT NULL REFERENCES libraries(id),
    app_id text NOT NULL CHECK (app_id ~ '^[A-Za-z0-9_-]{1,128}$'),
    encrypted_app_secret text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (library_id, app_id)
);

ALTER TABLE feishu_sources ADD COLUMN credential_app_id text;
ALTER TABLE feishu_sources ADD CONSTRAINT feishu_sources_app_fk
    FOREIGN KEY (library_id, credential_app_id) REFERENCES feishu_apps(library_id, app_id);
ALTER TABLE feishu_sources ADD CONSTRAINT feishu_sources_app_match
    CHECK (credential_app_id IS NULL OR credential_app_id = app_id);
