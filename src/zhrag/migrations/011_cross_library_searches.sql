CREATE TABLE cross_library_searches (
    id uuid PRIMARY KEY,
    created_by text NOT NULL REFERENCES users(id),
    query text NOT NULL,
    libraries jsonb NOT NULL,
    hits jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
