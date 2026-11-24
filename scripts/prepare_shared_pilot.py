"""Build disposable PostgreSQL and Milvus fixtures for the shared browser pilot."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from psycopg import connect, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from serve import DENSE_WIDTH, DOCUMENT_EMBEDDING_PROFILE, _direct_loopback

from zhrag.ingest import IngestState, document_sha256, write_state
from zhrag.io_utils import write_json
from zhrag.lexical import build_sparse_index, write_sparse_index
from zhrag.postgres import Postgres
from zhrag.service.identity_demo import PILOT_DOCUMENTS, TEAM_LIBRARY, seed_pilot
from zhrag.store import ChunkRecord, MilvusConfig, MilvusStore

TABLES = (
    "schema_migrations",
    "users",
    "libraries",
    "library_members",
    "sessions",
    "audit_events",
    "library_releases",
    "library_release_commands",
    "runs",
    "checkpoints",
    "events",
    "attempts",
    "commands",
)
type DatabaseTarget = tuple[str, str]


def _publish(output: Path, *, update: bool = False) -> None:
    """Create two physical collections at one URI, with one BM25 vocabulary each."""
    _direct_loopback()
    manifest = []
    dense = (1.0,) + (0.0,) * (DENSE_WIDTH - 1)
    for library, original_title, original_text in PILOT_DOCUMENTS:
        if update and library != TEAM_LIBRARY:
            continue
        text = (
            original_text.replace("琥珀-713", "靛蓝-842").replace("备份制度", "新版备份制度")
            if update
            else original_text
        )
        title = "星桥团队新版备份制度" if update else original_title
        directory = output / (f"{library}-v2" if update else library)
        directory.mkdir()
        collection = f"pilot_{library.replace('-', '_')}"
        if update:
            collection += "_v2"
        alias = f"{collection}_active"
        doc_id = f"{library}-synthetic"
        source = f"synthetic:{library}"
        digest = document_sha256(text.encode("utf-8"))
        sparse = build_sparse_index({doc_id: text})
        uri = "milvus-v2.db" if update else "milvus.db"
        store = MilvusStore(MilvusConfig(str(output / uri), collection, DENSE_WIDTH))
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
            if not update:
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
    if not update:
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


def _kill_switch(dsn: str) -> None:
    """Kill the actual CLI after it updates the pointer and before it writes audit."""
    lock = 792091
    with connect(dsn, autocommit=True) as db:
        db.execute("""
            CREATE FUNCTION hold_release_audit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.request_id = 'kill-rollback' THEN
                    PERFORM pg_advisory_xact_lock(792091);
                END IF;
                RETURN NEW;
            END $$;
            CREATE TRIGGER hold_release_audit BEFORE INSERT ON audit_events
            FOR EACH ROW EXECUTE FUNCTION hold_release_audit();
        """)
        try:
            db.execute("SELECT pg_advisory_lock(%s)", (lock,))
            command = [
                sys.executable,
                str(Path(__file__).with_name("manage_libraries.py")),
                "rollback",
                TEAM_LIBRARY,
                "--expect",
                "v2",
                "--generation",
                "2",
                "--request-id",
                "kill-rollback",
            ]
            with subprocess.Popen(command, env={**os.environ, "ZHRAG_DATABASE_URL": dsn}) as child:
                try:
                    deadline = time.monotonic() + 4.5
                    while time.monotonic() < deadline and child.poll() is None:
                        if db.execute(
                            "SELECT 1 FROM pg_locks WHERE locktype='advisory' AND objid=%s "
                            "AND NOT granted",
                            (lock,),
                        ).fetchone():
                            break
                        time.sleep(0.025)
                    else:
                        raise RuntimeError("release command did not reach the audit boundary")
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=5)
        finally:
            db.execute("SELECT pg_advisory_unlock(%s)", (lock,))
            db.execute("DROP TRIGGER hold_release_audit ON audit_events")
            db.execute("DROP FUNCTION hold_release_audit()")
        assert db.execute(
            "SELECT active_release, release_generation FROM libraries WHERE id=%s", (TEAM_LIBRARY,)
        ).fetchone() == ("v2", 2)
        for table in ("audit_events", "library_release_commands"):
            assert not db.execute(
                sql.SQL("SELECT 1 FROM {} WHERE request_id='kill-rollback'").format(
                    sql.Identifier(table)
                )
            ).fetchone()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("prepare", "stage-v2", "kill-switch", "restore", "cleanup")
    )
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
    elif args.action == "stage-v2":
        _publish(args.output.resolve(), update=True)
    elif args.action == "kill-switch":
        _kill_switch(make_conninfo(registry, dbname=name))
    elif args.action == "restore":
        _restore(targets, args.output.resolve())
    else:
        _drop_databases(targets)


if __name__ == "__main__":
    main()
