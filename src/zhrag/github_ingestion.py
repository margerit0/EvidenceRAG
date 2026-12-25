"""Durable, commit-pinned GitHub capture using the shared directory intake queue."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from psycopg.types.json import Jsonb

from zhrag.directory_ingestion import (
    MAX_DIRECTORY_BYTES,
    MAX_DIRECTORY_FILES,
    DirectoryIngestion,
    UploadFile,
    _component,
)
from zhrag.directory_parsers import SUPPORTED_SUFFIXES
from zhrag.github_app import GitHubApp, GitHubError, GitHubScope
from zhrag.github_credentials import GitHubCredentials
from zhrag.identity import AuditEvent, Principal, require_library, require_session
from zhrag.investigation_store import InvestigationStore
from zhrag.io_utils import publish_binary, seal_binary, staged_binary
from zhrag.library_imports import ImportErrorResponse

if TYPE_CHECKING:
    from zhrag.postgres import DatabaseSession

_LEASE = 300
_LFS = b"version https://git-lfs.github.com/spec/v1"


class _LeaseLost(Exception):
    pass


class GitHubIngestion:
    def __init__(self, directory: DirectoryIngestion, app: GitHubApp):
        self.directory, self.app = directory, app
        self.database = directory.registry.database
        self.credentials = GitHubCredentials(self.database, directory.originals)

    def create(
        self,
        actor: Principal,
        library: str,
        source: str,
        name: str,
        scope: GitHubScope,
        *,
        interval: int,
        app_id: int | None = None,
    ) -> None:
        name = _component(name)
        with self.database.transaction() as db:
            require_session(db, actor, admin=True)
            require_library(db, actor.id, library)
            policy = db.execute(
                "SELECT all_users FROM libraries WHERE id=%s FOR UPDATE", (library,)
            ).fetchone()
            if not policy or policy["all_users"]:
                raise ImportErrorResponse("github_private_library_required", 409)
            if (
                app_id is not None
                and not db.execute(
                    "SELECT 1 FROM github_apps WHERE library_id=%s AND app_id=%s", (library, app_id)
                ).fetchone()
            ):
                raise ImportErrorResponse("github_app_not_configured", 409)
            cursor = db.execute(
                "INSERT INTO directory_sources VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (library, source, name),
            )
            if not cursor.rowcount:
                former = db.execute(
                    """SELECT s.name,g.installation,g.repository_id,g.owner,g.repository,
                    g.branch,g.directory,g.interval_seconds,g.app_id FROM directory_sources s
                    JOIN github_sources g ON (g.library_id,g.source_id)=(s.library_id,s.id)
                    WHERE s.library_id=%s AND s.id=%s""",
                    (library, source),
                ).fetchone()
                if former != {
                    "name": name,
                    **asdict(scope),
                    "interval_seconds": interval,
                    "app_id": app_id,
                }:
                    raise ImportErrorResponse("idempotency_conflict", 409)
                return
            db.execute(
                """INSERT INTO github_sources
                (library_id,source_id,actor_id,installation,repository_id,owner,repository,
                branch,directory,interval_seconds,app_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (library, source, actor.id, *asdict(scope).values(), interval, app_id),
            )
            self._audit(db, library, source, "create", actor.id)

    @staticmethod
    def _audit(
        db: DatabaseSession, library: str, source: str, action: str, actor: str | None
    ) -> None:
        AuditEvent(
            f"github.source.{action}", "github_source", source, source, actor, library_id=library
        ).write(db)

    def command(self, actor: Principal, library: str, source: str, action: str) -> None:
        with self.database.transaction() as db:
            require_session(db, actor, admin=True)
            db.execute("SELECT id FROM libraries WHERE id=%s FOR UPDATE", (library,))
            require_library(db, actor.id, library, allow_isolated=True)
            row = db.execute(
                """SELECT isolated,access_rechecked,lease_until IS NOT NULL AS checking
                FROM github_sources
                WHERE library_id=%s AND source_id=%s FOR UPDATE""",
                (library, source),
            ).fetchone()
            if row is None:
                raise ImportErrorResponse("github_source_not_found", 404)
            if action == "restore":
                if not row["isolated"] or not row["access_rechecked"] or row["checking"]:
                    raise ImportErrorResponse("github_access_unverified", 409)
                db.execute(
                    """UPDATE github_sources SET isolated=false,access_rechecked=false,
                    next_check=clock_timestamp() WHERE library_id=%s AND source_id=%s""",
                    (library, source),
                )
            elif action == "isolate":
                db.execute(
                    """UPDATE github_sources SET isolated=true,access_rechecked=false,
                    error='github_isolated',pending_commit=NULL,pending_batch=NULL,
                    lease_until=NULL,attempt=attempt+1,next_check='infinity'
                    WHERE library_id=%s AND source_id=%s""",
                    (library, source),
                )
                InvestigationStore(self.database).fence_library(db, library)
            else:
                db.execute(
                    """UPDATE github_sources SET next_check=clock_timestamp(),access_rechecked=false
                    WHERE library_id=%s AND source_id=%s""",
                    (library, source),
                )
            self._audit(db, library, source, action, actor.id)

    def process_next(self) -> bool:
        with self.database.transaction() as db:
            row = db.execute(
                """WITH candidate AS (
                    SELECT library_id,source_id FROM github_sources
                    WHERE next_check <= clock_timestamp()
                    AND (lease_until IS NULL OR lease_until <= clock_timestamp())
                    ORDER BY next_check,library_id,source_id FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE github_sources g SET
                    lease_until=clock_timestamp() + %s * interval '1 second', attempt=g.attempt+1
                FROM candidate c
                WHERE (g.library_id,g.source_id)=(c.library_id,c.source_id) RETURNING g.*""",
                (_LEASE,),
            ).fetchone()
        if row is None:
            return False
        try:
            try:
                self._capture(row)
            except GitHubError as exc:
                self._failure(row, exc)
            except OSError:
                self._failure(row, GitHubError("original_unavailable"))
        except _LeaseLost:
            pass
        return True

    @staticmethod
    def _key(row: dict[str, Any]) -> tuple[str, str]:
        return row["library_id"], row["source_id"]

    def _fence(self, db: DatabaseSession, row: dict[str, Any]) -> None:
        cursor = db.execute(
            """UPDATE github_sources SET lease_until=clock_timestamp() + %s * interval '1 second'
            WHERE library_id=%s AND source_id=%s AND attempt=%s
            AND lease_until > clock_timestamp()""",
            (_LEASE, *self._key(row), row["attempt"]),
        )
        if not cursor.rowcount:
            raise _LeaseLost

    def _failure(self, row: dict[str, Any], exc: GitHubError) -> None:
        with self.database.transaction() as db:
            if exc.isolate:
                db.execute("SELECT id FROM libraries WHERE id=%s FOR UPDATE", (row["library_id"],))
            self._fence(db, row)
            if exc.isolate:
                db.execute(
                    """UPDATE github_sources SET isolated=true,access_rechecked=false,
                    pending_commit=NULL,pending_batch=NULL,lease_until=NULL,next_check='infinity',
                    error=%s WHERE library_id=%s AND source_id=%s""",
                    (exc.code, *self._key(row)),
                )
                InvestigationStore(self.database).fence_library(db, row["library_id"])
                self._audit(db, *self._key(row), "access_unverified", None)
            else:
                db.execute(
                    """UPDATE github_sources SET lease_until=NULL,error=%s,access_rechecked=false,
                    next_check=clock_timestamp() + %s * interval '1 second'
                    WHERE library_id=%s AND source_id=%s""",
                    (exc.code, exc.retry, *self._key(row)),
                )

    def _capture(self, row: dict[str, Any]) -> None:
        scope = GitHubScope(
            *(
                row[key]
                for key in (
                    "installation",
                    "repository_id",
                    "owner",
                    "repository",
                    "branch",
                    "directory",
                )
            )
        )
        app = (
            self.app
            if row["app_id"] is None
            else self.credentials.app(row["library_id"], row["app_id"])
        )
        head = app.head(scope)
        library, source = self._key(row)
        pending = row["pending_commit"]
        batch = row["pending_batch"]
        # A head change can fix a malformed tree or oversized file in an unlisted snapshot.
        if (
            pending != head
            and batch is None
            and row["error"]
            in {
                "github_tree_limit",
                "github_tree_incomplete",
                "github_directory_limit",
                "invalid_directory_path",
                "unsupported_file",
                "file_too_large",
                "binary_file_too_large",
            }
        ):
            pending = None
        with self.database.transaction() as db:
            self._fence(db, row)
            former = db.execute(
                "SELECT remote_commit FROM directory_batches WHERE library_id=%s AND id=%s",
                (library, row["last_batch"]),
            ).fetchone()
            if (
                (not row["isolated"] or row["access_rechecked"])
                and not pending
                and former
                and former["remote_commit"] == head
            ):
                self._finish(db, row, row["last_batch"])
                return
            commit = pending or head
            db.execute(
                """UPDATE github_sources SET pending_commit=%s
                WHERE library_id=%s AND source_id=%s""",
                (commit, library, source),
            )
        if batch is None:
            batch = self._manifest(row, scope, commit, app)
        self._download(row, scope, batch, app)
        with self.database.transaction() as db:
            self._fence(db, row)
            self._finish(db, row, batch)

    def _finish(self, db: DatabaseSession, row: dict[str, Any], batch: str) -> None:
        db.execute(
            """UPDATE directory_batches SET collected_at=clock_timestamp()
            WHERE library_id=%s AND id=%s AND collected_at IS NULL""",
            (row["library_id"], batch),
        )
        db.execute(
            """UPDATE github_sources SET last_checked=clock_timestamp(),last_batch=%s,
            access_rechecked=isolated,pending_commit=NULL,pending_batch=NULL,lease_until=NULL,
            error=NULL,next_check=clock_timestamp() + interval_seconds * interval '1 second'
            WHERE library_id=%s AND source_id=%s""",
            (batch, *self._key(row)),
        )

    def _manifest(
        self, row: dict[str, Any], scope: GitHubScope, commit: str, app: GitHubApp
    ) -> str:
        def heartbeat() -> None:
            with self.database.transaction() as db:
                self._fence(db, row)

        files: list[tuple[str, int, str, str]] = []
        skipped: list[dict[str, str]] = []
        total_size = 0
        for path, entry in app.tree(scope, commit, heartbeat):
            mode = entry["mode"]
            if mode in {"120000", "160000"}:
                skipped.append(
                    {"path": path, "reason": "symlink" if mode == "120000" else "submodule"}
                )
                continue
            if mode == "040000" or PurePosixPath(path).suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            size = entry.get("size")
            if type(size) is not int:
                raise GitHubError("github_invalid_response")
            try:
                # Validate size and download name. The identity keeps the exact Git path.
                UploadFile.normalize(path, size)
            except ImportErrorResponse as exc:
                raise GitHubError(exc.code) from None
            total_size += size
            if len(files) >= MAX_DIRECTORY_FILES or total_size > MAX_DIRECTORY_BYTES:
                raise GitHubError("github_directory_limit")
            full_path = f"{scope.directory}/{path}" if scope.directory else path
            files.append((path, size, entry["sha"], scope.permalink(commit, full_path)))
        batch = uuid.uuid4().hex
        library, source = self._key(row)
        with self.database.transaction() as db:
            self._fence(db, row)
            db.execute(
                """INSERT INTO directory_batches
                (library_id,id,source_id,actor_id,request_fingerprint,remote_commit,remote_skipped)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (library, batch, source, row["actor_id"], commit, commit, Jsonb(skipped)),
            )
            with db.cursor() as writer:
                writer.executemany(
                    """INSERT INTO directory_files
                    (library_id,batch_id,ordinal,path,normalized_path,size,remote_blob,remote_url)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    [
                        (library, batch, n, path, path, size, blob, link)
                        for n, (path, size, blob, link) in enumerate(sorted(files))
                    ],
                )
            if row["last_batch"] and not row["isolated"]:
                db.execute(
                    """UPDATE directory_files f SET
                    (status,original_sha256,parsed_text,parser_version,document_sha256,
                    metadata_fingerprint,chunks,parsed_result,revision_id,remote_url,cloud_job) =
                    (p.status,p.original_sha256,p.parsed_text,p.parser_version,p.document_sha256,
                    p.metadata_fingerprint,p.chunks,p.parsed_result,p.revision_id,p.remote_url,p.cloud_job)
                    FROM directory_files p WHERE f.library_id=%s AND f.batch_id=%s
                    AND p.library_id=f.library_id AND p.batch_id=%s AND p.status='ready'
                    AND p.normalized_path=f.normalized_path AND p.remote_blob=f.remote_blob""",
                    (library, batch, row["last_batch"]),
                )
            db.execute(
                """UPDATE github_sources SET pending_batch=%s
                WHERE library_id=%s AND source_id=%s""",
                (batch, library, source),
            )
        return batch

    def _download(
        self, row: dict[str, Any], scope: GitHubScope, batch: str, app: GitHubApp
    ) -> None:
        library = row["library_id"]
        with self.database.transaction() as db:
            pending = db.execute(
                """SELECT ordinal,path,size,remote_blob FROM directory_files
                WHERE library_id=%s AND batch_id=%s AND status='awaiting_upload'
                ORDER BY ordinal""",
                (library, batch),
            ).fetchall()
        for file in pending:
            with self.database.transaction() as db:
                self._fence(db, row)
            raw = app.blob(scope, file["remote_blob"], file["size"])
            if raw.startswith(_LFS + b"\n") or raw.startswith(_LFS + b"\r\n"):
                self._skip_lfs(row, batch, file)
                continue
            digest = hashlib.sha256(raw).hexdigest()
            with staged_binary(self.directory.originals) as (staged, stream):
                stream.write(raw)
                seal_binary(stream)
                with self.database.transaction() as db:
                    self._fence(db, row)
                    publish_binary(staged, self.directory._blob(library, digest))
                    db.execute(
                        """UPDATE directory_files SET status='queued',original_sha256=%s
                        WHERE library_id=%s AND batch_id=%s AND ordinal=%s""",
                        (digest, library, batch, file["ordinal"]),
                    )

    def _skip_lfs(self, row: dict[str, Any], batch: str, file: dict[str, Any]) -> None:
        with self.database.transaction() as db:
            self._fence(db, row)
            db.execute(
                "DELETE FROM directory_files WHERE library_id=%s AND batch_id=%s AND ordinal=%s",
                (row["library_id"], batch, file["ordinal"]),
            )
            db.execute(
                """UPDATE directory_batches SET remote_skipped=remote_skipped || %s
                WHERE library_id=%s AND id=%s""",
                (Jsonb([{"path": file["path"], "reason": "lfs"}]), row["library_id"], batch),
            )
