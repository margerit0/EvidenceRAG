"""Run the durable directory intake worker and optional PaddleOCR-VL client."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from psycopg import Error as DatabaseError

from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.feishu_app import FeishuApp
from zhrag.feishu_ingestion import FeishuIngestion
from zhrag.github_app import GitHubApp
from zhrag.github_ingestion import GitHubIngestion
from zhrag.library_releases import ReleaseRegistry
from zhrag.paddle_ocr import DEFAULT_MODEL, PaddleOCR
from zhrag.postgres import Postgres


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--originals", type=Path, required=True)
    parser.add_argument("--once", action="store_true", help="drain available jobs and exit")
    parser.add_argument(
        "--paddle-library",
        action="append",
        help="restrict cloud OCR to these IDs; omitted allows all current and future libraries",
    )
    parser.add_argument("--paddle-model", default=DEFAULT_MODEL)
    parser.add_argument("--paddle-daily-budget", type=int, default=0)
    parser.add_argument("--paddle-concurrency", type=int, default=1)
    parser.add_argument("--paddle-timeout", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.paddle_timeout <= 90 or args.paddle_concurrency < 1:
        parser.error("set a Paddle timeout of 1–90 seconds and concurrency of at least 1")
    if args.paddle_daily_budget < 0:
        parser.error("set a nonnegative daily Paddle budget")
    dsn = os.environ.get("ZHRAG_DATABASE_URL")
    if not dsn:
        parser.error("set ZHRAG_DATABASE_URL")
    database = Postgres(dsn)
    database.ping()
    token = os.environ.get("PADDLEOCR_ACCESS_TOKEN")
    paddle = (
        PaddleOCR(token, model=args.paddle_model, timeout=args.paddle_timeout) if token else None
    )
    worker = DirectoryIngestion(
        ReleaseRegistry(database),
        args.originals,
        paddle=paddle,
        paddle_libraries=frozenset(args.paddle_library)
        if args.paddle_library is not None
        else None,
        paddle_budget=args.paddle_daily_budget,
        paddle_concurrency=args.paddle_concurrency,
    )
    github = GitHubIngestion(worker, GitHubApp.from_environment())
    feishu = FeishuIngestion(worker, FeishuApp.from_environment())
    try:
        while True:
            try:
                if any([github.process_next(), feishu.process_next(), worker.process_next()]):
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
