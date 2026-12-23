"""Build disposable PostgreSQL and Milvus fixtures for the shared browser pilot."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from psycopg import connect, sql
from psycopg.conninfo import make_conninfo
from serve import DENSE_WIDTH, DOCUMENT_EMBEDDING_PROFILE, _direct_loopback

from zhrag.deployment_backup import create_backup, pg_tool, restore_backup
from zhrag.ingest import IngestState, document_sha256, write_state
from zhrag.io_utils import read_json, write_json
from zhrag.lexical import build_sparse_index, write_sparse_index
from zhrag.milvus_connections import MilvusConnections
from zhrag.postgres import Postgres
from zhrag.service.identity_demo import PILOT_DOCUMENTS, TEAM_LIBRARY, seed_pilot
from zhrag.store import ChunkRecord, MilvusStore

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
    "investigation_libraries",
    "checkpoints",
    "events",
    "attempts",
    "commands",
)
INTAKE_TABLES = (
    "directory_sources",
    "directory_batches",
    "directory_files",
    "github_sources",
    "github_release_sources",
    "feishu_sources",
    "feishu_release_sources",
)
type DatabaseTarget = tuple[str, str]


def _publish(output: Path, run_id: str, *, update: bool = False) -> None:
    """Create two physical collections at one URI, with one BM25 vocabulary each."""
    _direct_loopback()
    manifest = []
    remote = os.environ.get("ZHRAG_PILOT_MILVUS_SOURCE_WRITER")
    connections = MilvusConnections.read(Path(remote) if remote else None)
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
        if remote:
            collection += f"_{run_id[:12]}"
        if update:
            collection += "_v2"
        alias = f"{collection}_active"
        doc_id = f"{library}-synthetic"
        source = f"synthetic:{library}"
        digest = document_sha256(text.encode("utf-8"))
        sparse = build_sparse_index({doc_id: text})
        filename = "milvus-v2.db" if update else "milvus.db"
        uri = "milvus://pilot" if remote else str(output / filename)
        store = MilvusStore(connections.resolve(uri).config(collection, DENSE_WIDTH))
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
            if remote:
                store.flush()
            if not update:
                store.activate_alias(alias)
        finally:
            store.close()
        if remote and not update and library != TEAM_LIBRARY:
            _assert_read_only(collection, uri)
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
        manifest.append({"id": library, "artifacts": library, "uri": uri, "alias": alias})
    if not update:
        write_json(output / "libraries.json", manifest)


def _assert_read_only(collection: str, uri: str) -> None:
    reader = MilvusConnections.read(Path(os.environ["ZHRAG_PILOT_MILVUS_SOURCE_READER"]))
    with MilvusStore(reader.resolve(uri).config(collection, DENSE_WIDTH)) as store:
        if store.count() != 1:
            raise RuntimeError("the Milvus reader cannot inspect its published collection")
        try:
            store.delete(["synthetic-absent-permission-probe"])
        except Exception as exc:
            if "permission" not in str(exc).lower() or "deni" not in str(exc).lower():
                raise
        else:
            raise RuntimeError("the retrieval identity can write to Milvus")


def _drop_databases(targets: Sequence[DatabaseTarget]) -> None:
    for registry, name in targets:
        with connect(registry, autocommit=True, connect_timeout=3) as connection:
            connection.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def _prepare(targets: tuple[DatabaseTarget, DatabaseTarget], output: Path, run_id: str) -> None:
    _publish(output, run_id)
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


def _restore(
    targets: tuple[DatabaseTarget, DatabaseTarget], output: Path, *, managed: bool = False
) -> None:
    source, target = (make_conninfo(registry, dbname=name) for registry, name in targets)
    pg_bin = os.environ.get("ZHRAG_PILOT_PG_BIN")
    if managed:
        _restore_managed(source, target, output, pg_bin)
    else:
        archive = str(output / "pilot.pgbackup")
        pg_tool("pg_dump", source, "--format=custom", "--file", archive, bin_dir=pg_bin)
        pg_tool(
            "pg_restore",
            target,
            "--single-transaction",
            "--no-owner",
            "--no-privileges",
            archive,
            bin_dir=pg_bin,
        )
    with Postgres(source).transaction() as before, Postgres(target).transaction() as after:
        tables = TABLES + INTAKE_TABLES if (output / "directory-originals").is_dir() else TABLES
        for table in tables:
            query = sql.SQL(
                "SELECT to_jsonb(archived) AS value FROM {} AS archived ORDER BY value"
            ).format(sql.Identifier(table))
            if before.execute(query).fetchall() != after.execute(query).fetchall():
                raise RuntimeError(f"restored PostgreSQL table differs: {table}")


def _restore_managed(source: str, target: str, output: Path, pg_bin: str | None) -> None:
    source_connections = os.environ.get("ZHRAG_PILOT_MILVUS_SOURCE_READER")
    target_connections = os.environ.get("ZHRAG_PILOT_MILVUS_TARGET_WRITER")
    originals = output / "directory-originals"
    has_intake = originals.is_dir()
    if target_connections:
        destination = Path(target_connections)
    else:
        restored = output / "restored-indexes"
        restored.mkdir()
        destination = output / "restored-milvus.json"
        write_json(
            destination,
            {
                str(output / name): {"uri": str(restored / name)}
                for name in ("milvus.db", "milvus-v2.db", "web-import.db")
            },
        )
    backup = output / "managed-backup"
    _direct_loopback()
    count = create_backup(
        backup,
        source,
        MilvusConnections.read(Path(source_connections) if source_connections else None),
        pg_bin=pg_bin,
        originals=originals if has_intake else None,
    )
    restored_count = restore_backup(
        backup,
        target,
        MilvusConnections.read(destination),
        pg_bin=pg_bin,
        originals=(output / "restored-originals") if has_intake else None,
    )
    if count != restored_count or (not has_intake and count != 3):
        raise RuntimeError("the managed pilot did not restore all physical collections")
    if has_intake:
        manifest = read_json(backup / "backup.json")
        originals_count = len(manifest["originals"])
        if not originals_count:
            raise RuntimeError("the intake pilot restored no managed originals")
        write_json(
            output / "recovery-metrics.json",
            {
                "collections": count,
                "originals": originals_count,
                "original_bytes": sum(entry["size"] for entry in manifest["originals"]),
                "backup_bytes": sum(
                    path.stat().st_size for path in backup.rglob("*") if path.is_file()
                ),
            },
        )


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


def _web_release_state(dsn: str) -> None:
    with Postgres(dsn).transaction() as db:
        current = db.execute(
            """SELECT active_release AS version, previous_release AS previous_version,
                      release_generation AS generation FROM libraries WHERE id=%s""",
            (TEAM_LIBRARY,),
        ).fetchone()
        commands = db.execute(
            """SELECT c.request_id, c.version, c.previous_version, c.generation,
                      a.action, a.resource_id, a.result
               FROM library_release_commands c
               LEFT JOIN audit_events a ON a.library_id=c.library_id AND a.request_id=c.request_id
               WHERE c.library_id=%s ORDER BY c.generation""",
            (TEAM_LIBRARY,),
        ).fetchall()
    print(json.dumps({"current": current, "commands": commands}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "prepare",
            "stage-v2",
            "kill-switch",
            "restore",
            "restore-managed",
            "web-release-state",
            "cleanup",
        ),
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
        _prepare(targets, args.output.resolve(), args.run_id)
    elif args.action == "stage-v2":
        _publish(args.output.resolve(), args.run_id, update=True)
    elif args.action == "kill-switch":
        _kill_switch(make_conninfo(registry, dbname=name))
    elif args.action == "web-release-state":
        _web_release_state(make_conninfo(registry, dbname=name))
    elif args.action in {"restore", "restore-managed"}:
        _restore(targets, args.output.resolve(), managed=args.action == "restore-managed")
    else:
        _drop_databases(targets)


if __name__ == "__main__":
    main()
