"""Versioned PostgreSQL runs, checkpoints, durable events and fenced call attempts.

Only this store mutates lifecycle state. Transactions serialize commands across
processes; a lease plus monotonically increasing epoch fences late workers.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from zhrag.identity import (
    AccessDenied,
    AuditEvent,
    Principal,
    require_library,
    require_session,
    require_user,
)
from zhrag.postgres import DatabaseSession, Postgres

SCHEMA_VERSION = 1
TERMINAL = frozenset({"completed", "cancelled", "failed", "budget_exhausted", "unrecoverable"})
OWNED = frozenset({"running", "pausing", "cancelling", "resuming"})


def json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class RunConflict(Exception):
    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status
        super().__init__(code)


class LeaseLost(Exception):
    """The caller must stop; it may not commit a late external result."""


class InvestigationStore:
    def __init__(
        self, database: Postgres, *, clock: Callable[[], float] | None = None, lease: float = 15
    ):
        self.database, self.clock, self.lease = database, clock, lease

    def _now(self, db: DatabaseSession) -> float:
        if self.clock is not None:
            return self.clock()
        row = db.execute("SELECT extract(epoch FROM clock_timestamp()) AS now").fetchone()
        assert row is not None
        return float(row["now"])

    @staticmethod
    def _row(db: DatabaseSession, run_id: str, *, write: bool = True) -> dict[str, Any]:
        statement = (
            "SELECT * FROM runs WHERE id=%s FOR UPDATE"
            if write
            else "SELECT * FROM runs WHERE id=%s FOR SHARE"
        )
        row = db.execute(statement, (run_id,)).fetchone()
        if row is None:
            raise RunConflict("run_not_found", 404)
        return row

    @staticmethod
    def _scope(db: DatabaseSession, run_id: str) -> dict[str, Any] | None:
        return db.execute(
            "SELECT created_by, library_id FROM runs WHERE id=%s", (run_id,)
        ).fetchone()

    def _worker_row(self, db: DatabaseSession, run_id: str) -> dict[str, Any]:
        scope = self._scope(db, run_id)
        if scope is None:
            raise LeaseLost()
        try:
            require_user(db, scope["created_by"])
            for library_id in self._libraries(db, run_id, scope["library_id"]):
                require_library(db, scope["created_by"], library_id)
        except AccessDenied:
            raise LeaseLost() from None
        return self._row(db, run_id)

    @staticmethod
    def _libraries(db: DatabaseSession, run_id: str, fallback: str) -> list[str]:
        rows = db.execute(
            "SELECT library_id FROM investigation_libraries WHERE run_id=%s ORDER BY library_id",
            (run_id,),
        ).fetchall()
        return [row["library_id"] for row in rows] or [fallback]

    def _visible(
        self,
        db: DatabaseSession,
        run_id: str,
        actor: Principal,
        *,
        write: bool = False,
    ) -> dict[str, Any]:
        require_session(db, actor)
        scope = self._scope(db, run_id)
        if scope is None or scope["created_by"] != actor.id:
            raise AccessDenied(
                "investigation",
                run_id if scope else None,
                status=404,
                library_id=scope["library_id"] if scope else None,
            )
        try:
            for library_id in self._libraries(db, run_id, scope["library_id"]):
                require_library(db, actor.id, library_id)
        except AccessDenied:
            raise AccessDenied("investigation", run_id, library_id=scope["library_id"]) from None
        row = self._row(db, run_id, write=write)
        return row

    def _event(self, db: DatabaseSession, run_id: str, kind: str, payload: object) -> None:
        seq = self._row(db, run_id)["next_seq"]
        db.execute(
            "INSERT INTO events VALUES (%s, %s, %s, %s, %s)",
            (run_id, seq, SCHEMA_VERSION, kind, json_text(payload)),
        )
        db.execute("UPDATE runs SET next_seq=next_seq+1 WHERE id=%s", (run_id,))

    def _status(self, db: DatabaseSession, run_id: str, status: str, reason: str = "") -> None:
        db.execute(
            "UPDATE runs SET status=%s, reason=%s, version=version+1, updated_at=%s WHERE id=%s",
            (status, reason, self._now(db), run_id),
        )
        self._event(db, run_id, "state", {"status": status, "reason": reason})

    def _save_scopes(
        self,
        db: DatabaseSession,
        run_id: str,
        scopes: Mapping[str, tuple[str, str | None]],
        check_release: bool,
    ) -> None:
        for scope_id, (identity, release) in sorted(scopes.items()):
            if check_release:
                current = db.execute(
                    "SELECT active_release FROM libraries WHERE id=%s FOR SHARE",
                    (scope_id,),
                ).fetchone()
                if current is None or current["active_release"] != release:
                    raise RunConflict("stale_library_release")
            db.execute(
                "INSERT INTO investigation_libraries VALUES (%s,%s,%s,%s)",
                (run_id, scope_id, identity, release),
            )

    def create(
        self,
        key: str,
        query: str,
        model: str,
        *,
        created_by: str,
        library_id: str,
        profile: str,
        snapshot: str,
        settings: dict[str, Any],
        checkpoint: dict[str, Any],
        library_release: str | None = None,
        check_release: bool = False,
        actor: Principal | None = None,
        audit_id: str | None = None,
        source_key: str | None = None,
        libraries: Mapping[str, tuple[str, str | None]] | None = None,
        retrieval_provider: str | None = None,
        generation_provider: str | None = None,
    ) -> str:
        scopes = dict(libraries or {library_id: (snapshot, library_release)})
        requested = {"query": query, "model": model, "library_id": library_id}
        if libraries:
            requested["scope"] = "all_libraries"
        if source_key is not None:
            requested["source_key"] = source_key
        if retrieval_provider is not None:
            requested["retrieval_provider"] = retrieval_provider
        if generation_provider is not None:
            requested["generation_provider"] = generation_provider
        request = json_text(requested)
        run_id = uuid.uuid4().hex
        with self.database.transaction() as db:
            if actor is not None:
                require_session(db, actor)
                if actor.id != created_by:
                    raise AccessDenied("investigation")
            else:
                require_user(db, created_by)
            for scope_id in sorted(scopes):
                require_library(db, created_by, scope_id)
            now = self._now(db)
            inserted = db.execute(
                """INSERT INTO runs
                (id,created_by,library_id,create_key,request,schema_version,query,model,profile,
                 snapshot,settings,library_release,status,version,created_at,updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',1,%s,%s)
                ON CONFLICT (created_by, create_key) DO NOTHING RETURNING id""",
                (
                    run_id,
                    created_by,
                    library_id,
                    key,
                    request,
                    SCHEMA_VERSION,
                    query,
                    model,
                    profile,
                    snapshot,
                    json_text(settings),
                    library_release,
                    now,
                    now,
                ),
            ).fetchone()
            if inserted is None:
                previous = db.execute(
                    "SELECT id, request FROM runs WHERE created_by=%s AND create_key=%s FOR SHARE",
                    (created_by, key),
                ).fetchone()
                if previous is None or previous["request"] != request:
                    raise RunConflict("idempotency_conflict")
                run_id = str(previous["id"])
            else:
                self._save_scopes(db, run_id, scopes, check_release)
                db.execute(
                    "INSERT INTO checkpoints VALUES (%s,%s,%s,%s,1)",
                    (run_id, SCHEMA_VERSION, checkpoint["phase"], json_text(checkpoint)),
                )
                self._event(db, run_id, "state", {"status": "queued", "reason": ""})
            self._audit(db, actor, audit_id, "create", run_id, library_id=library_id)
            return run_id

    @staticmethod
    def _audit(
        db: DatabaseSession,
        actor: Principal | None,
        audit_id: str | None,
        action: str,
        run_id: str,
        *,
        library_id: str,
    ) -> None:
        if actor is not None and audit_id is not None:
            AuditEvent(
                f"investigation.{action}",
                "investigation",
                audit_id,
                run_id,
                actor.id,
                library_id=library_id,
            ).write(db)

    def _charge(self, db: DatabaseSession, row: dict[str, Any]) -> None:
        if row["owner"]:
            # A dead process is charged conservatively up to lease expiry, never
            # for offline/user waiting time. A clock reversal cannot refund time.
            delta = max(0.0, min(self._now(db), row["lease_until"]) - row["charged_at"])
            db.execute(
                "UPDATE runs SET active_seconds=active_seconds+%s, charged_at=%s WHERE id=%s",
                (delta, self._now(db), row["id"]),
            )

    def recover(self) -> None:
        with self.database.transaction() as db:
            rows = db.execute(
                "SELECT * FROM runs WHERE owner IS NOT NULL AND lease_until<=%s "
                "FOR UPDATE SKIP LOCKED",
                (self._now(db),),
            ).fetchall()
            for row in rows:
                status = "paused" if row["status"] == "pausing" else "interrupted"
                self._fence(db, row, status, "service_interrupted")

    def fence_access(self, db: DatabaseSession, user_id: str, library_id: str | None) -> None:
        # Administration already holds the account's exclusive lock. A worker
        # cannot reserve or commit a boundary until this transaction finishes.
        rows = db.execute(
            """SELECT * FROM runs WHERE created_by=%s
            AND (%s::text IS NULL OR library_id=%s OR id IN (
                SELECT run_id FROM investigation_libraries WHERE library_id=%s
            ))
            AND status IN ('queued','resuming','running','pausing','cancelling')
            ORDER BY id FOR UPDATE""",
            (user_id, library_id, library_id, library_id),
        ).fetchall()
        for row in rows:
            self._fence(db, row, "paused", "access_revoked")

    def fence_library(
        self, db: DatabaseSession, library_id: str, *, nonmembers_only: bool = False
    ) -> None:
        # The caller holds the library lock used by require_library.
        rows = db.execute(
            """SELECT * FROM runs WHERE (library_id=%s OR id IN (
                SELECT run_id FROM investigation_libraries WHERE library_id=%s
            ))
            AND (NOT %s OR NOT EXISTS (
                SELECT 1 FROM library_members WHERE library_id=%s AND user_id=runs.created_by
            ))
            AND status IN ('queued','resuming','running','pausing','cancelling')
            ORDER BY id FOR UPDATE""",
            (library_id, library_id, nonmembers_only, library_id),
        ).fetchall()
        for row in rows:
            self._fence(db, row, "paused", "access_revoked")

    def _fence(
        self,
        db: DatabaseSession,
        row: dict[str, Any],
        status: str,
        reason: str,
    ) -> None:
        self._charge(db, row)
        unknown = db.execute(
            "UPDATE attempts SET status='unknown', ended_at=%s "
            "WHERE run_id=%s AND status='started'",
            (self._now(db), row["id"]),
        ).rowcount
        if row["status"] == "cancelling":
            status, reason = "cancelled", "cancelled"
        elif unknown:
            status, reason = "unrecoverable", "call_outcome_unknown"
        db.execute(
            "UPDATE runs SET owner=NULL, lease_until=NULL, epoch=epoch+1 WHERE id=%s",
            (row["id"],),
        )
        self._status(db, row["id"], status, reason)

    def check_worker(self, run_id: str, owner: str, epoch: int) -> None:
        with self.database.transaction() as db:
            self._owned(self._worker_row(db, run_id), owner, epoch, self._now(db))

    @staticmethod
    def _owned(row: dict[str, Any], owner: str, epoch: int, now: float) -> None:
        if row["owner"] != owner or row["epoch"] != epoch or row["lease_until"] <= now:
            raise LeaseLost()

    def claim(self, run_id: str, owner: str, profile: str, snapshot: str) -> int | None:
        self.recover()
        with self.database.transaction() as db:
            try:
                row = self._worker_row(db, run_id)
            except LeaseLost:
                return None
            if row["status"] not in {"queued", "resuming"} or row["owner"]:
                return None
            if row["profile"] != profile or row["snapshot"] != snapshot:
                self._status(db, run_id, "unrecoverable", "snapshot_or_model_mismatch")
                return None
            epoch = int(row["epoch"]) + 1
            now = self._now(db)
            db.execute(
                "UPDATE runs SET owner=%s, epoch=%s, lease_until=%s, charged_at=%s WHERE id=%s",
                (owner, epoch, now + self.lease, now, run_id),
            )
            self._status(db, run_id, "running")
            return epoch

    def heartbeat(self, run_id: str, owner: str, epoch: int) -> str:
        with self.database.transaction() as db:
            row = self._worker_row(db, run_id)
            self._owned(row, owner, epoch, self._now(db))
            self._charge(db, row)
            db.execute(
                "UPDATE runs SET lease_until=%s WHERE id=%s", (self._now(db) + self.lease, run_id)
            )
            return str(row["status"])

    def save(
        self,
        run_id: str,
        owner: str,
        epoch: int,
        checkpoint: dict[str, Any],
        progress: list[dict[str, Any]],
        *,
        status: str | None = None,
        reason: str = "",
        response: dict[str, Any] | None = None,
        begin: str | None = None,
        complete: str | None = None,
        result: object = None,
        error: str | None = None,
        local_operation: str | None = None,
    ) -> str | None:
        with self.database.transaction() as db:
            row = self._worker_row(db, run_id)
            self._owned(row, owner, epoch, self._now(db))
            self._charge(db, row)
            # A control command takes effect only at a saved boundary. Do not
            # start a call once pause/cancel has won the transaction race.
            if begin and row["status"] in {"pausing", "cancelling"}:
                return None
            db.execute(
                "UPDATE checkpoints SET payload=%s, boundary=%s, revision=revision+1 "
                "WHERE run_id=%s",
                (json_text(checkpoint), checkpoint["phase"], run_id),
            )
            for event in progress:
                self._event(db, run_id, "progress", event)
            attempt = None
            if begin:
                attempt = uuid.uuid4().hex
                db.execute(
                    "INSERT INTO attempts VALUES (%s,%s,%s,%s,%s,'started',%s,NULL,NULL,NULL)",
                    (attempt, run_id, SCHEMA_VERSION, epoch, begin, self._now(db)),
                )
            if complete:
                changed = db.execute(
                    """UPDATE attempts SET status=%s,ended_at=%s,result=%s,error=%s
                    WHERE id=%s AND run_id=%s AND epoch=%s AND status='started'""",
                    (
                        "failed" if error else "completed",
                        self._now(db),
                        json_text(result),
                        error,
                        complete,
                        run_id,
                        epoch,
                    ),
                ).rowcount
                if changed != 1:
                    raise LeaseLost()
            if local_operation:
                # Reading an already persisted candidate has no external side
                # effect. Commit the attempt and updated evidence atomically.
                db.execute(
                    "INSERT INTO attempts VALUES (%s,%s,%s,%s,%s,'completed',%s,%s,%s,NULL)",
                    (
                        uuid.uuid4().hex,
                        run_id,
                        SCHEMA_VERSION,
                        epoch,
                        local_operation,
                        self._now(db),
                        self._now(db),
                        json_text(result),
                    ),
                )
            if response is not None:
                db.execute("UPDATE runs SET response=%s WHERE id=%s", (json_text(response), run_id))
            if status:
                if (
                    status == "unrecoverable"
                    and db.execute(
                        "SELECT 1 FROM attempts WHERE run_id=%s AND status='started'", (run_id,)
                    ).fetchone()
                ):
                    reason = "call_outcome_unknown"
                    db.execute(
                        "UPDATE attempts SET status='unknown', ended_at=%s "
                        "WHERE run_id=%s AND status='started'",
                        (self._now(db), run_id),
                    )
                if row["status"] == "cancelling":
                    status, reason = "cancelled", "cancelled"
                    # No answer is published after cancellation wins the race.
                    db.execute("UPDATE runs SET response=NULL WHERE id=%s", (run_id,))
                self._status(db, run_id, status, reason)
                if status == "waiting_input":
                    question = (response or {}).get("clarification", "")
                    db.execute(
                        "UPDATE runs SET wait_id=%s,clarification=%s WHERE id=%s",
                        (uuid.uuid4().hex, question, run_id),
                    )
                db.execute("UPDATE runs SET owner=NULL,lease_until=NULL WHERE id=%s", (run_id,))
            return attempt

    def command(
        self,
        run_id: str,
        request_id: str,
        action: str,
        *,
        version: int,
        wait_id: str | None = None,
        text: str | None = None,
        actor: Principal | None = None,
        audit_id: str | None = None,
    ) -> None:
        request = json_text(
            {"action": action, "version": version, "wait_id": wait_id, "text": text}
        )
        self.recover()
        with self.database.transaction() as db:
            row = self._visible(db, run_id, actor, write=True) if actor else self._row(db, run_id)
            prior = db.execute(
                "SELECT request FROM commands WHERE run_id=%s AND request_id=%s",
                (run_id, request_id),
            ).fetchone()
            if prior:
                if prior["request"] != request:
                    raise RunConflict("idempotency_conflict")
                self._audit(db, actor, audit_id, action, run_id, library_id=row["library_id"])
                return
            if row["version"] != version:
                raise RunConflict("stale_run_version")
            status = row["status"]
            if status in TERMINAL:
                raise RunConflict("run_is_terminal")
            if action == "supplement":
                if status != "waiting_input" or wait_id != row["wait_id"]:
                    raise RunConflict("stale_clarification")
                if not text or not text.strip() or len(text) > 2000:
                    raise RunConflict("invalid_supplement", 422)
                supplements = json.loads(row["supplements"])
                entry = {"wait_id": wait_id, "question": row["clarification"], "text": text}
                preview = json.loads(row["response"] or "{}").get("clarification_preview")
                if preview:
                    entry["clarification_preview"] = preview
                supplements.append(entry)
                db.execute(
                    "UPDATE runs SET supplements=%s,wait_id=NULL,clarification='',response=NULL "
                    "WHERE id=%s",
                    (json_text(supplements), run_id),
                )
                self._event(db, run_id, "supplement", supplements[-1])
                target = "resuming"
            elif action == "resume" and status in {"paused", "interrupted"}:
                target = "resuming"
            elif action == "pause" and status in {"running", "resuming", "queued", "pausing"}:
                target = "pausing" if row["owner"] else "paused"
            elif action == "cancel":
                target = "cancelling" if row["owner"] else "cancelled"
                db.execute(
                    "UPDATE runs SET response=NULL,wait_id=NULL,clarification='' WHERE id=%s",
                    (run_id,),
                )
            else:
                raise RunConflict("invalid_run_state")
            self._status(db, run_id, target)
            db.execute("INSERT INTO commands VALUES (%s,%s,%s)", (run_id, request_id, request))
            self._audit(db, actor, audit_id, action, run_id, library_id=row["library_id"])

    def get(self, run_id: str) -> dict[str, Any]:
        with self.database.transaction() as db:
            return self._checkpoint(db, self._row(db, run_id, write=False))

    @staticmethod
    def _checkpoint(db: DatabaseSession, row: dict[str, Any]) -> dict[str, Any]:
        cp = db.execute("SELECT * FROM checkpoints WHERE run_id=%s", (row["id"],)).fetchone()
        assert cp is not None
        row["checkpoint"] = json.loads(cp["payload"])
        row["checkpoint_revision"] = cp["revision"]
        for key in ("settings", "supplements", "response"):
            row[key] = json.loads(row[key]) if row[key] is not None else None
        return row

    def list_runs(self, actor: Principal, limit: int = 100) -> list[dict[str, Any]]:
        with self.database.transaction() as db:
            require_session(db, actor)
            return db.execute(
                """SELECT r.id, r.query, r.model, r.status, r.reason, r.created_at, r.version,
                    r.settings::jsonb->>'generation_model_name' AS generation_model_name,
                    r.library_id, r.snapshot LIKE 'all-libraries:%%' AS all_libraries
                    FROM runs r JOIN libraries l ON l.id=r.library_id
                WHERE r.created_by=%s AND (l.all_users OR EXISTS (
                    SELECT 1 FROM library_members WHERE user_id=r.created_by AND library_id=l.id
                )) AND NOT EXISTS (
                    SELECT 1 FROM remote_ingestion_sources g WHERE g.library_id=l.id AND g.isolated
                ) AND NOT EXISTS (
                    SELECT 1 FROM investigation_libraries s
                    JOIN libraries scoped ON scoped.id=s.library_id
                    WHERE s.run_id=r.id AND (
                        NOT scoped.all_users AND NOT EXISTS (
                            SELECT 1 FROM library_members m
                            WHERE m.user_id=r.created_by AND m.library_id=scoped.id
                        ) OR EXISTS (
                            SELECT 1 FROM remote_ingestion_sources g
                            WHERE g.library_id=scoped.id AND g.isolated
                        )
                    )
                )
                ORDER BY r.created_at DESC, r.id LIMIT %s""",
                (actor.id, limit),
            ).fetchall()

    def pending(self) -> list[dict[str, Any]]:
        with self.database.transaction() as db:
            return db.execute(
                "SELECT id, model, library_id, library_release, snapshot, request FROM runs "
                "WHERE status IN ('queued','resuming') "
                "AND owner IS NULL ORDER BY created_at, id"
            ).fetchall()

    @staticmethod
    def _events(
        db: DatabaseSession,
        run_id: str,
        after: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        return [
            {
                "run_id": run_id,
                "seq": item["seq"],
                "schema_version": item["schema_version"],
                "kind": item["kind"],
                "payload": json.loads(item["payload"]),
            }
            for item in db.execute(
                "SELECT * FROM events WHERE run_id=%s AND seq>%s ORDER BY seq LIMIT %s",
                (run_id, after, limit),
            )
        ]

    def event_page(
        self,
        actor: Principal,
        run_id: str,
        after: int,
        *,
        limit: int = 256,
        audit_id: str | None = None,
        action: str = "events",
    ) -> tuple[list[dict[str, Any]], bool]:
        with self.database.transaction() as db:
            row = self._visible(db, run_id, actor)
            if after < 0 or after >= row["next_seq"]:
                raise RunConflict("invalid_event_cursor", 422)
            batch = self._events(db, run_id, after, limit)
            self._audit(db, actor, audit_id, action, run_id, library_id=row["library_id"])
            return batch, row["status"] in TERMINAL

    @staticmethod
    def _attempts(db: DatabaseSession, run_id: str) -> list[dict[str, Any]]:
        return db.execute(
            "SELECT id,epoch,kind,status,started_at,ended_at,error FROM attempts "
            "WHERE run_id=%s ORDER BY started_at,id",
            (run_id,),
        ).fetchall()

    def attempts(self, run_id: str) -> list[dict[str, Any]]:
        with self.database.transaction() as db:
            return self._attempts(db, run_id)

    def snapshot(
        self,
        run_id: str,
        *,
        actor: Principal | None = None,
        audit_id: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        with self.database.transaction() as db:
            row = self._visible(db, run_id, actor) if actor else self._row(db, run_id, write=False)
            self._audit(db, actor, audit_id, "read", run_id, library_id=row["library_id"])
            return (
                self._checkpoint(db, row),
                self._events(db, run_id, 0, row["next_seq"] - 1),
                self._attempts(db, run_id),
            )

    def delete(self, run_id: str, *, actor: Principal, audit_id: str) -> None:
        with self.database.transaction() as db:
            row = self._visible(db, run_id, actor, write=True)
            if row["status"] not in TERMINAL:
                raise RunConflict("cancel_before_delete")
            db.execute("DELETE FROM runs WHERE id=%s", (run_id,))
            self._audit(db, actor, audit_id, "delete", run_id, library_id=row["library_id"])


def fingerprint(value: object) -> str:
    return hashlib.sha256(json_text(value).encode("utf-8")).hexdigest()
