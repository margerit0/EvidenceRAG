"""Register, prepare, activate and roll back shared knowledge library versions."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import uuid
from dataclasses import asdict
from pathlib import Path

from psycopg import Error as DatabaseError
from serve import _direct_loopback, _reconfigure_streams

from zhrag.identity import AccessDenied, IdentityStore, Principal, require_session
from zhrag.investigation_store import json_text
from zhrag.library_releases import ReleaseRegistry, ReleaseState, read_release, verify_release
from zhrag.postgres import Postgres


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin", help="administrator username for interactive sign-in")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "register", "prepare", "activate", "rollback"):
        command = commands.add_parser(name)
        command.add_argument("library")
        if name in {"register", "prepare", "activate"}:
            command.add_argument("version")
        if name in {"register", "prepare"}:
            command.add_argument("--artifacts", type=Path, required=True)
            command.add_argument("--uri", required=True)
        if name == "register":
            command.add_argument(
                "--alias", help="verify the existing legacy alias before registration"
            )
        if name in {"register", "activate", "rollback"}:
            command.add_argument("--request-id", required=True)
        if name in {"activate", "rollback"}:
            command.add_argument("--expect", required=True, help="expected current version")
            command.add_argument("--generation", type=int, required=True)
    return parser


def _execute(
    args: argparse.Namespace, registry: ReleaseRegistry, actor: Principal
) -> dict[str, object]:
    action = args.command
    if action == "status":
        return asdict(registry.active(args.library))
    release = None
    if action in {"register", "prepare"}:
        release = read_release(args.artifacts, args.uri)
        if registry.find(args.library, args.version) != release:
            verify_release(release, alias=getattr(args, "alias", None))
    if action == "prepare":
        assert release is not None
        registry.prepare(actor, args.library, args.version, release)
        return {"version": args.version, "prepared": True}
    expected = (
        ReleaseState(None, None, 0)
        if action == "register"
        else ReleaseState(args.expect, None, args.generation)
    )
    return asdict(
        registry.switch(
            actor,
            args.library,
            action,
            args.request_id,
            expected,
            version=getattr(args, "version", None),
            initial=release,
        )
    )


def main() -> int:
    _reconfigure_streams()
    parser = _parser()
    args = parser.parse_args()
    dsn = os.environ.get("ZHRAG_DATABASE_URL")
    token = os.environ.get("ZHRAG_ADMIN_SESSION_TOKEN")
    if not dsn or (not token and not args.admin):
        parser.error("set ZHRAG_DATABASE_URL and supply --admin or ZHRAG_ADMIN_SESSION_TOKEN")
    database = Postgres(dsn)
    identity = IdentityStore(database)
    _direct_loopback()
    try:
        interactive = token is None
        if interactive:
            token = identity.sign_in(args.admin, getpass.getpass("Password: "), uuid.uuid4().hex)
        actor = identity.authenticate(token)
        if actor is None:
            raise AccessDenied(status=401)
        try:
            with database.transaction() as db:
                require_session(db, actor, admin=True)
            print(json_text(_execute(args, ReleaseRegistry(database), actor)))
        finally:
            if interactive:
                identity.sign_out(actor, uuid.uuid4().hex)
    except (AccessDenied, OSError, RuntimeError, ValueError, TypeError, DatabaseError) as exc:
        public = str(exc) if str(exc) in {"stale_library_release", "idempotency_conflict"} else None
        print(f"Library command failed ({public or type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
