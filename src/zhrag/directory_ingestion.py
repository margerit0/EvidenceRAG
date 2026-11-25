"""Durable intake of administrator-supplied Markdown and text directories."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from zhrag.identity import AuditEvent, Principal, require_session
from zhrag.ingest import DocumentPlan, source_key
from zhrag.investigation_store import fingerprint
from zhrag.io_utils import publish_binary, read_bytes
from zhrag.library_imports import (
    MAX_FILE_BYTES,
    ImportErrorResponse,
    change_action,
    plan_import_text,
)
from zhrag.library_releases import ReleaseRegistry
from zhrag.postgres import DatabaseSession

MAX_DIRECTORY_FILES = 50
MAX_DIRECTORY_BYTES = 2 * 1024 * 1024
_PARSER = "directory-text-v1"
_INVALID_COMPONENT = re.compile(r'[/\\<>:"|?*\x00-\x1f\x7f]')
_LEASE_SECONDS = 60
_ACTIVE = ("awaiting_upload", "queued", "processing")


def _component(value: str) -> str:
    value = unicodedata.normalize("NFC", value)
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ImportErrorResponse("invalid_directory_path") from None
    if (
        not value
        or len(value) > 150
        or value.strip().rstrip(".") != value
        or _INVALID_COMPONENT.search(value)
    ):
        raise ImportErrorResponse("invalid_directory_path")
    return value


@dataclass(frozen=True, slots=True)
class UploadFile:
    path: str
    size: int

    @property
    def identity(self) -> str:
        return unicodedata.normalize("NFC", self.path.casefold())

    @classmethod
    def normalize(cls, path: str, size: int) -> UploadFile:
        try:
            name = "/".join(_component(part) for part in path.split("/"))
            supported = PurePosixPath(name).suffix.lower() in {".md", ".txt"}
            if len(name.encode("utf-8")) > 512 or not supported:
                raise ImportErrorResponse("unsupported_file")
        except UnicodeError:
            raise ImportErrorResponse("invalid_directory_path") from None
        if not 0 <= size <= MAX_FILE_BYTES:
            raise ImportErrorResponse("file_too_large", 413, name)
        return cls(name, size)


def _namespace(source: str) -> str:
    return f"directory-{source}"


def _plan(row: Mapping[str, Any], text: str) -> DocumentPlan:
    return plan_import_text(
        f"{row['source_name']}/{row['path']}",
        text,
        namespace=_namespace(row["source_id"]),
        identity=row["normalized_path"],
        original_sha256=row["original_sha256"],
    )


@dataclass(frozen=True, slots=True)
class DirectoryPreparation:
    version: str
    plans: tuple[DocumentPlan, ...]
    removing: frozenset[str]
    skipped: tuple[str, ...]


class DirectoryIngestion:
    def __init__(self, registry: ReleaseRegistry, originals: Path):
        self.registry = registry
        self.originals = originals.resolve()

    def _blob(self, library: str, digest: str) -> Path:
        key = hashlib.sha256(f"{library}:{digest}".encode()).hexdigest()
        return self.originals / key

    def _read_original(self, row: Mapping[str, Any]) -> bytes:
        if row["original_sha256"] is None:
            raise ImportErrorResponse("original_not_found", 404)
        path = self._blob(row["library_id"], row["original_sha256"])
        try:
            raw = read_bytes(path)
        except OSError:
            raise ImportErrorResponse("original_unavailable", 503) from None
        if len(raw) != row["size"] or hashlib.sha256(raw).hexdigest() != row["original_sha256"]:
            raise ImportErrorResponse("original_checksum_mismatch", 503)
        return raw

    def catalog(self, actor: Principal, library: str) -> dict[str, Any]:
        with self.registry.database.transaction() as db:
            require_session(db, actor, admin=True)
            sources = list(
                db.execute(
                    "SELECT id, name FROM directory_sources WHERE library_id=%s ORDER BY name, id",
                    (library,),
                )
            )
            batches = list(
                db.execute(
                    """SELECT id, source_id, created_at FROM directory_batches
                    WHERE library_id=%s AND actor_id=%s ORDER BY created_at DESC, id LIMIT 30""",
                    (library, actor.id),
                )
            )
        return {"sources": sources, "batches": batches}

    def create_source(self, actor: Principal, library: str, source: str, name: str) -> None:
        name = _component(name)
        with self.registry.database.transaction() as db:
            require_session(db, actor, admin=True)
            cursor = db.execute(
                """INSERT INTO directory_sources (library_id, id, name) VALUES (%s,%s,%s)
                ON CONFLICT DO NOTHING""",
                (library, source, name),
            )
            if cursor.rowcount:
                AuditEvent(
                    "directory.source.create",
                    "directory_source",
                    source,
                    source,
                    actor.id,
                    library_id=library,
                ).write(db)
            else:
                row = db.execute(
                    "SELECT name FROM directory_sources WHERE library_id=%s AND id=%s",
                    (library, source),
                ).fetchone()
                if row is None or row["name"] != name:
                    raise ImportErrorResponse("idempotency_conflict", 409)

    def create_batch(
        self, actor: Principal, library: str, batch: str, source: str, files: Sequence[UploadFile]
    ) -> None:
        if not 1 <= len(files) <= MAX_DIRECTORY_FILES:
            raise ImportErrorResponse("invalid_directory_batch")
        if sum(file.size for file in files) > MAX_DIRECTORY_BYTES:
            raise ImportErrorResponse("directory_too_large", 413)
        if len({file.identity for file in files}) != len(files):
            raise ImportErrorResponse("duplicate_directory_path")
        request = fingerprint([source, [(file.path, file.size) for file in files]])
        with self.registry.database.transaction() as db:
            require_session(db, actor, admin=True)
            if (
                db.execute(
                    "SELECT 1 FROM directory_sources WHERE library_id=%s AND id=%s",
                    (library, source),
                ).fetchone()
                is None
            ):
                raise ImportErrorResponse("directory_source_not_found", 404)
            cursor = db.execute(
                """INSERT INTO directory_batches
                (library_id,id,source_id,actor_id,request_fingerprint)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (library, batch, source, actor.id, request),
            )
            if not cursor.rowcount:
                former = self._batch(db, actor, library, batch)
                if former["request_fingerprint"] != request:
                    raise ImportErrorResponse("idempotency_conflict", 409)
                return
            with db.cursor() as writer:
                writer.executemany(
                    """INSERT INTO directory_files
                    (library_id,batch_id,ordinal,path,normalized_path,size)
                    VALUES (%s,%s,%s,%s,%s,%s)""",
                    [
                        (library, batch, ordinal, file.path, file.identity, file.size)
                        for ordinal, file in enumerate(files)
                    ],
                )
            AuditEvent(
                "directory.batch.create",
                "directory_batch",
                batch,
                batch,
                actor.id,
                library_id=library,
            ).write(db)

    @staticmethod
    def _batch(db: DatabaseSession, actor: Principal, library: str, batch: str) -> dict[str, Any]:
        require_session(db, actor, admin=True)
        row = db.execute(
            """SELECT b.*, s.name AS source_name FROM directory_batches b
            JOIN directory_sources s ON (s.library_id,s.id)=(b.library_id,b.source_id)
            WHERE b.library_id=%s AND b.id=%s AND b.actor_id=%s""",
            (library, batch, actor.id),
        ).fetchone()
        if row is None:
            raise ImportErrorResponse("directory_batch_not_found", 404)
        return row

    @staticmethod
    def _file(
        db: DatabaseSession, library: str, batch: str, ordinal: int, *, lock: bool = False
    ) -> dict[str, Any]:
        row = db.execute(
            "SELECT * FROM directory_files WHERE library_id=%s AND batch_id=%s AND ordinal=%s"
            + (" FOR UPDATE" if lock else ""),
            (library, batch, ordinal),
        ).fetchone()
        if row is None:
            raise ImportErrorResponse("directory_file_not_found", 404)
        return row

    def upload_size(self, actor: Principal, library: str, batch: str, ordinal: int) -> int:
        with self.registry.database.transaction() as db:
            self._batch(db, actor, library, batch)
            return int(self._file(db, library, batch, ordinal)["size"])

    def accept_upload(
        self, actor: Principal, library: str, batch: str, ordinal: int, *, staged: Path, digest: str
    ) -> None:
        with self.registry.database.transaction() as db:
            self._batch(db, actor, library, batch)
            row = self._file(db, library, batch, ordinal, lock=True)
            if row["original_sha256"] not in (None, digest):
                raise ImportErrorResponse("idempotency_conflict", 409)
            publish_binary(staged, self._blob(library, digest))
            if row["status"] == "awaiting_upload":
                db.execute(
                    """UPDATE directory_files SET original_sha256=%s, status='queued'
                    WHERE library_id=%s AND batch_id=%s AND ordinal=%s""",
                    (digest, library, batch, ordinal),
                )

    def original(
        self, actor: Principal, library: str, batch: str, ordinal: int
    ) -> tuple[str, bytes]:
        with self.registry.database.transaction() as db:
            self._batch(db, actor, library, batch)
            row = self._file(db, library, batch, ordinal)
        return str(row["path"]).rsplit("/", 1)[-1], self._read_original(row)

    def preview(self, actor: Principal, library: str, batch: str, ordinal: int) -> str:
        with self.registry.database.transaction() as db:
            self._batch(db, actor, library, batch)
            row = self._file(db, library, batch, ordinal)
        if row["status"] != "ready":
            raise ImportErrorResponse("directory_file_not_ready", 409)
        return str(row["parsed_text"]).removeprefix("\ufeff")

    def retry(self, actor: Principal, library: str, batch: str) -> None:
        with self.registry.database.transaction() as db:
            self._batch(db, actor, library, batch)
            cursor = db.execute(
                """UPDATE directory_files SET status='queued', error=NULL
                WHERE library_id=%s AND batch_id=%s AND status='failed'""",
                (library, batch),
            )
            if cursor.rowcount:
                AuditEvent(
                    "directory.batch.retry",
                    "directory_batch",
                    batch,
                    batch,
                    actor.id,
                    library_id=library,
                ).write(db)

    def status(self, actor: Principal, library: str, batch: str) -> dict[str, Any]:
        with self.registry.database.transaction() as db:
            header = self._batch(db, actor, library, batch)
            current = self.registry._state(db, library)
            rows = list(
                db.execute(
                    """SELECT ordinal, path, normalized_path, size, original_sha256, status,
                    attempt, error, document_sha256, metadata_fingerprint, chunks
                    FROM directory_files WHERE library_id=%s AND batch_id=%s ORDER BY ordinal""",
                    (library, batch),
                )
            )
        documents: Mapping[str, Mapping[str, object]] = {}
        if current.version:
            documents = self.registry.get(library, current.version).artifacts()[0].documents
        namespace = _namespace(header["source_id"])
        files = []
        for row in rows:
            key = source_key(row["normalized_path"], namespace=namespace)
            action = change_action(documents.get(key), row) if row["status"] == "ready" else None
            files.append(
                {
                    "ordinal": row["ordinal"],
                    "path": row["path"],
                    "size": row["size"],
                    "status": row["status"],
                    "attempts": row["attempt"],
                    "error": row["error"],
                    "has_original": row["original_sha256"] is not None,
                    "chunks": row["chunks"],
                    "changes": action,
                    "document_id": key,
                }
            )
        return {
            "id": batch,
            "source_id": header["source_id"],
            "source_name": header["source_name"],
            "base_generation": current.generation,
            "files": files,
        }

    def preparation(
        self,
        actor: Principal,
        library: str,
        batch: str,
        generation: int,
        *,
        skip_failed: bool,
        remove: Sequence[str],
    ) -> DirectoryPreparation:
        with self.registry.database.transaction() as db:
            header = self._batch(db, actor, library, batch)
            rows = list(
                db.execute(
                    """SELECT * FROM directory_files WHERE library_id=%s AND batch_id=%s
                    ORDER BY ordinal""",
                    (library, batch),
                )
            )
        if any(row["status"] in _ACTIVE for row in rows):
            raise ImportErrorResponse("directory_batch_pending", 409)
        skipped = tuple(str(row["path"]) for row in rows if row["status"] == "failed")
        if not skip_failed and skipped:
            raise ImportErrorResponse("directory_batch_failed", 409)
        namespace = _namespace(header["source_id"])
        removing = frozenset(remove)
        uploaded = {source_key(row["normalized_path"], namespace=namespace) for row in rows}
        if (
            len(removing) != len(remove)
            or any(not item.startswith(namespace + ":") for item in removing)
            or removing & uploaded
        ):
            raise ImportErrorResponse("invalid_removal")
        plans = tuple(
            _plan({**row, **header}, row["parsed_text"]) for row in rows if row["status"] == "ready"
        )
        if not plans and not removing:
            raise ImportErrorResponse("nothing_changed", 409)
        version = (
            "import-"
            + fingerprint(
                [batch, generation, sorted(plan.key for plan in plans), sorted(removing)]
            )[:32]
        )
        return DirectoryPreparation(version, plans, removing, skipped)

    def process_next(self) -> bool:
        with self.registry.database.transaction() as db:
            row = db.execute(
                """WITH candidate AS (
                    SELECT f.library_id,f.batch_id,f.ordinal,b.source_id,s.name AS source_name
                    FROM directory_files f
                    JOIN directory_batches b ON (b.library_id,b.id)=(f.library_id,f.batch_id)
                    JOIN directory_sources s ON (s.library_id,s.id)=(b.library_id,b.source_id)
                    WHERE f.status='queued'
                        OR (f.status='processing' AND f.lease_until <= clock_timestamp())
                    ORDER BY b.created_at,f.ordinal
                    FOR UPDATE OF f SKIP LOCKED LIMIT 1
                )
                UPDATE directory_files f SET status='processing', attempt=attempt+1,
                    lease_until=clock_timestamp() + %s * interval '1 second'
                FROM candidate c
                WHERE (f.library_id,f.batch_id,f.ordinal)=(c.library_id,c.batch_id,c.ordinal)
                RETURNING f.*,c.source_id,c.source_name""",
                (_LEASE_SECONDS,),
            ).fetchone()
        if row is None:
            return False
        result = self._parse(row)
        with self.registry.database.transaction() as db:
            db.execute(
                """UPDATE directory_files SET status=%s,error=%s,parsed_text=%s,parser_version=%s,
                    document_sha256=%s,metadata_fingerprint=%s,chunks=%s,lease_until=NULL
                WHERE library_id=%s AND batch_id=%s AND ordinal=%s AND attempt=%s
                    AND status='processing' AND lease_until > clock_timestamp()""",
                (*result, row["library_id"], row["batch_id"], row["ordinal"], row["attempt"]),
            )
        return True

    def _parse(
        self, row: dict[str, Any]
    ) -> tuple[str, str | None, str | None, str | None, str | None, str | None, int | None]:
        try:
            text = self._read_original(row).decode("utf-8")
            plan = _plan(row, text)
        except UnicodeError:
            return ("failed", "invalid_text", None, None, None, None, None)
        except ImportErrorResponse as exc:
            return ("failed", str(exc), None, None, None, None, None)
        return (
            "ready",
            None,
            text,
            _PARSER,
            plan.document_sha256,
            plan.metadata_fingerprint,
            len(plan.chunks),
        )
