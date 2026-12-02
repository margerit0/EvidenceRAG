CREATE TABLE quick_answer_turns (
    id uuid PRIMARY KEY,
    created_by text NOT NULL REFERENCES users(id),
    library_id text NOT NULL REFERENCES libraries(id),
    previous_turn_id uuid,
    question text NOT NULL,
    result json NOT NULL,
    document_refs jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    feedback text CHECK (feedback IN ('incorrect_answer', 'unsupported_citation')),
    feedback_at timestamptz,
    UNIQUE (id, created_by, library_id),
    FOREIGN KEY (previous_turn_id, created_by, library_id)
        REFERENCES quick_answer_turns(id, created_by, library_id)
);
