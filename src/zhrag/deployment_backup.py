"""Back up PostgreSQL, registered Milvus collections, and referenced originals."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from itertools import batched
from pathlib import Path
from typing import Any

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from zhrag.directory_ingestion import original_blob_name
from zhrag.index_publication import DENSE_WIDTH, verify_publication
from zhrag.io_utils import copy_binary, read_json, read_jsonl, sha256_file, write_json, write_jsonl
from zhrag.library_releases import Release
from zhrag.milvus_connections import MilvusConnections
from zhrag.postgres import DatabaseSession, Postgres
from zhrag.store import ChunkRecord, MilvusStore

_LEGACY_SCHEMA = "zhrag-managed-storage-backup-v1"
_SCHEMA = "zhrag-managed-storage-backup-v2"
_ORIGINALS = "originals"
_SHA256 = re.compile(r"[a-f0-9]{64}")
_MANIFEST = "backup.json"
_POSTGRES = "postgres.pgbackup"
_BATCH_SIZE = 128


@dataclass(frozen=True, slots=True)
class RegisteredRelease:
    library: str
    version: str
    release: Release


@dataclass(frozen=True, slots=True)
class ArchivedOriginal:
    key: str
    sha256: str
    size: int

    def __post_init__(self) -> None:
        if (
            not _SHA256.fullmatch(self.key)
            or not _SHA256.fullmatch(self.sha256)
            or type(self.size) is not int
            or self.size < 0
        ):
            raise ValueError("invalid backup original entry")

    def verify(self, directory: Path) -> None:
        path = directory / self.key
        if not path.is_file() or path.stat().st_size != self.size:
            raise ValueError(f"original missing or size mismatch: {self.key}")
        if sha256_file(path) != self.sha256:
            raise ValueError(f"original checksum mismatch: {self.key}")


def _original_inventory(db: DatabaseSession) -> list[ArchivedOriginal]:
    relation = db.execute("SELECT to_regclass('directory_files') AS name").fetchone()
    if relation is None or relation["name"] is None:
        return []
    inventory = {
        ArchivedOriginal(
            original_blob_name(row["library_id"], row["original_sha256"]),
            row["original_sha256"],
            row["size"],
        )
        for row in db.execute(
            """SELECT DISTINCT library_id, original_sha256, size FROM directory_files
            WHERE original_sha256 IS NOT NULL"""
        )
    }
    feishu = db.execute("SELECT to_regclass('feishu_sources') AS name").fetchone()
    if feishu is not None and feishu["name"] is not None:
        inventory.update(
            ArchivedOriginal(
                original_blob_name(row["library_id"], row["digest"]), row["digest"], row["size"]
            )
            for row in db.execute(
                """SELECT DISTINCT s.library_id, entry->>'digest' AS digest,
                (entry->>'size')::integer AS size FROM feishu_sources s
                CROSS JOIN LATERAL jsonb_each(s.checkpoint->'captures') AS capture
                CROSS JOIN LATERAL jsonb_array_elements(capture.value->'files') AS entry"""
            )
        )
    if len({entry.key for entry in inventory}) != len(inventory):
        raise ValueError("conflicting original sizes in the database snapshot")
    return sorted(inventory, key=lambda entry: entry.key)


def _copy_originals(entries: list[ArchivedOriginal], source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        copy_binary(source / entry.key, destination / entry.key)
        entry.verify(destination)


def _releases(db: DatabaseSession) -> list[RegisteredRelease]:
    return [
        RegisteredRelease(
            row["library_id"],
            row["version"],
            Release(
                row["milvus_uri"],
                row["collection_name"],
                row["snapshot"],
                row["document_manifest"],
                row["sparse_index"],
            ),
        )
        for row in db.execute(
            """SELECT library_id, version, milvus_uri, collection_name, snapshot,
            document_manifest, sparse_index FROM library_releases ORDER BY library_id, version"""
        )
    ]


def pg_tool(tool: str, dsn: str, *options: str, bin_dir: str | None = None) -> None:
    bin_dir = bin_dir or os.environ.get("ZHRAG_PG_BIN")
    executable = f"{tool}.exe" if os.name == "nt" else tool
    command = str(Path(bin_dir) / executable) if bin_dir else tool
    parameters = conninfo_to_dict(dsn)
    environment = dict(os.environ)
    if (password := parameters.pop("password", None)) is not None:
        environment["PGPASSWORD"] = str(password)
    subprocess.run(
        [
            command,
            "--no-password",
            "--dbname",
            make_conninfo(**{name: str(value) for name, value in parameters.items()}),
            *options,
        ],
        env=environment,
        check=True,
    )


def _rows(store: MilvusStore, ids: Iterable[str]) -> Iterator[dict[str, Any]]:
    for batch in batched(sorted(ids), _BATCH_SIZE, strict=False):
        passages = store.fetch(batch)
        if tuple(passage.doc_id for passage in passages) != batch:
            raise ValueError("registered texts are incomplete")
        dense = store.fetch_dense_vectors(batch)
        sparse = store.fetch_sparse_vectors(batch)
        for passage in passages:
            yield {
                "doc_id": passage.doc_id,
                "text": passage.text,
                "source_key": passage.source_key,
                "document_sha256": passage.document_sha256,
                "ordinal": passage.ordinal,
                "metadata": dict(passage.metadata),
                "dense": list(dense[passage.doc_id]),
                "sparse": [list(item) for item in sorted(sparse[passage.doc_id].items())],
            }


def _records(path: Path, ids: Iterable[str]) -> Iterator[ChunkRecord]:
    for expected, row in zip(sorted(ids), read_jsonl(path), strict=True):
        if expected != row["doc_id"]:
            raise ValueError("backup rows do not match the document manifest")
        yield ChunkRecord(
            doc_id=row["doc_id"],
            text=row["text"],
            source_key=row["source_key"],
            document_sha256=row["document_sha256"],
            ordinal=row["ordinal"],
            metadata=row["metadata"],
            dense=tuple(row["dense"]),
            sparse=tuple((key, weight) for key, weight in row["sparse"]),
        )


def _collection_file(directory: Path, offset: int) -> Path:
    return directory / f"collection-{offset:06d}.jsonl"


def create_backup(
    directory: Path,
    dsn: str,
    connections: MilvusConnections,
    *,
    pg_bin: str | None = None,
    originals: Path | None = None,
) -> int:
    directory.mkdir(parents=True)
    archive = directory / _POSTGRES
    with Postgres(dsn).transaction() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        releases = _releases(db)
        if not releases:
            raise ValueError("the database has no registered knowledge library releases")
        inventory = _original_inventory(db)
        if inventory and originals is None:
            raise ValueError("set --originals to back up referenced originals")
        row = db.execute("SELECT pg_export_snapshot() AS snapshot").fetchone()
        assert row is not None
        pg_tool(
            "pg_dump",
            dsn,
            "--format=custom",
            "--file",
            str(archive),
            "--snapshot",
            row["snapshot"],
            bin_dir=pg_bin,
        )
    if inventory and originals is not None:
        _copy_originals(inventory, originals, directory / _ORIGINALS)
    entries = []
    for offset, item in enumerate(releases):
        release = item.release
        state, index = release.artifacts()
        profile = connections.resolve(release.uri)
        path = _collection_file(directory, offset)
        with MilvusStore(profile.config(release.collection, DENSE_WIDTH)) as store:
            verify_publication(store, state, index)
            write_jsonl(path, _rows(store, state.chunk_ids()))
        entries.append({**asdict(item), "sha256": sha256_file(path)})
    marker = directory / ".backup.json.tmp"
    write_json(
        marker,
        {
            "schema": _SCHEMA,
            "postgres_sha256": sha256_file(archive),
            "releases": entries,
            "originals": [asdict(entry) for entry in inventory],
        },
    )
    marker.replace(directory / _MANIFEST)
    return len(entries)


def _read_backup(
    directory: Path,
) -> tuple[list[RegisteredRelease], list[ArchivedOriginal] | None]:
    manifest = read_json(directory / _MANIFEST)
    if manifest["schema"] not in {_SCHEMA, _LEGACY_SCHEMA} or not manifest["releases"]:
        raise ValueError("unsupported or empty managed storage backup")
    if sha256_file(directory / _POSTGRES) != manifest["postgres_sha256"]:
        raise ValueError("PostgreSQL backup checksum mismatch")
    releases = []
    for offset, item in enumerate(manifest["releases"]):
        if sha256_file(_collection_file(directory, offset)) != item["sha256"]:
            raise ValueError("Milvus backup checksum mismatch")
        releases.append(
            RegisteredRelease(item["library"], item["version"], Release(**item["release"]))
        )
    if manifest["schema"] == _LEGACY_SCHEMA:
        return releases, None
    inventory = [ArchivedOriginal(**entry) for entry in manifest["originals"]]
    if len({entry.key for entry in inventory}) != len(inventory):
        raise ValueError("duplicate backup original entry")
    for entry in inventory:
        entry.verify(directory / _ORIGINALS)
    return releases, inventory


def _destinations(
    releases: list[RegisteredRelease], connections: MilvusConnections
) -> Iterator[MilvusStore]:
    physical: set[tuple[str, str, str]] = set()
    for item in releases:
        release = item.release
        connection = connections.resolve(release.uri, require_mapping=True)
        address = (connection.uri, connection.database, release.collection)
        if address in physical:
            raise ValueError("backup releases resolve to the same target collection")
        physical.add(address)
        yield MilvusStore(connection.config(release.collection, DENSE_WIDTH))


def _restore_collection(item: RegisteredRelease, store: MilvusStore, path: Path) -> None:
    state, index = item.release.artifacts()
    ids = state.chunk_ids()
    with store:
        if store.collection_exists():
            raise ValueError("restore requires a new Milvus physical collection")
        store.ensure_collection()
        for batch in batched(_records(path, ids), _BATCH_SIZE, strict=False):
            store.upsert(batch)
        if "://" in store.config.uri:
            store.flush()
        verify_publication(store, state, index)
        for expected, actual in zip(read_jsonl(path), _rows(store, ids), strict=True):
            if expected != actual:
                raise ValueError("restored Milvus row differs from the backup")


def _verify_restored_originals(
    db: DatabaseSession, inventory: list[ArchivedOriginal] | None, originals: Path | None
) -> None:
    expected = _original_inventory(db)
    if inventory is not None:
        if inventory != expected:
            raise ValueError("restored original references differ from the backup manifest")
    elif expected:
        if originals is None:
            raise ValueError(
                "set --originals to the separately restored originals for this v1 backup"
            )
        for entry in expected:
            entry.verify(originals)


def restore_backup(
    directory: Path,
    dsn: str,
    connections: MilvusConnections,
    *,
    pg_bin: str | None = None,
    originals: Path | None = None,
) -> int:
    items, inventory = _read_backup(directory)
    if inventory:
        if originals is None:
            raise ValueError("set --originals to restore backed-up originals")
        if originals.exists() and (not originals.is_dir() or any(originals.iterdir())):
            raise ValueError("restore requires a dedicated empty originals directory")
    targets = list(_destinations(items, connections))
    with Postgres(dsn).transaction() as db:
        if db.execute("SELECT 1 FROM pg_tables WHERE schemaname='public' LIMIT 1").fetchone():
            raise ValueError("restore requires a dedicated empty PostgreSQL database")
    for target in targets:
        with target:
            if target.collection_exists():
                raise ValueError("restore would reuse an existing Milvus collection")
    if inventory and originals is not None:
        _copy_originals(inventory, directory / _ORIGINALS, originals)
    for offset, (item, target) in enumerate(zip(items, targets, strict=True)):
        _restore_collection(item, target, _collection_file(directory, offset))
    pg_tool(
        "pg_restore",
        dsn,
        "--single-transaction",
        "--no-owner",
        "--no-privileges",
        str(directory / _POSTGRES),
        bin_dir=pg_bin,
    )
    with Postgres(dsn).transaction() as db:
        if items != _releases(db):
            raise ValueError("restored release registry differs from the backup manifest")
        _verify_restored_originals(db, inventory, originals)
    return len(items)
