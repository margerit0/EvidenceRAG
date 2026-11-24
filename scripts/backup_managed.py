"""Create or restore a coordinated PostgreSQL + managed Milvus backup."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from psycopg import Error as DatabaseError
from serve import _direct_loopback, _reconfigure_streams

from zhrag.deployment_backup import create_backup, restore_backup
from zhrag.milvus_connections import MilvusConnections


def main() -> int:
    _reconfigure_streams()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "restore"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    dsn = os.environ.get("ZHRAG_DATABASE_URL")
    if not dsn:
        parser.error("set ZHRAG_DATABASE_URL for the selected source or target")
    _direct_loopback()
    try:
        operation = create_backup if args.action == "create" else restore_backup
        count = operation(args.directory, dsn, MilvusConnections.from_env())
        print(f"{args.action} complete: {count} Milvus collections")
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        DatabaseError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"Backup command failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
