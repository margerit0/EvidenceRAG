"""Durable intake of administrator-supplied directories."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from psycopg.types.json import Jsonb

from zhrag.directory_parsers import (
    IMAGE_SUFFIXES,
    SUPPORTED_SUFFIXES,
    TEXT_SUFFIXES,
    Block,
    ParsedFile,
    parse_local,
    validate_image,
)
from zhrag.feishu_content import parse_feishu
from zhrag.identity import (
    AuditEvent,
    Principal,
    library_isolated,
    require_ingestion_access,
    require_library_available,
)
from zhrag.ingest import DocumentPlan, source_key
from zhrag.investigation_store import fingerprint
from zhrag.io_utils import publish_binary, read_bytes
from zhrag.library_imports import (
    MAX_FILE_BYTES,
    ImportErrorResponse,
    ParseCorrection,
    change_action,
    plan_import_text,
)
from zhrag.library_releases import ReleaseRegistry
from zhrag.paddle_ocr import PaddleOCR
from zhrag.postgres import DatabaseSession

MAX_DIRECTORY_FILES = 50
MAX_DIRECTORY_BYTES = 64 * 1024 * 1024
MAX_BINARY_BYTES = 16 * 1024 * 1024
_PARSER = "directory-text-v1"
_INVALID_COMPONENT = re.compile(r'[/\\<>:"|?*\x00-\x1f\x7f]')
_LEASE_SECONDS = 300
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
            suffix = PurePosixPath(name).suffix.lower()
            if suffix in {".doc", ".xls"}:
                raise ImportErrorResponse("convert_office_file", filename=name)
            if len(name.encode("utf-8")) > 512 or suffix not in SUPPORTED_SUFFIXES:
                raise ImportErrorResponse("unsupported_file")
        except UnicodeError:
            raise ImportErrorResponse("invalid_directory_path") from None
        limit = MAX_FILE_BYTES if suffix in TEXT_SUFFIXES else MAX_BINARY_BYTES
        if not 0 <= size <= limit:
            code = "file_too_large" if suffix in TEXT_SUFFIXES else "binary_file_too_large"
            raise ImportErrorResponse(code, 413, name)
        return cls(name, size)


def _namespace(source: str) -> str:
    return f"directory-{source}"


def _plan(row: Mapping[str, Any], text: str) -> DocumentPlan:
    result = row.get("parsed_result")
    blocks = None
    if result:
        blocks = [
            f"# {block['label']}\n\n{block['text']}" if block.get("indexed", True) else ""
            for block in result["blocks"]
        ]
    return plan_import_text(
        f"{row['source_name']}/{row['path']}",
        text,
        namespace=_namespace(row["source_id"]),
        identity=row["normalized_path"],
        original_sha256=row["original_sha256"],
        revision_id=row.get("revision_id"),
        source_url=row.get("remote_url") or "",
        blocks=blocks,
    )


def _remote_removals(
    header: Mapping[str, Any],
    documents: Mapping[str, Mapping[str, object]],
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    if header["remote_commit"] is None:
        return []
    namespace = _namespace(header["source_id"])
    present = {source_key(row["normalized_path"], namespace=namespace) for row in rows}
    present.update(
        source_key(identity, namespace=namespace) for identity in header["remote_present"]
    )
    return [
        {"id": key, "name": str(document.get("name") or key.partition(":")[2])}
        for key, document in sorted(documents.items())
        if key.startswith(namespace + ":") and key not in present
    ]


def original_blob_name(library: str, digest: str) -> str:
    return hashlib.sha256(f"{library}:{digest}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class DirectoryPreparation:
    version: str
    plans: tuple[DocumentPlan, ...]
    removing: frozenset[str]
    skipped: tuple[str, ...]
    github_batch: str | None = None
    feishu_batch: str | None = None


class DirectoryIngestion:
    def __init__(
        self,
        registry: ReleaseRegistry,
        originals: Path,
        *,
        paddle: PaddleOCR | None = None,
        paddle_libraries: frozenset[str] | None = None,
        paddle_budget: int = 0,
        paddle_concurrency: int = 1,
    ):
        self.registry = registry
        self.originals = originals.resolve()
        self.paddle = paddle
        self.paddle_libraries = paddle_libraries
        self.paddle_budget = paddle_budget
        self.paddle_concurrency = paddle_concurrency

    def _blob(self, library: str, digest: str) -> Path:
        return self.originals / original_blob_name(library, digest)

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
            require_ingestion_access(db, actor, library, allow_isolated=True)
            isolated = library_isolated(db, library)
            github = list(
                db.execute(
                    """SELECT g.source_id,s.name,g.owner,g.repository,g.branch,g.directory,g.app_id,
                    g.interval_seconds,g.last_checked,g.error,g.isolated,g.access_rechecked,
                    b.remote_commit AS captured_commit,p.remote_commit AS published_commit,
                    g.last_batch AS batch,
                    g.pending_commit,g.next_check <= clock_timestamp() AS queued
                FROM github_sources g
                JOIN directory_sources s ON (s.library_id,s.id)=(g.library_id,g.source_id)
                LEFT JOIN directory_batches b ON (b.library_id,b.id)=(g.library_id,g.last_batch)
                JOIN libraries ls ON ls.id=g.library_id
                LEFT JOIN github_release_sources r ON (r.library_id,r.version,r.source_id)=
                    (g.library_id,ls.active_release,g.source_id)
                LEFT JOIN directory_batches p ON (p.library_id,p.id)=(r.library_id,r.batch_id)
                WHERE g.library_id=%s ORDER BY s.name,s.id""",
                    (library,),
                )
            )
            for item in github:
                if isolated:
                    item["batch"] = None
            feishu = list(
                db.execute(
                    """SELECT f.source_id,s.name,f.kind,f.interval_seconds,f.last_checked,f.app_id,
                    f.credential_app_id IS NOT NULL AS use_saved_app,
                    f.error,f.error_step,f.error_path,f.isolated,f.access_rechecked,
                    b.remote_commit AS captured_revision,p.remote_commit AS published_revision,
                    f.last_batch AS batch, f.next_check <= clock_timestamp() AS queued,
                    f.checkpoint IS NOT NULL AS in_progress,
                    COALESCE(f.checkpoint->'errors','{}'::jsonb) AS pending_errors
                    FROM feishu_sources f
                    JOIN directory_sources s ON (s.library_id,s.id)=(f.library_id,f.source_id)
                    LEFT JOIN directory_batches b ON (b.library_id,b.id)=(f.library_id,f.last_batch)
                    JOIN libraries ls ON ls.id=f.library_id
                    LEFT JOIN feishu_release_sources r ON (r.library_id,r.version,r.source_id)=
                        (f.library_id,ls.active_release,f.source_id)
                    LEFT JOIN directory_batches p ON (p.library_id,p.id)=(r.library_id,r.batch_id)
                    WHERE f.library_id=%s ORDER BY s.name,s.id""",
                    (library,),
                )
            )
            for item in feishu:
                item["pending_errors"] = list(item["pending_errors"].values())
                if isolated:
                    item["batch"] = None
                    item["error_path"] = None
                    item["pending_errors"] = []
            sources = list(
                db.execute(
                    """SELECT id,name FROM directory_sources s WHERE library_id=%s
                    AND NOT EXISTS (SELECT 1 FROM remote_ingestion_sources g
                        WHERE (g.library_id,g.source_id)=(s.library_id,s.id)) ORDER BY name,id""",
                    (library,),
                )
            )
            batches = (
                []
                if isolated
                else list(
                    db.execute(
                        """SELECT id, source_id, created_at FROM directory_batches
                    WHERE library_id=%s AND actor_id=%s AND remote_commit IS NULL
                    ORDER BY created_at DESC, id LIMIT 30""",
                        (library, actor.id),
                    )
                )
            )
        return {
            "sources": sources,
            "batches": batches,
            "github": github,
            "feishu": feishu,
            "isolated": isolated,
        }

    def create_source(self, actor: Principal, library: str, source: str, name: str) -> None:
        name = _component(name)
        with self.registry.database.transaction() as db:
            require_ingestion_access(db, actor, library)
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
            require_ingestion_access(db, actor, library)
            if (
                db.execute(
                    """SELECT 1 FROM directory_sources s WHERE library_id=%s AND id=%s
                    AND NOT EXISTS (SELECT 1 FROM remote_ingestion_sources g
                        WHERE (g.library_id,g.source_id)=(s.library_id,s.id))""",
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
        require_ingestion_access(db, actor, library)
        row = db.execute(
            """SELECT b.*, s.name AS source_name FROM directory_batches b
            JOIN directory_sources s ON (s.library_id,s.id)=(b.library_id,b.source_id)
            WHERE b.library_id=%s AND b.id=%s AND (
                (b.remote_commit IS NULL AND b.actor_id=%s) OR b.collected_at IS NOT NULL
            )""",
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

    def _require_upload(
        self, db: DatabaseSession, actor: Principal, library: str, batch: str
    ) -> None:
        if self._batch(db, actor, library, batch)["remote_commit"] is not None:
            raise ImportErrorResponse("invalid_directory_upload", 409)

    def upload_size(self, actor: Principal, library: str, batch: str, ordinal: int) -> int:
        with self.registry.database.transaction() as db:
            self._require_upload(db, actor, library, batch)
            return int(self._file(db, library, batch, ordinal)["size"])

    def accept_upload(
        self, actor: Principal, library: str, batch: str, ordinal: int, *, staged: Path, digest: str
    ) -> None:
        with self.registry.database.transaction() as db:
            self._require_upload(db, actor, library, batch)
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

    def review(self, actor: Principal, library: str, batch: str, ordinal: int) -> dict[str, Any]:
        with self.registry.database.transaction() as db:
            self._batch(db, actor, library, batch)
            return self._file(db, library, batch, ordinal)

    def cited_file(
        self, library: str, release: str, source: str, chunk: str
    ) -> dict[str, Any] | None:
        entry = self.registry.get(library, release).artifacts()[0].documents.get(source)
        ids = entry.get("chunk_ids") if entry else None
        if not entry or not isinstance(ids, list) or chunk not in ids:
            return None
        digest = entry.get("original_sha256")
        if not digest or not source.startswith("directory-"):
            return None
        namespace, _, path = source.partition(":")
        with self.registry.database.transaction() as db:
            require_library_available(db, library)
            row = db.execute(
                """SELECT f.*, b.source_id, s.name AS source_name
                FROM directory_files f JOIN directory_batches b
                    ON (b.library_id,b.id)=(f.library_id,f.batch_id)
                JOIN directory_sources s ON (s.library_id,s.id)=(b.library_id,b.source_id)
                WHERE f.library_id=%s AND b.source_id=%s AND f.normalized_path=%s
                    AND f.original_sha256=%s AND f.status='ready'
                    AND f.revision_id IS NOT DISTINCT FROM %s
                    AND f.metadata_fingerprint=%s
                ORDER BY b.created_at, f.batch_id LIMIT 1""",
                (
                    library,
                    namespace.removeprefix("directory-"),
                    path,
                    digest,
                    entry.get("revision_id"),
                    entry.get("metadata_fingerprint"),
                ),
            ).fetchone()
            if row is not None and "parsed_base_sha256" in entry:
                corrected = db.execute(
                    """SELECT parsed_result FROM library_parse_corrections WHERE library_id=%s
                    AND source_key=%s AND document_sha256=%s AND metadata_fingerprint=%s""",
                    (library, source, entry["document_sha256"], entry["metadata_fingerprint"]),
                ).fetchone()
                if corrected is None:
                    raise ImportErrorResponse("original_unavailable", 503)
                row["parsed_result"] = corrected["parsed_result"]
            return row

    @staticmethod
    def correct_block(row: dict[str, Any], chunk: str, text: str) -> ParseCorrection:
        snapshot = row["parsed_result"]
        position = (snapshot or {}).get("positions", {}).get(chunk)
        if position is None:
            raise ImportErrorResponse("correction_block_unavailable", 409)
        blocks = list(snapshot["blocks"])
        if blocks[position]["text"] == text:
            raise ImportErrorResponse("nothing_changed", 409)
        blocks[position] = {**blocks[position], "text": text}
        result = {**snapshot, "blocks": blocks}
        plan = _plan({**row, "parsed_result": result}, "\n\n".join(b["text"] for b in blocks))
        if not any(item.block == position for item in plan.chunks):
            raise ImportErrorResponse("empty_document")
        result["positions"] = {
            chunk.chunk_id: chunk.block for chunk in plan.chunks if chunk.block is not None
        }
        return ParseCorrection(plan, row["document_sha256"], result)

    def read_original(self, row: Mapping[str, Any]) -> bytes:
        return self._read_original(row)

    def retry(self, actor: Principal, library: str, batch: str) -> None:
        with self.registry.database.transaction() as db:
            self._batch(db, actor, library, batch)
            cursor = db.execute(
                """UPDATE directory_files SET status='queued', error=NULL, next_attempt='epoch',
                    cloud_job=CASE WHEN error='paddle_job_failed' THEN NULL ELSE cloud_job END
                WHERE library_id=%s AND batch_id=%s AND status='failed'
                    AND cloud_job IS DISTINCT FROM ''""",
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
                    remote_mounts, attempt, error, document_sha256, metadata_fingerprint, chunks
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
                    **({"mounts": row["remote_mounts"]} if row["remote_mounts"] else {}),
                }
            )
        return {
            "id": batch,
            "source_id": header["source_id"],
            "source_name": header["source_name"],
            "base_generation": current.generation,
            "files": files,
            "remote_commit": header["remote_commit"],
            **({"remote_kind": header["remote_kind"]} if header["remote_kind"] else {}),
            "remote_skipped": header["remote_skipped"],
            "removals": _remote_removals(header, documents, rows),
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
            current = self.registry._state(db, library)
            if current.generation != generation:
                raise ImportErrorResponse("stale_library_release", 409)
            if header["remote_commit"] is not None:
                latest = db.execute(
                    "SELECT last_batch FROM remote_ingestion_sources "
                    "WHERE library_id=%s AND source_id=%s",
                    (library, header["source_id"]),
                ).fetchone()
                if not latest or latest["last_batch"] != batch:
                    raise ImportErrorResponse(
                        f"{header['remote_kind'] or 'github'}_stale_batch", 409
                    )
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
        remote = header["remote_commit"] is not None
        if remote:
            documents = (
                self.registry.get(library, current.version).artifacts()[0].documents
                if current.version
                else {}
            )
            if skipped:
                raise ImportErrorResponse("directory_batch_failed", 409)
            if set(remove) != {item["id"] for item in _remote_removals(header, documents, rows)}:
                raise ImportErrorResponse("invalid_removal", 409)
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
        feishu = header["remote_kind"] == "feishu"
        return DirectoryPreparation(
            version,
            plans,
            removing,
            skipped,
            github_batch=batch if remote and not feishu else None,
            feishu_batch=batch if feishu else None,
        )

    def process_next(self) -> bool:
        with self.registry.database.transaction() as db:
            row = db.execute(
                """WITH candidate AS (
                    SELECT f.library_id,f.batch_id,f.ordinal,b.source_id,s.name AS source_name
                    FROM directory_files f
                    JOIN directory_batches b ON (b.library_id,b.id)=(f.library_id,f.batch_id)
                    JOIN directory_sources s ON (s.library_id,s.id)=(b.library_id,b.source_id)
                    WHERE ((f.status='queued' AND f.next_attempt <= clock_timestamp())
                        OR (f.status='processing' AND f.lease_until <= clock_timestamp()))
                    AND (b.remote_commit IS NULL OR b.collected_at IS NOT NULL)
                    AND NOT EXISTS (
                        SELECT 1 FROM remote_ingestion_sources g
                        WHERE g.library_id=f.library_id AND g.isolated
                    )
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
        try:
            suffix = PurePosixPath(row["path"]).suffix.lower()
            raw = self._read_original(row)
            parsed = self._parse(row, suffix, raw)
            if parsed is not None:
                self._complete(row, suffix, parsed)
        except ImportErrorResponse as exc:
            self._update_job(row, {"status": "failed", "error": exc.code})
        except ModuleNotFoundError:
            self._update_job(row, {"status": "failed", "error": "parser_dependency_missing"})
        except (UnicodeError, ValueError, OSError):
            code = "invalid_text" if suffix in TEXT_SUFFIXES else "invalid_document"
            self._update_job(row, {"status": "failed", "error": code})
        return True

    def _update_job(self, row: Mapping[str, Any], values: dict[str, Any]) -> None:
        # The update keys are internal and mapped to SQL identifiers, never interpolated.
        from psycopg import sql  # noqa: PLC0415

        fields = sql.SQL(", ").join(sql.SQL("{}=%s").format(sql.Identifier(key)) for key in values)
        with self.registry.database.transaction() as db:
            db.execute(
                sql.SQL("""UPDATE directory_files SET {},lease_until=NULL
                WHERE library_id=%s AND batch_id=%s AND ordinal=%s AND attempt=%s
                    AND status='processing' AND lease_until > clock_timestamp()""").format(fields),
                (
                    *values.values(),
                    row["library_id"],
                    row["batch_id"],
                    row["ordinal"],
                    row["attempt"],
                ),
            )

    def _complete(self, row: dict[str, Any], suffix: str, parsed: ParsedFile) -> None:
        text = "\n\n".join(block.text for block in parsed.blocks)
        snapshot = asdict(parsed)
        if not text.strip() and parsed.warnings:
            self._update_job(
                row,
                {"status": "failed", "error": "empty_document", "parsed_result": Jsonb(snapshot)},
            )
            return
        revision = [
            row["source_id"],
            row["source_name"],
            row["path"],
            row["original_sha256"],
            snapshot,
        ]
        if row["remote_mounts"] is not None:
            revision.append(row["remote_mounts"])
        row["revision_id"] = fingerprint(revision)
        if suffix not in TEXT_SUFFIXES:
            row["parsed_result"] = snapshot
        plan = _plan(row, text)
        snapshot["positions"] = {
            chunk.chunk_id: chunk.block for chunk in plan.chunks if chunk.block is not None
        }
        self._update_job(
            row,
            {
                "status": "ready",
                "error": None,
                "parsed_text": text,
                "parser_version": parsed.parser,
                "parsed_result": Jsonb(snapshot) if suffix not in TEXT_SUFFIXES else None,
                "revision_id": row["revision_id"],
                "document_sha256": plan.document_sha256,
                "metadata_fingerprint": plan.metadata_fingerprint,
                "chunks": len(plan.chunks),
            },
        )

    def _parse(self, row: dict[str, Any], suffix: str, raw: bytes) -> ParsedFile | None:
        if row["remote_format"]:
            return parse_feishu(row["remote_format"], raw)
        if suffix in TEXT_SUFFIXES:
            return ParsedFile(_PARSER, (Block("原件正文", raw.decode("utf-8")),))
        if suffix not in IMAGE_SUFFIXES:
            return parse_local(suffix, raw)
        return self._parse_image(row, suffix, raw)

    def _parse_image(self, row: dict[str, Any], suffix: str, raw: bytes) -> ParsedFile | None:
        with self.registry.database.transaction() as db:
            if library_isolated(db, row["library_id"]):
                self._defer(row, seconds=60, error="library_isolated")
                return None
        if row["cloud_job"] == "":
            raise ImportErrorResponse("paddle_submission_unknown")
        if self.paddle_libraries is not None and row["library_id"] not in self.paddle_libraries:
            raise ImportErrorResponse("paddle_library_disabled")
        paddle = self.paddle
        if paddle is None:
            raise ImportErrorResponse("paddle_credentials")
        if job := row["cloud_job"]:
            return self._poll_image(paddle, job, row)
        validate_image(suffix, raw)
        reason = self._reserve_submission(row, paddle.model)
        if reason:
            self._defer(row, seconds=60, error=reason)
            return None
        try:
            job = paddle.submit(suffix, raw)
        except ImportErrorResponse as exc:
            if exc.code == "paddle_quota":
                self._defer(row, seconds=300, error=exc.code, cloud_job=None)
            elif exc.code != "paddle_submission_unknown":
                self._update_job(row, {"status": "failed", "error": exc.code, "cloud_job": None})
            else:
                raise
        else:
            self._defer(row, seconds=5, cloud_job=job)
        return None

    def _poll_image(self, paddle: PaddleOCR, job: str, row: dict[str, Any]) -> ParsedFile | None:
        try:
            parsed = paddle.poll(job)
        except ImportErrorResponse as exc:
            if exc.code not in {"paddle_quota", "paddle_request_failed"}:
                raise
            self._defer(row, seconds=60, error=exc.code)
            return None
        if parsed is not None:
            return ParsedFile(f"aistudio-{row['cloud_model']}", parsed.blocks, parsed.warnings)
        self._defer(row, seconds=5)
        return None

    def _reserve_submission(self, row: Mapping[str, Any], model: str) -> str | None:
        with self.registry.database.transaction() as db:
            db.execute("SELECT pg_advisory_xact_lock(1146113869)")
            running = db.execute(
                """SELECT count(*) AS total FROM directory_files
                WHERE status IN ('queued','processing') AND cloud_job IS NOT NULL"""
            ).fetchone()
            assert running is not None
            if running["total"] >= self.paddle_concurrency:
                return "paddle_capacity"
            spent = db.execute(
                """INSERT INTO directory_ocr_budget(day,submitted)
                SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date, 1 WHERE %s > 0
                ON CONFLICT(day) DO UPDATE SET submitted=directory_ocr_budget.submitted+1
                WHERE directory_ocr_budget.submitted < %s RETURNING submitted""",
                (self.paddle_budget, self.paddle_budget),
            ).fetchone()
            if spent is None:
                return "paddle_daily_budget"
            cursor = db.execute(
                """UPDATE directory_files SET cloud_job='',cloud_model=%s
                WHERE (library_id,batch_id,ordinal,attempt)=(%s,%s,%s,%s)
                    AND status='processing' AND lease_until > clock_timestamp()""",
                (model, row["library_id"], row["batch_id"], row["ordinal"], row["attempt"]),
            )
            return None if cursor.rowcount else "paddle_capacity"

    def _defer(
        self, row: Mapping[str, Any], *, seconds: int, error: str | None = None, **values: Any
    ) -> None:
        from datetime import UTC, datetime, timedelta  # noqa: PLC0415

        self._update_job(
            row,
            {
                "status": "queued",
                "error": error,
                "next_attempt": datetime.now(UTC) + timedelta(seconds=seconds),
                **values,
            },
        )
