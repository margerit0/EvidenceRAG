"""Migrate the shared database and provision its initial accounts and libraries."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from psycopg import Error as DatabaseError

from zhrag.identity import IdentityStore
from zhrag.postgres import Postgres


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    user = commands.add_parser("user-add")
    user.add_argument("username")
    user.add_argument("--admin", action="store_true")
    library = commands.add_parser("library-add")
    library.add_argument("id")
    library.add_argument("name")
    library.add_argument("--all-users", action="store_true")
    args = parser.parse_args()
    dsn = os.environ.get("ZHRAG_DATABASE_URL")
    if not dsn:
        parser.error("set ZHRAG_DATABASE_URL before running this command")
    try:
        database = Postgres(dsn)
        database.migrate()
        identity = IdentityStore(database)
        if args.command == "user-add":
            password = getpass.getpass("Password: ")
            if password != getpass.getpass("Confirm password: "):
                parser.error("password confirmation differs")
            print(identity.create_account(args.username, password, admin=args.admin))
        elif args.command == "library-add":
            identity.create_library(args.id, args.name, all_users=args.all_users)
            print(args.id)
        else:
            print("PostgreSQL schema is current")
    except (DatabaseError, ValueError) as exc:
        print(f"Identity command failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
