CREATE TABLE users (
    id text PRIMARY KEY,
    username text UNIQUE NOT NULL,
    password_hash text NOT NULL,
    is_admin boolean NOT NULL DEFAULT false,
    enabled boolean NOT NULL DEFAULT true
);

CREATE TABLE libraries (
    id text PRIMARY KEY,
    name text NOT NULL,
    all_users boolean NOT NULL DEFAULT false
);

CREATE TABLE library_members (
    user_id text NOT NULL REFERENCES users(id),
    library_id text NOT NULL REFERENCES libraries(id),
    PRIMARY KEY (user_id, library_id)
);

CREATE TABLE sessions (
    token_hash text PRIMARY KEY,
    user_id text NOT NULL REFERENCES users(id),
    expires_at timestamptz NOT NULL
);
CREATE INDEX sessions_user ON sessions(user_id);

CREATE TABLE audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id text,
    subject_user_id text,
    action text NOT NULL,
    resource_type text NOT NULL,
    resource_id text,
    library_id text,
    result text NOT NULL CHECK (result IN ('success', 'denied', 'failed')),
    request_id text NOT NULL
);
CREATE INDEX audit_actor ON audit_events(actor_id, id DESC);
CREATE INDEX audit_subject ON audit_events(subject_user_id, id DESC);
CREATE INDEX audit_library ON audit_events(library_id, id DESC);
CREATE INDEX audit_resource ON audit_events(resource_type, resource_id, id DESC);

CREATE TABLE runs (
    id text PRIMARY KEY,
    created_by text NOT NULL REFERENCES users(id),
    library_id text NOT NULL REFERENCES libraries(id),
    create_key text NOT NULL,
    request text NOT NULL,
    schema_version integer NOT NULL,
    query text NOT NULL,
    model text NOT NULL,
    profile text NOT NULL,
    snapshot text NOT NULL,
    settings text NOT NULL,
    status text NOT NULL,
    reason text NOT NULL DEFAULT '',
    version integer NOT NULL,
    epoch bigint NOT NULL DEFAULT 0,
    owner text,
    lease_until double precision,
    active_seconds double precision NOT NULL DEFAULT 0,
    charged_at double precision,
    created_at double precision NOT NULL,
    updated_at double precision NOT NULL,
    wait_id text,
    clarification text NOT NULL DEFAULT '',
    supplements text NOT NULL DEFAULT '[]',
    response text,
    next_seq bigint NOT NULL DEFAULT 1,
    UNIQUE (created_by, create_key)
);
CREATE INDEX runs_creator ON runs(created_by, created_at DESC);
CREATE INDEX runs_pending ON runs(created_at) WHERE status IN ('queued', 'resuming');
CREATE INDEX runs_leased ON runs(lease_until) WHERE owner IS NOT NULL;

CREATE TABLE checkpoints (
    run_id text PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    schema_version integer NOT NULL,
    boundary text NOT NULL,
    payload text NOT NULL,
    revision bigint NOT NULL DEFAULT 1
);

CREATE TABLE events (
    run_id text REFERENCES runs(id) ON DELETE CASCADE,
    seq bigint,
    schema_version integer NOT NULL,
    kind text NOT NULL,
    payload text NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE attempts (
    id text PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    schema_version integer NOT NULL,
    epoch bigint NOT NULL,
    kind text NOT NULL,
    status text NOT NULL,
    started_at double precision NOT NULL,
    ended_at double precision,
    result text,
    error text
);
CREATE INDEX attempts_run ON attempts(run_id, started_at, id);

CREATE TABLE commands (
    run_id text REFERENCES runs(id) ON DELETE CASCADE,
    request_id text,
    request text NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
