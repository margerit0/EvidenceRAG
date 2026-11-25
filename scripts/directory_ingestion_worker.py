"""Run the durable Markdown/text directory intake worker."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from psycopg import Error as DatabaseError

from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.library_releases import ReleaseRegistry
from zhrag.postgres import Postgres


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--originals", type=Path, required=True)
    parser.add_argument("--once", action="store_true", help="drain available jobs and exit")
    args = parser.parse_args()
    dsn = os.environ.get("ZHRAG_DATABASE_URL")
    if not dsn:
        parser.error("set ZHRAG_DATABASE_URL")
    database = Postgres(dsn)
    database.ping()
    worker = DirectoryIngestion(ReleaseRegistry(database), args.originals)
    try:
        while True:
            try:
                if worker.process_next():
                    continue
            except DatabaseError:
                if args.once:
                    raise
                print("Directory intake database unavailable; retrying.", file=sys.stderr)
            if args.once:
                return 0
            time.sleep(1)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
