CREATE TABLE web_libraries (
    library_id text PRIMARY KEY REFERENCES libraries(id),
    service_key text NOT NULL,
    created_by text NOT NULL REFERENCES users(id),
    request_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (service_key, created_by, request_id)
);
CREATE INDEX web_libraries_service_idx ON web_libraries(service_key);
