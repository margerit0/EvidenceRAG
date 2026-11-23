"""Build disposable PostgreSQL and Milvus fixtures for the shared browser pilot."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from psycopg import connect, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from serve import DENSE_WIDTH, DOCUMENT_EMBEDDING_PROFILE, _direct_loopback

from zhrag.ingest import IngestState, document_sha256, write_state
from zhrag.io_utils import write_json
from zhrag.lexical import build_sparse_index, write_sparse_index
from zhrag.postgres import Postgres
from zhrag.service.identity_demo import PILOT_DOCUMENTS, seed_pilot
from zhrag.store import ChunkRecord, MilvusConfig, MilvusStore

TABLES = (
    "schema_migrations",
    "users",
    "libraries",
    "library_members",
    "sessions",
    "audit_events",
    "runs",
    "checkpoints",
    "events",
    "attempts",
    "commands",
)
type DatabaseTarget = tuple[str, str]


def _publish(output: Path) -> None:
    """Create two physical collections at one URI, with one BM25 vocabulary each."""
    _direct_loopback()
    manifest = []
    dense = (1.0,) + (0.0,) * (DENSE_WIDTH - 1)
    for library, title, text in PILOT_DOCUMENTS:
        directory = output / library
        directory.mkdir()
        collection = f"pilot_{library.replace('-', '_')}"
        alias = f"{collection}_active"
        doc_id = f"{library}-synthetic"
        source = f"synthetic:{library}"
        digest = document_sha256(text.encode("utf-8"))
        sparse = build_sparse_index({doc_id: text})
        store = MilvusStore(MilvusConfig(str(output / "milvus.db"), collection, DENSE_WIDTH))
        try:
            store.ensure_collection()
            store.upsert(
                [
                    ChunkRecord(
                        doc_id,
                        text,
                        dense,
                        sparse.vector_for(doc_id),
                        source,
                        digest,
                        0,
                        {"heading_path": title},
                    )
                ]
            )
            store.activate_alias(alias)
        finally:
            store.close()
        write_sparse_index(directory / "sparse_index.json", sparse.index)
        write_state(
            directory / "state.json",
            IngestState(
                scope=library,
                chunker_fingerprint="single-passage-synthetic-pilot",
                embedding_profile=DOCUMENT_EMBEDDING_PROFILE,
                sparse_fingerprint=sparse.index.fingerprint,
                collection_name=collection,
                documents={source: {"document_sha256": digest, "chunk_ids": [doc_id]}},
            ),
        )
        manifest.append({"id": library, "artifacts": library, "uri": "milvus.db", "alias": alias})
    write_json(output / "libraries.json", manifest)


def _drop_databases(targets: Sequence[DatabaseTarget]) -> None:
    for registry, name in targets:
        with connect(registry, autocommit=True, connect_timeout=3) as connection:
            connection.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def _prepare(targets: tuple[DatabaseTarget, DatabaseTarget], output: Path) -> None:
    _publish(output)
    created = []
    try:
        for registry, name in targets:
            with connect(registry, autocommit=True, connect_timeout=3) as connection:
                connection.execute(
                    sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name))
                )
                created.append((registry, name))
        registry, name = targets[0]
        database = Postgres(make_conninfo(registry, dbname=name))
        database.migrate()
        seed_pilot(database)
    except BaseException:
        _drop_databases(created)
        raise


def _pg_tool(tool: str, dsn: str, *options: str) -> None:
    path = os.environ.get("ZHRAG_PILOT_PG_BIN")
    command = str(Path(path) / (f"{tool}.exe" if os.name == "nt" else tool)) if path else tool
    parameters = conninfo_to_dict(dsn)
    environment = dict(os.environ)
    if (password := parameters.pop("password", None)) is not None:
        environment["PGPASSWORD"] = password
    subprocess.run(
        [command, "--no-password", "--dbname", make_conninfo(**parameters), *options],
        env=environment,
        check=True,
    )


def _restore(targets: tuple[DatabaseTarget, DatabaseTarget], output: Path) -> None:
    source, target = (make_conninfo(registry, dbname=name) for registry, name in targets)
    archive = str(output / "pilot.pgbackup")
    _pg_tool("pg_dump", source, "--format=custom", "--file", archive)
    _pg_tool("pg_restore", target, "--single-transaction", "--no-owner", "--no-privileges", archive)
    with Postgres(source).transaction() as before, Postgres(target).transaction() as after:
        for table in TABLES:
            query = sql.SQL(
                "SELECT to_jsonb(archived) AS value FROM {} AS archived ORDER BY value"
            ).format(sql.Identifier(table))
            if before.execute(query).fetchall() != after.execute(query).fetchall():
                raise RuntimeError(f"restored PostgreSQL table differs: {table}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "restore", "cleanup"))
    parser.add_argument("run_id")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    registry = os.environ.get("ZHRAG_TEST_DATABASE_URL")
    if not registry or not re.fullmatch(r"[a-f0-9]{32}", args.run_id):
        parser.error("set ZHRAG_TEST_DATABASE_URL and use a pilot-generated run ID")
    restore_registry = os.environ.get("ZHRAG_PILOT_RESTORE_DATABASE_URL") or registry
    name = f"zhrag_pilot_{args.run_id}"
    targets = ((registry, name), (restore_registry, f"{name}_restore"))
    if args.action == "prepare":
        _prepare(targets, args.output.resolve())
    elif args.action == "restore":
        _restore(targets, args.output.resolve())
    else:
        _drop_databases(targets)


if __name__ == "__main__":
    main()
