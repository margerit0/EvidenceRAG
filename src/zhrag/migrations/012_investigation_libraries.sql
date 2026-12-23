CREATE TABLE investigation_libraries (
    run_id text NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    library_id text NOT NULL REFERENCES libraries(id),
    snapshot text NOT NULL,
    library_release text,
    PRIMARY KEY (run_id, library_id)
);
CREATE INDEX investigation_libraries_library ON investigation_libraries(library_id, run_id);
INSERT INTO investigation_libraries (run_id, library_id, snapshot, library_release)
SELECT id, library_id, snapshot, library_release FROM runs;
