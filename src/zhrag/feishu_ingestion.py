"""Durable Feishu Wiki and Drive reconciliation through the shared intake queue."""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
import uuid
from dataclasses import asdict
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from psycopg.types.json import Jsonb

from zhrag import feishu_content
from zhrag.directory_ingestion import (
    MAX_BINARY_BYTES,
    MAX_DIRECTORY_BYTES,
    MAX_DIRECTORY_FILES,
    DirectoryIngestion,
    UploadFile,
    _component,
)
from zhrag.directory_parsers import SUPPORTED_SUFFIXES
from zhrag.feishu_app import FeishuApp, FeishuError, FeishuScope, identifier, mapping, page
from zhrag.feishu_credentials import FeishuCredentials
from zhrag.identity import AuditEvent, Principal, require_library, require_session
from zhrag.investigation_store import InvestigationStore, fingerprint
from zhrag.io_utils import publish_binary, seal_binary, staged_binary
from zhrag.library_imports import ImportErrorResponse

if TYPE_CHECKING:
    from collections.abc import Callable

    from zhrag.postgres import DatabaseSession

_LEASE = 300
_ENTRY_LIMIT = 1000
_NATIVE = {"docx", "sheet"}
_RESTART = {"feishu_cursor_invalid", "feishu_inventory_changed", "feishu_directory_limit"}


class _LeaseLost(Exception):
    pass


def _name(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("invalid_feishu_name")
    # Feishu titles can contain characters that are invalid in a download filename on Windows.
    value = re.sub(r'[/\\<>:"|?*\x00-\x1f\x7f]', "＿", unicodedata.normalize("NFC", value))
    return value[:140].strip().rstrip(".").rstrip() or "未命名"


def _scan() -> dict[str, Any]:
    return {"frontier": [], "mounts": {}, "page_count": 0, "started": False}


def _audit(db: DatabaseSession, key: tuple[str, str], action: str, actor: str | None) -> None:
    library, source = key
    AuditEvent(
        f"feishu.source.{action}", "feishu_source", source, source, actor, library_id=library
    ).write(db)


class FeishuIngestion:
    def __init__(self, directory: DirectoryIngestion, app: FeishuApp):
        self.directory, self.app = directory, app
        self.database = directory.registry.database
        self.credentials = FeishuCredentials(self.database, directory.originals)

    def create(
        self,
        actor: Principal,
        library: str,
        source: str,
        name: str,
        scope: FeishuScope,
        *,
        interval: int,
        use_saved_app: bool = False,
    ) -> None:
        name = _component(name)
        with self.database.transaction() as db:
            require_session(db, actor, admin=True)
            policy = db.execute(
                "SELECT all_users FROM libraries WHERE id=%s FOR UPDATE", (library,)
            ).fetchone()
            require_library(db, actor.id, library)
            if not policy or policy["all_users"]:
                raise ImportErrorResponse("feishu_private_library_required", 409)
            credential_app_id = scope.app_id if use_saved_app else None
            if (
                use_saved_app
                and not db.execute(
                    "SELECT 1 FROM feishu_apps WHERE library_id=%s AND app_id=%s",
                    (library, scope.app_id),
                ).fetchone()
            ):
                raise ImportErrorResponse("feishu_app_not_configured", 409)
            cursor = db.execute(
                "INSERT INTO directory_sources VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (library, source, name),
            )
            if not cursor.rowcount:
                former = db.execute(
                    """SELECT s.name,f.app_id,f.kind,f.root_token,f.web_host,f.interval_seconds,
                    f.credential_app_id
                    FROM directory_sources s JOIN feishu_sources f
                    ON (f.library_id,f.source_id)=(s.library_id,s.id)
                    WHERE s.library_id=%s AND s.id=%s""",
                    (library, source),
                ).fetchone()
                if former != {
                    "name": name,
                    **asdict(scope),
                    "interval_seconds": interval,
                    "credential_app_id": credential_app_id,
                }:
                    raise ImportErrorResponse("idempotency_conflict", 409)
                return
            db.execute(
                """INSERT INTO feishu_sources
                (library_id,source_id,actor_id,app_id,kind,root_token,web_host,interval_seconds,
                credential_app_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    library,
                    source,
                    actor.id,
                    scope.app_id,
                    scope.kind,
                    scope.root_token,
                    scope.web_host,
                    interval,
                    credential_app_id,
                ),
            )
            _audit(db, (library, source), "create", actor.id)

    def bind_app(self, actor: Principal, library: str, source: str) -> None:
        """Explicitly bind an existing source without changing its access state or scope."""
        with self.database.transaction() as db:
            require_session(db, actor, admin=True)
            policy = db.execute(
                "SELECT all_users FROM libraries WHERE id=%s FOR UPDATE", (library,)
            ).fetchone()
            require_library(db, actor.id, library, allow_isolated=True)
            if not policy or policy["all_users"]:
                raise ImportErrorResponse("feishu_private_library_required", 409)
            row = db.execute(
                """SELECT app_id,credential_app_id,lease_until > clock_timestamp() AS checking
                FROM feishu_sources WHERE library_id=%s AND source_id=%s FOR UPDATE""",
                (library, source),
            ).fetchone()
            if row is None:
                raise ImportErrorResponse("feishu_source_not_found", 404)
            if row["checking"]:
                raise ImportErrorResponse("feishu_source_busy", 409)
            if not db.execute(
                "SELECT 1 FROM feishu_apps WHERE library_id=%s AND app_id=%s",
                (library, row["app_id"]),
            ).fetchone():
                raise ImportErrorResponse("feishu_app_not_configured", 409)
            if row["credential_app_id"] == row["app_id"]:
                return
            db.execute(
                """UPDATE feishu_sources SET credential_app_id=app_id,
                checkpoint=NULL,access_rechecked=false WHERE library_id=%s AND source_id=%s""",
                (library, source),
            )
            _audit(db, (library, source), "configure_app", actor.id)

    def command(self, actor: Principal, library: str, source: str, action: str) -> None:
        key = (library, source)
        with self.database.transaction() as db:
            require_session(db, actor, admin=True)
            db.execute("SELECT id FROM libraries WHERE id=%s FOR UPDATE", (library,))
            require_library(db, actor.id, library, allow_isolated=True)
            row = db.execute(
                """SELECT isolated,access_rechecked,lease_until IS NOT NULL AS checking,
                next_check > clock_timestamp() AS current
                FROM feishu_sources WHERE library_id=%s AND source_id=%s FOR UPDATE""",
                key,
            ).fetchone()
            if row is None:
                raise ImportErrorResponse("feishu_source_not_found", 404)
            if action == "restore":
                if (
                    not row["isolated"]
                    or not row["access_rechecked"]
                    or row["checking"]
                    or not row["current"]
                ):
                    raise ImportErrorResponse("feishu_access_unverified", 409)
                db.execute(
                    """UPDATE feishu_sources SET isolated=false,access_rechecked=false
                    WHERE library_id=%s AND source_id=%s""",
                    key,
                )
                # Drafts prepared before isolation require a fresh base generation.
                db.execute(
                    "UPDATE libraries SET release_generation=release_generation+1 WHERE id=%s",
                    (library,),
                )
            elif action == "isolate":
                self._isolate(db, key, "feishu_isolated", None, None)
            else:
                db.execute(
                    """UPDATE feishu_sources SET next_check=clock_timestamp(),access_rechecked=false
                    WHERE library_id=%s AND source_id=%s""",
                    key,
                )
            _audit(db, key, action, actor.id)

    def _isolate(
        self,
        db: DatabaseSession,
        key: tuple[str, str],
        code: str,
        step: str | None,
        path: str | None,
    ) -> None:
        db.execute(
            """UPDATE feishu_sources SET isolated=true,access_rechecked=false,
            error=%s,error_step=%s,error_path=%s,checkpoint=NULL,lease_until=NULL,
            attempt=attempt+1,next_check='infinity' WHERE library_id=%s AND source_id=%s""",
            (code, step, path, *key),
        )
        InvestigationStore(self.database).fence_library(db, key[0])

    @staticmethod
    def _key(row: dict[str, Any]) -> tuple[str, str]:
        return row["library_id"], row["source_id"]

    def _fence(self, db: DatabaseSession, row: dict[str, Any]) -> None:
        if not db.execute(
            """UPDATE feishu_sources SET lease_until=clock_timestamp() + %s * interval '1 second'
            WHERE library_id=%s AND source_id=%s AND attempt=%s
            AND lease_until > clock_timestamp()""",
            (_LEASE, *self._key(row), row["attempt"]),
        ).rowcount:
            raise _LeaseLost

    def _save(self, row: dict[str, Any], state: dict[str, Any]) -> None:
        with self.database.transaction() as db:
            self._fence(db, row)
            db.execute(
                "UPDATE feishu_sources SET checkpoint=%s WHERE library_id=%s AND source_id=%s",
                (Jsonb(state), *self._key(row)),
            )

    def process_next(self) -> bool:
        with self.database.transaction() as db:
            row = db.execute(
                """WITH candidate AS (
                    SELECT library_id,source_id FROM feishu_sources
                    WHERE next_check <= clock_timestamp()
                    AND (lease_until IS NULL OR lease_until <= clock_timestamp())
                    ORDER BY next_check,library_id,source_id FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE feishu_sources f SET
                    lease_until=clock_timestamp() + %s * interval '1 second',attempt=f.attempt+1,
                    access_rechecked=false
                FROM candidate c
                WHERE (f.library_id,f.source_id)=(c.library_id,c.source_id) RETURNING f.*""",
                (_LEASE,),
            ).fetchone()
        if row is None:
            return False
        try:
            try:
                collector = self
                if row["credential_app_id"] is not None:
                    collector = FeishuIngestion(
                        self.directory,
                        self.credentials.app(row["library_id"], row["credential_app_id"]),
                    )
                collector._reconcile(row)
            except (FeishuError, ImportErrorResponse, ValueError, OSError) as exc:
                self._failed(row, self._error(exc))
        except _LeaseLost:
            pass
        return True

    @staticmethod
    def _error(exc: Exception) -> FeishuError:
        if isinstance(exc, FeishuError):
            return exc
        if isinstance(exc, ImportErrorResponse):
            return FeishuError(exc.code)
        return FeishuError(
            "original_unavailable" if isinstance(exc, OSError) else "feishu_invalid_response"
        )

    def _failed(self, row: dict[str, Any], exc: FeishuError) -> None:
        key = self._key(row)
        step, path = row.get("step"), row.get("path")
        with self.database.transaction() as db:
            if exc.isolate:
                db.execute("SELECT id FROM libraries WHERE id=%s FOR UPDATE", (key[0],))
            self._fence(db, row)
            if exc.isolate:
                self._isolate(db, key, exc.code, step, path)
                _audit(db, key, "access_unverified", None)
            else:
                db.execute(
                    """UPDATE feishu_sources SET lease_until=NULL,error=%s,error_step=%s,
                    error_path=%s,checkpoint=CASE WHEN %s THEN NULL ELSE checkpoint END,
                    next_check=clock_timestamp() + %s * interval '1 second'
                    WHERE library_id=%s AND source_id=%s""",
                    (exc.code, step, path, exc.code in _RESTART, exc.retry, *key),
                )

    def _reconcile(self, row: dict[str, Any]) -> None:
        scope = FeishuScope(row["app_id"], row["kind"], row["root_token"], row["web_host"])
        state = row["checkpoint"]
        if not state or time.time() - state["created"] > 1800:
            state = {"scan": _scan(), "captures": {}, "errors": {}, "created": time.time()}
        row.update(step="list", path=None)
        self._inventory(row, scope, state, "scan")
        if "verify" not in state:
            self._download(row, scope, state)
            state["verify"] = _scan()
            self._save(row, state)
        row.update(step="verify", path=None)
        self._inventory(row, scope, state, "verify")
        if state["scan"]["mounts"] != state["verify"]["mounts"]:
            raise FeishuError("feishu_inventory_changed")
        self._finish(row, state)

    def _inventory(  # noqa: PLR0912
        self, row: dict[str, Any], scope: FeishuScope, state: dict[str, Any], field: str
    ) -> None:
        scan = state[field]
        if not scan["started"]:
            if scope.kind == "wiki":
                raw = mapping(
                    self.app.get(scope, "/wiki/v2/spaces/get_node", token=scope.root_token).get(
                        "node"
                    )
                )
                if raw.get("node_token") != scope.root_token:
                    raise ValueError("invalid_feishu_root")
                space = identifier(str(raw.get("space_id", "")))
                if not space.isdecimal():
                    raise ValueError("invalid_feishu_space")
                scan["space"] = space
                self._add(scope, scan, raw, "", (), root=True)
            else:
                scan["frontier"].append(
                    {
                        "token": scope.root_token,
                        "path": "",
                        "parents": [scope.root_token],
                        "cursors": [],
                    }
                )
            scan["started"] = True
            self._save(row, state)

        while scan["frontier"]:
            folder = scan["frontier"][0]
            token, path, parents, cursors = (
                folder[key] for key in ("token", "path", "parents", "cursors")
            )
            row["path"] = path or None
            params = {"page_token": cursors[-1]} if cursors else {}
            if scope.kind == "wiki":
                endpoint = f"/wiki/v2/spaces/{scan['space']}/nodes"
                data = self.app.get(
                    scope, endpoint, parent_node_token=token, page_size=50, **params
                )
                items, cursor = page(data, "items")
            else:
                data = self.app.get(
                    scope, "/drive/v1/files", folder_token=token, page_size=50, **params
                )
                items, cursor = page(data, "files", "next_page_token")
            if cursor in cursors:
                raise FeishuError("feishu_cursor_invalid")
            if cursor is None:
                scan["frontier"].pop(0)
            else:
                cursors.append(cursor)
            scan["page_count"] += 1
            for item in items:
                self._add(scope, scan, item, path, parents)
            if len(scan["mounts"]) > _ENTRY_LIMIT or scan["page_count"] > _ENTRY_LIMIT:
                raise FeishuError("feishu_directory_limit")
            self._save(row, state)

    @staticmethod
    def _add(
        scope: FeishuScope,
        scan: dict[str, Any],
        raw: dict[str, Any],
        path: str,
        parents: tuple[str, ...] | list[str],
        *,
        root: bool = False,
    ) -> None:
        wiki = scope.kind == "wiki"
        mount = identifier(raw.get("node_token" if wiki else "token"))
        parent = raw.get("parent_node_token" if wiki else "parent_token")
        if parents and parent and parent != parents[-1]:
            raise FeishuError("feishu_inventory_changed")
        kind = identifier(raw.get("obj_type" if wiki else "type"))
        token = identifier(raw.get("obj_token")) if wiki else mount
        name = _name(raw.get("title" if wiki else "name"))
        path = f"{path}/{name}" if path else name
        modified = raw.get("obj_edit_time" if wiki else "modified_time")
        if modified is not None and not (
            type(modified) is int or (isinstance(modified, str) and modified.isdecimal())
        ):
            raise ValueError("invalid_feishu_modified")
        descend = kind == "folder"
        reason = None
        if wiki:
            if type(raw.get("has_child")) is not bool or str(raw.get("space_id")) != scan["space"]:
                raise ValueError("invalid_feishu_node")
            shortcut = raw.get("node_type") == "shortcut"
            descend = (root or raw["has_child"]) and not shortcut
            if root and shortcut:
                raise FeishuError("feishu_shortcut_root")
        elif kind == "shortcut":
            shortcut_info = mapping(raw.get("shortcut_info"))
            kind = identifier(shortcut_info.get("target_type"))
            token = identifier(shortcut_info.get("target_token"))
            if kind == "folder":
                reason = "feishu_folder_shortcut"
        link = (
            scope.link("wiki", mount)
            if wiki
            else (scope.link(kind, token) if kind in {"docx", "sheet", "file"} else "")
        )
        entry = {
            "kind": kind,
            "token": token,
            "path": path,
            "link": link,
            "modified": modified,
            "reason": reason,
        }
        if mount in scan["mounts"]:
            raise FeishuError("feishu_inventory_changed")
        scan["mounts"][mount] = entry
        if len(path.encode()) > 490 or len(parents) >= 32:
            raise FeishuError("feishu_directory_limit")
        if descend:
            scan["frontier"].append(
                {"token": mount, "path": path, "parents": [*parents, mount], "cursors": []}
            )

    @staticmethod
    def _group(
        mounts: dict[str, Any],
    ) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, str]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        skipped = []
        for mount, entry in sorted(mounts.items()):
            kind, token, path = (entry[key] for key in ("kind", "token", "path"))
            if kind in _NATIVE or kind == "file":
                grouped.setdefault(f"{kind}/{token}", []).append({"id": mount, **entry})
            elif kind != "folder" or entry["reason"]:
                skipped.append(
                    {"path": path, "reason": entry["reason"] or f"feishu_unsupported:{kind}"}
                )
        for key, entries in list(grouped.items()):
            if not key.startswith("file/"):
                continue
            supported = [
                item
                for item in entries
                if PurePosixPath(item["path"]).suffix.lower() in SUPPORTED_SUFFIXES
            ]
            if not supported:
                skipped.extend(
                    {"path": item["path"], "reason": "feishu_unsupported:file"} for item in entries
                )
                del grouped[key]
                continue
            primary = min(supported, key=lambda item: item["id"] != item["token"])
            grouped[key] = [primary, *(item for item in entries if item is not primary)]
        return grouped, skipped

    def _download(self, row: dict[str, Any], scope: FeishuScope, state: dict[str, Any]) -> None:
        grouped, state["skipped"] = self._group(state["scan"]["mounts"])
        if len(grouped) > MAX_DIRECTORY_FILES:
            raise FeishuError("feishu_directory_limit")
        error: FeishuError | None = None
        for key, mounts in grouped.items():
            if key in state["captures"]:
                continue
            row.update(
                step="read" if mounts[0]["kind"] in _NATIVE else "download", path=mounts[0]["path"]
            )

            def heartbeat() -> None:
                with self.database.transaction() as db:
                    self._fence(db, row)

            try:
                files, media_skipped = self._capture(row, scope, mounts, heartbeat)
            except (FeishuError, ImportErrorResponse, ValueError, OSError) as exc:
                error = self._error(exc)
                if error.isolate or error.code in _RESTART:
                    raise error from None
                state["errors"][key] = {
                    "path": row["path"],
                    "step": row["step"],
                    "error": error.code,
                }
                self._save(row, state)
                if error.code == "feishu_rate_limited":
                    raise error from None
                continue
            state["captures"][key] = {"files": files, "skipped": media_skipped}
            captured = [item for capture in state["captures"].values() for item in capture["files"]]
            if (
                len(captured) > MAX_DIRECTORY_FILES
                or sum(item["size"] for item in captured) > MAX_DIRECTORY_BYTES
            ):
                raise FeishuError("feishu_directory_limit")
            if key in state["errors"]:
                del state["errors"][key]
            self._save(row, state)
        if error:
            first = next(iter(state["errors"].values()))
            row.update(step=first["step"], path=first["path"])
            raise FeishuError(first["error"], retry=error.retry)

    def _capture(
        self,
        row: dict[str, Any],
        scope: FeishuScope,
        mounts: list[dict[str, Any]],
        heartbeat: Callable[[], None],
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        kind, token = mounts[0]["kind"], mounts[0]["token"]
        skipped: list[dict[str, str]] = []
        if kind == "docx":
            revision, blocks = feishu_content.docx(self.app, scope, token, heartbeat)
            native = feishu_content.native_document(token, revision, blocks)
        elif kind == "sheet":
            native = feishu_content.sheet(self.app, scope, token, heartbeat)
        else:
            native = feishu_content.FeishuOriginal(
                self.app.download(scope, token, limit=MAX_BINARY_BYTES)
            )
        files = [self._original(row, scope, mounts, native, kind=kind, token=token)]
        if kind != "docx":
            return files, skipped
        for block, media_token, media_name, image in feishu_content.attachments(blocks):
            name = _name(media_name)
            row.update(step="download", path=f"{mounts[0]['path']} / {_name(name)}")
            heartbeat()
            name, binary = feishu_content.media(
                self.app, scope, token, media_token, name, image=image
            )
            if binary is None:
                skipped.append({"path": row["path"], "reason": "feishu_unsupported:media"})
                continue
            copies = [
                {
                    **mount,
                    "id": f"{mount['id']}/{block}",
                    "path": f"{mount['path']}/{name}",
                    "link": f"{mount['link']}#{block}",
                }
                for mount in mounts
            ]
            files.append(
                self._original(
                    row, scope, copies, binary, kind="media", token=f"{token}/{block}/{media_token}"
                )
            )
            if (
                len(files) > MAX_DIRECTORY_FILES
                or sum(item["size"] for item in files) > MAX_DIRECTORY_BYTES
            ):
                raise FeishuError("feishu_directory_limit")
        row.update(step="read", path=mounts[0]["path"])
        heartbeat()
        if feishu_content.document_revision(self.app, scope, token) != revision:
            raise FeishuError("feishu_inventory_changed")
        return files, skipped

    def _original(
        self,
        row: dict[str, Any],
        scope: FeishuScope,
        mounts: list[dict[str, Any]],
        original: feishu_content.FeishuOriginal,
        *,
        kind: str,
        token: str,
    ) -> dict[str, Any]:
        size = len(original.raw)
        suffix = f".{kind}.json" if original.format else ""
        paths = [
            {"id": mount["id"], "path": mount["path"] + suffix, "link": mount["link"]}
            for mount in mounts
        ]
        path = paths[0]["path"]
        if original.format is None:
            UploadFile.normalize(path, size)
        digest = hashlib.sha256(original.raw).hexdigest()
        library = row["library_id"]
        with staged_binary(self.directory.originals) as (staged, stream):
            stream.write(original.raw)
            seal_binary(stream)
            with self.database.transaction() as db:
                self._fence(db, row)
                publish_binary(staged, self.directory._blob(library, digest))
        return {
            "identity": f"{scope.app_id}/{kind}/{token}",
            "path": path,
            "mounts": paths,
            "url": paths[0]["link"],
            "size": size,
            "digest": digest,
            "format": original.format,
        }

    def _finish(self, row: dict[str, Any], state: dict[str, Any]) -> None:
        library, source = self._key(row)
        files = [file for capture in state["captures"].values() for file in capture["files"]]
        files.sort(key=lambda file: file["identity"])
        if (
            len(files) > MAX_DIRECTORY_FILES
            or sum(item["size"] for item in files) > MAX_DIRECTORY_BYTES
        ):
            raise FeishuError("feishu_directory_limit")
        skipped = state["skipped"] + [
            item for capture in state["captures"].values() for item in capture["skipped"]
        ]
        skipped.sort(key=lambda item: (item["path"], item["reason"]))
        present = sorted(
            {
                f"{row['app_id']}/file/{mount['token']}"
                for mount in state["scan"]["mounts"].values()
                if mount["kind"] == "file"
            }
        )
        # JSONB can reorder dictionaries when an interrupted scan resumes.
        # Keep the original fingerprint field order for already recorded batches.
        snapshot_files = [
            {
                **{key: file[key] for key in ("identity", "path")},
                "mounts": [
                    {key: mount[key] for key in ("id", "path", "link")} for mount in file["mounts"]
                ],
                **{key: file[key] for key in ("url", "size", "digest", "format")},
            }
            for file in files
        ]
        snapshot_skipped = [{"path": item["path"], "reason": item["reason"]} for item in skipped]
        revision = fingerprint([snapshot_files, snapshot_skipped, present])
        with self.database.transaction() as db:
            self._fence(db, row)
            former = db.execute(
                "SELECT remote_commit FROM directory_batches WHERE library_id=%s AND id=%s",
                (library, row["last_batch"]),
            ).fetchone()
            batch = row["last_batch"]
            if not former or former["remote_commit"] != revision or row["isolated"]:
                batch = uuid.uuid4().hex
                self._record(
                    db, row, batch, revision, files=files, skipped=skipped, present=present
                )
            db.execute(
                """UPDATE feishu_sources SET last_checked=clock_timestamp(),last_batch=%s,
                access_rechecked=isolated,checkpoint=NULL,lease_until=NULL,error=NULL,
                error_step=NULL,error_path=NULL,
                next_check=clock_timestamp()+interval_seconds*interval '1 second'
                WHERE library_id=%s AND source_id=%s""",
                (batch, library, source),
            )

    @staticmethod
    def _record(
        db: DatabaseSession,
        row: dict[str, Any],
        batch: str,
        revision: str,
        *,
        files: list[dict[str, Any]],
        skipped: list[dict[str, str]],
        present: list[str],
    ) -> None:
        library, source = FeishuIngestion._key(row)
        db.execute(
            """INSERT INTO directory_batches
            (library_id,id,source_id,actor_id,request_fingerprint,remote_commit,remote_kind,remote_skipped,remote_present,collected_at)
            VALUES (%s,%s,%s,%s,%s,%s,'feishu',%s,%s,clock_timestamp())""",
            (
                library,
                batch,
                source,
                row["actor_id"],
                revision,
                revision,
                Jsonb(skipped),
                Jsonb(present),
            ),
        )
        with db.cursor() as writer:
            writer.executemany(
                """INSERT INTO directory_files
                (library_id,batch_id,ordinal,path,normalized_path,size,original_sha256,status,
                remote_format,remote_mounts,remote_url)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'queued',%s,%s,%s)""",
                [
                    (
                        library,
                        batch,
                        n,
                        item["path"],
                        item["identity"],
                        item["size"],
                        item["digest"],
                        item["format"],
                        Jsonb(item["mounts"]),
                        item["url"],
                    )
                    for n, item in enumerate(files)
                ],
            )
        if row["last_batch"] and not row["isolated"]:
            db.execute(
                """UPDATE directory_files f SET
                (status,parsed_text,parser_version,document_sha256,metadata_fingerprint,
                chunks,parsed_result,revision_id,cloud_job) =
                (p.status,p.parsed_text,p.parser_version,p.document_sha256,p.metadata_fingerprint,
                p.chunks,p.parsed_result,p.revision_id,p.cloud_job)
                FROM directory_files p WHERE f.library_id=%s AND f.batch_id=%s
                AND p.library_id=f.library_id AND p.batch_id=%s AND p.status='ready'
                AND p.normalized_path=f.normalized_path AND p.original_sha256=f.original_sha256
                AND p.remote_mounts=f.remote_mounts""",
                (library, batch, row["last_batch"]),
            )
