"""Local accounts, opaque sessions, library membership and structured audit."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from zhrag.postgres import DatabaseSession, Postgres

_PASSWORD_ROUNDS = 600_000
_SESSION_SECONDS = 12 * 3600
_USERNAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}", re.ASCII)
_LIBRARY_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}", re.ASCII)
_DUMMY_PASSWORD_HASH = f"{'00' * 16}:{'00' * 32}"
_RESTRICTED_ONLY = """EXISTS (
    SELECT 1 FROM remote_ingestion_sources WHERE library_id=libraries.id
    UNION ALL SELECT 1 FROM github_apps WHERE library_id=libraries.id
    UNION ALL SELECT 1 FROM feishu_apps WHERE library_id=libraries.id
)"""


class LibraryAccessConflict(Exception):
    """The submitted policy no longer matches the library or its sources."""


@dataclass(frozen=True, slots=True)
class Principal:
    id: str
    username: str
    is_admin: bool
    token_hash: str = field(repr=False)


class AccessDenied(Exception):
    def __init__(
        self,
        resource_type: str = "session",
        resource_id: str | None = None,
        *,
        status: int = 403,
        library_id: str | None = None,
    ):
        self.resource_type, self.resource_id, self.status = resource_type, resource_id, status
        self.library_id = library_id
        code = "access_denied"
        if status == 401:
            code = "authentication_required"
        elif status == 404 and resource_type == "investigation":
            code = "run_not_found"
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class AuditEvent:
    action: str
    resource_type: str
    request_id: str
    resource_id: str | None = None
    actor_id: str | None = None
    subject_user_id: str | None = None
    result: str = "success"
    library_id: str | None = None

    def write(self, db: DatabaseSession) -> None:
        db.execute(
            """INSERT INTO audit_events
            (actor_id, subject_user_id, action, resource_type, resource_id, result,
             request_id, library_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                self.actor_id,
                self.subject_user_id,
                self.action,
                self.resource_type,
                self.resource_id,
                self.result,
                self.request_id,
                self.library_id,
            ),
        )


def _password_digest(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PASSWORD_ROUNDS).hex()


def _token_hash(token: str | None) -> str:
    if token is None or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return ""
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def require_user(db: DatabaseSession, user_id: str) -> bool:
    """Share-lock the account so grant, revoke and disable serialize with the check."""
    row = db.execute(
        "SELECT enabled, is_admin FROM users WHERE id=%s FOR SHARE", (user_id,)
    ).fetchone()
    if row is None or not row["enabled"]:
        raise AccessDenied(status=401)
    return bool(row["is_admin"])


def require_session(db: DatabaseSession, actor: Principal, *, admin: bool = False) -> None:
    is_admin = require_user(db, actor.id)
    if not db.execute(
        "SELECT 1 FROM sessions WHERE token_hash=%s AND user_id=%s "
        "AND expires_at > clock_timestamp()",
        (actor.token_hash, actor.id),
    ).fetchone():
        raise AccessDenied(status=401)
    if admin and not is_admin:
        raise AccessDenied("administration")


def library_isolated(db: DatabaseSession, library_id: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM remote_ingestion_sources WHERE library_id=%s AND isolated LIMIT 1",
            (library_id,),
        ).fetchone()
        is not None
    )


def require_library_available(db: DatabaseSession, library_id: str) -> None:
    if library_isolated(db, library_id):
        raise AccessDenied("library", library_id, library_id=library_id)


def require_ingestion_access(
    db: DatabaseSession,
    actor: Principal,
    library: str,
    *,
    allow_isolated: bool = False,
    lock: bool = False,
) -> None:
    require_session(db, actor, admin=True)
    if lock:
        db.execute("SELECT id FROM libraries WHERE id=%s FOR NO KEY UPDATE", (library,))
    if db.execute(
        "SELECT 1 FROM remote_ingestion_sources WHERE library_id=%s "
        "UNION ALL SELECT 1 FROM web_libraries WHERE library_id=%s LIMIT 1",
        (library, library),
    ).fetchone():
        require_library(db, actor.id, library, allow_isolated=allow_isolated)


def require_library(
    db: DatabaseSession, user_id: str, library_id: str, *, allow_isolated: bool = False
) -> None:
    row = db.execute(
        """SELECT id, all_users OR EXISTS(
            SELECT 1 FROM library_members WHERE user_id=%s AND library_id=libraries.id
        ) AS allowed FROM libraries WHERE id=%s FOR SHARE""",
        (user_id, library_id),
    ).fetchone()
    if not row or not row["allowed"]:
        known_id = row["id"] if row else None
        raise AccessDenied("library", known_id, library_id=known_id)
    if not allow_isolated:
        require_library_available(db, library_id)


class IdentityStore:
    def __init__(self, database: Postgres):
        self.database = database

    def record(self, event: AuditEvent) -> None:
        with self.database.transaction() as db:
            event.write(db)

    def create_account(self, username: str, password: str, *, admin: bool = False) -> str:
        username = username.strip().lower()
        if not _USERNAME.fullmatch(username):
            raise ValueError("invalid username")
        if not 12 <= len(password) <= 256:
            raise ValueError("password must contain between 12 and 256 characters")
        user_id = uuid.uuid4().hex
        salt = secrets.token_bytes(16)
        password_hash = f"{salt.hex()}:{_password_digest(password, salt)}"
        with self.database.transaction() as db:
            db.execute(
                "INSERT INTO users (id, username, password_hash, is_admin) VALUES (%s,%s,%s,%s)",
                (user_id, username, password_hash, admin),
            )
            AuditEvent(
                "account.create", "user", uuid.uuid4().hex, user_id, subject_user_id=user_id
            ).write(db)
        return user_id

    def create_library(self, library_id: str, name: str, *, all_users: bool = False) -> None:
        if not _LIBRARY_ID.fullmatch(library_id) or not 1 <= len(name.strip()) <= 100:
            raise ValueError("invalid library id or name")
        with self.database.transaction() as db:
            db.execute(
                "INSERT INTO libraries (id, name, all_users) VALUES (%s,%s,%s)",
                (library_id, name.strip(), all_users),
            )

    def require_registered_libraries(self, ids: set[str]) -> None:
        with self.database.transaction() as db:
            registered = {row["id"] for row in db.execute("SELECT id FROM libraries")}
            if not ids <= registered:
                raise ValueError("each mounted knowledge library must be registered in PostgreSQL")

    def sign_in(self, username: str, password: str, request_id: str) -> str | None:
        username = username.strip().lower()
        with self.database.transaction() as db:
            row = (
                db.execute(
                    "SELECT id, password_hash FROM users WHERE username=%s", (username,)
                ).fetchone()
                if _USERNAME.fullmatch(username)
                else None
            )
        salt, expected = (row["password_hash"] if row else _DUMMY_PASSWORD_HASH).split(":")
        valid = hmac.compare_digest(_password_digest(password, bytes.fromhex(salt)), expected)
        user_id = row["id"] if row else None
        with self.database.transaction() as db:
            if valid and row is not None:
                current = db.execute(
                    "SELECT enabled, password_hash FROM users WHERE id=%s FOR UPDATE", (user_id,)
                ).fetchone()
                if (
                    current
                    and current["enabled"]
                    and current["password_hash"] == row["password_hash"]
                ):
                    return self._issue_session(db, row["id"], request_id)
            AuditEvent(
                "session.login",
                "user",
                request_id,
                user_id,
                subject_user_id=user_id,
                result="denied",
            ).write(db)
            return None

    @staticmethod
    def _issue_session(db: DatabaseSession, user_id: str, request_id: str) -> str:
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE user_id=%s AND expires_at <= now()", (user_id,))
        db.execute(
            "INSERT INTO sessions VALUES (%s, %s, now() + %s * interval '1 second')",
            (_token_hash(token), user_id, _SESSION_SECONDS),
        )
        AuditEvent("session.login", "user", request_id, user_id, user_id, user_id).write(db)
        return token

    def authenticate(self, token: str | None) -> Principal | None:
        token_hash = _token_hash(token)
        if not token_hash:
            return None
        with self.database.transaction() as db:
            row = db.execute(
                """SELECT users.id, username, is_admin FROM sessions JOIN users
                ON users.id=sessions.user_id
                WHERE token_hash=%s AND enabled AND expires_at > clock_timestamp()""",
                (token_hash,),
            ).fetchone()
        return Principal(row["id"], row["username"], row["is_admin"], token_hash) if row else None

    def sign_out(self, actor: Principal, request_id: str) -> None:
        with self.database.transaction() as db:
            db.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (actor.id,))
            db.execute("DELETE FROM sessions WHERE token_hash=%s", (actor.token_hash,))
            AuditEvent("session.logout", "user", request_id, actor.id, actor.id, actor.id).write(db)

    def authorize(self, actor: Principal, library_id: str) -> None:
        self.authorize_libraries(actor, (library_id,))

    def authorize_libraries(self, actor: Principal, library_ids: Iterable[str]) -> None:
        with self.database.transaction() as db:
            require_session(db, actor)
            for library_id in sorted(library_ids):
                require_library(db, actor.id, library_id)

    def visible_libraries(self, actor: Principal) -> list[dict[str, Any]]:
        with self.database.transaction() as db:
            require_session(db, actor)
            return db.execute(
                """SELECT id, name FROM libraries WHERE (all_users OR EXISTS (
                    SELECT 1 FROM library_members m WHERE m.user_id=%s AND m.library_id=libraries.id
                )) AND NOT EXISTS (
                    SELECT 1 FROM remote_ingestion_sources g
                    WHERE g.library_id=libraries.id AND g.isolated
                ) ORDER BY name, id""",
                (actor.id,),
            ).fetchall()

    def administration(
        self, actor: Principal, libraries: Iterable[str]
    ) -> dict[str, list[dict[str, Any]]]:
        with self.database.transaction() as db:
            # Read the policy and its members from the same snapshot.
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            require_session(db, actor, admin=True)
            mounted = list(libraries)
            return {
                "users": db.execute(
                    "SELECT id, username, enabled, is_admin FROM users ORDER BY username"
                ).fetchall(),
                "libraries": db.execute(
                    f"SELECT id, name, all_users, {_RESTRICTED_ONLY} AS restricted_only "
                    "FROM libraries WHERE id=ANY(%s) ORDER BY id",
                    (mounted,),
                ).fetchall(),
                "memberships": db.execute(
                    "SELECT library_id, user_id FROM library_members "
                    "WHERE library_id=ANY(%s) ORDER BY library_id, user_id",
                    (mounted,),
                ).fetchall(),
            }

    @staticmethod
    def _lock_administration(db: DatabaseSession, actor: Principal, subjects: set[str]) -> set[str]:
        rows = db.execute(
            "SELECT id, enabled FROM users WHERE id=ANY(%s) ORDER BY id FOR UPDATE",
            (sorted(subjects | {actor.id}),),
        ).fetchall()
        require_session(db, actor, admin=True)
        if not subjects <= {row["id"] for row in rows}:
            raise AccessDenied("user", status=404)
        return {row["id"] for row in rows if row["enabled"]}

    @staticmethod
    def _write_member(
        db: DatabaseSession,
        actor: Principal,
        subject: str,
        library_id: str,
        *,
        grant: bool,
        request_id: str,
    ) -> None:
        if grant:
            db.execute(
                "INSERT INTO library_members (user_id,library_id) VALUES (%s,%s) "
                "ON CONFLICT DO NOTHING",
                (subject, library_id),
            )
        else:
            db.execute(
                "DELETE FROM library_members WHERE user_id=%s AND library_id=%s",
                (subject, library_id),
            )
        AuditEvent(
            "library.grant" if grant else "library.revoke",
            "library",
            request_id,
            library_id,
            actor.id,
            subject,
            library_id=library_id,
        ).write(db)

    def set_library_access(
        self,
        actor: Principal,
        library_id: str,
        *,
        all_users: bool,
        members: set[str],
        expected_all_users: bool,
        expected_members: set[str],
        request_id: str,
        fence_nonmembers: Callable[[DatabaseSession, str], None],
    ) -> None:
        changed = members ^ expected_members
        with self.database.transaction() as db:
            enabled = self._lock_administration(db, actor, changed)
            library = db.execute(
                "SELECT all_users FROM libraries WHERE id=%s FOR NO KEY UPDATE", (library_id,)
            ).fetchone()
            if library is None:
                raise AccessDenied("library", status=404)
            # Re-read related rows after acquiring the lock shared with source registration.
            current = {
                row["user_id"]
                for row in db.execute(
                    "SELECT user_id FROM library_members WHERE library_id=%s", (library_id,)
                )
            }
            if library["all_users"] != expected_all_users or current != expected_members:
                raise LibraryAccessConflict("stale_library_access")
            if not (members - current) <= enabled:
                raise LibraryAccessConflict("disabled_library_member")
            if (
                all_users
                and db.execute(
                    f"SELECT 1 FROM libraries WHERE id=%s AND {_RESTRICTED_ONLY}", (library_id,)
                ).fetchone()
            ):
                raise LibraryAccessConflict("restricted_library_required")
            for subject in sorted(changed):
                self._write_member(
                    db, actor, subject, library_id, grant=subject in members, request_id=request_id
                )
            if all_users != expected_all_users:
                db.execute("UPDATE libraries SET all_users=%s WHERE id=%s", (all_users, library_id))
                AuditEvent(
                    "library.open" if all_users else "library.restrict",
                    "library",
                    request_id,
                    library_id,
                    actor.id,
                    library_id=library_id,
                ).write(db)
            if not all_users and (expected_all_users or current - members):
                fence_nonmembers(db, library_id)

    def set_membership(
        self,
        actor: Principal,
        subject: str,
        library_id: str,
        *,
        grant: bool,
        request_id: str,
        fence: Callable[[DatabaseSession, str, str | None], None],
    ) -> None:
        with self.database.transaction() as db:
            enabled = self._lock_administration(db, actor, {subject})
            if grant and subject not in enabled:
                raise LibraryAccessConflict("disabled_library_member")
            library = db.execute(
                "SELECT all_users FROM libraries WHERE id=%s FOR SHARE", (library_id,)
            ).fetchone()
            if library is None:
                raise AccessDenied("library", status=404)
            self._write_member(db, actor, subject, library_id, grant=grant, request_id=request_id)
            if not grant and not library["all_users"]:
                fence(db, subject, library_id)

    def disable(
        self,
        actor: Principal,
        subject: str,
        request_id: str,
        fence: Callable[[DatabaseSession, str, str | None], None],
    ) -> None:
        with self.database.transaction() as db:
            self._lock_administration(db, actor, {subject})
            db.execute("UPDATE users SET enabled=false WHERE id=%s", (subject,))
            db.execute("DELETE FROM sessions WHERE user_id=%s", (subject,))
            fence(db, subject, None)
            AuditEvent("account.disable", "user", request_id, subject, actor.id, subject).write(db)

    def audits(
        self,
        actor: Principal,
        *,
        user_id: str | None,
        resource_type: str | None,
        resource_id: str | None,
        library_id: str | None,
        before: int | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        with self.database.transaction() as db:
            require_session(db, actor, admin=True)
            return db.execute(
                """SELECT a.*, actor.username AS actor_username,
                    subject.username AS subject_username
                FROM audit_events a LEFT JOIN users actor ON actor.id=a.actor_id
                LEFT JOIN users subject ON subject.id=a.subject_user_id
                WHERE (%s::text IS NULL OR a.actor_id=%s OR a.subject_user_id=%s)
                AND (%s::text IS NULL OR a.resource_type=%s)
                AND (%s::text IS NULL OR a.resource_id=%s)
                AND (%s::text IS NULL OR a.library_id=%s)
                AND (%s::bigint IS NULL OR a.id<%s)
                ORDER BY a.id DESC LIMIT %s""",
                (
                    user_id,
                    user_id,
                    user_id,
                    resource_type,
                    resource_type,
                    resource_id,
                    resource_id,
                    library_id,
                    library_id,
                    before,
                    before,
                    limit,
                ),
            ).fetchall()
