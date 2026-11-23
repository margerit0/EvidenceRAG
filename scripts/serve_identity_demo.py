"""Run the two-account access pilot on a disposable PostgreSQL schema."""

from __future__ import annotations

import argparse
import sys

from psycopg import Error as DatabaseError

from zhrag.service.identity_demo import create_pilot_app, seed_pilot
from zhrag.service.investigation_demo import demo_database
from zhrag.service.server import create_server


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8015)
    parser.add_argument("--schema", default="zhrag_demo_identity")
    args = parser.parse_args()
    try:
        database = demo_database(args.schema)
        seed_pilot(database)
        app = create_pilot_app(database, f"http://127.0.0.1:{args.port}")
        create_server(app, host="127.0.0.1", port=args.port, access_log=False).run()
    except (DatabaseError, ValueError) as exc:
        print(f"Pilot startup failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
