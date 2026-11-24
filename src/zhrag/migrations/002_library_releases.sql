CREATE TABLE library_releases (
    library_id text NOT NULL REFERENCES libraries(id),
    version text NOT NULL,
    milvus_uri text NOT NULL,
    collection_name text NOT NULL,
    snapshot text NOT NULL,
    document_manifest text NOT NULL,
    sparse_index text NOT NULL,
    PRIMARY KEY (library_id, version),
    UNIQUE (library_id, snapshot),
    UNIQUE (milvus_uri, collection_name)
);

ALTER TABLE libraries
    ADD COLUMN active_release text,
    ADD COLUMN previous_release text,
    ADD COLUMN release_generation bigint NOT NULL DEFAULT 0,
    ADD FOREIGN KEY (id, active_release) REFERENCES library_releases(library_id, version),
    ADD FOREIGN KEY (id, previous_release) REFERENCES library_releases(library_id, version);

ALTER TABLE runs
    ADD COLUMN library_release text,
    ADD FOREIGN KEY (library_id, library_release) REFERENCES library_releases(library_id, version);

CREATE TABLE library_release_commands (
    library_id text NOT NULL REFERENCES libraries(id),
    request_id text NOT NULL,
    request text NOT NULL,
    version text NOT NULL,
    previous_version text,
    generation bigint NOT NULL,
    PRIMARY KEY (library_id, request_id),
    FOREIGN KEY (library_id, version) REFERENCES library_releases(library_id, version),
    FOREIGN KEY (library_id, previous_version) REFERENCES library_releases(library_id, version)
);
