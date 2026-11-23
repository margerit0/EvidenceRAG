"""Run the original synthetic persistent investigation demo, entirely offline."""

from __future__ import annotations

import argparse
import sys

from zhrag.service.investigation_demo import create_demo_app, demo_database
from zhrag.service.server import create_server


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--schema", default="zhrag_demo_recovery")
    parser.add_argument("--delay", type=float, default=2.0)
    args = parser.parse_args()
    if not 0 <= args.delay <= 10:
        parser.error("delay must be in [0, 10]")
    create_server(
        create_demo_app(
            demo_database(args.schema), delay=args.delay, origin=f"http://127.0.0.1:{args.port}"
        ),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    ).run()


if __name__ == "__main__":
    main()
