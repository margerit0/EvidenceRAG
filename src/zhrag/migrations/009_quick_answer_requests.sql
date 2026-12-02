ALTER TABLE quick_answer_turns
    ADD COLUMN request_id uuid,
    ADD COLUMN top_k integer,
    ADD UNIQUE (created_by, request_id);
