"""Connections and transactional schema upgrades for shared service data."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from psycopg import Connection, connect, sql
from psycopg.rows import DictRow, dict_row

from zhrag.io_utils import read_text

type DatabaseSession = Connection[DictRow]
_MIGRATIONS = (
    "001_identity_and_investigations.sql",
    "002_library_releases.sql",
    "003_library_imports.sql",
    "004_directory_ingestion.sql",
    "005_directory_formats.sql",
    "006_github_ingestion.sql",
    "007_feishu_ingestion.sql",
    "008_quick_answers.sql",
    "009_quick_answer_requests.sql",
    "010_knowledge_corrections.sql",
    "011_cross_library_searches.sql",
    "012_investigation_libraries.sql",
    "013_github_app_credentials.sql",
    "014_web_libraries.sql",
    "015_feishu_app_credentials.sql",
)


class Postgres:
    def __init__(self, dsn: str, *, schema: str = "public"):
        if not dsn or not schema:
            raise ValueError("PostgreSQL DSN and schema are required")
        self._dsn = dsn
        self.schema = schema

    @contextmanager
    def transaction(self) -> Iterator[DatabaseSession]:
        with connect(self._dsn, row_factory=dict_row, connect_timeout=3) as db:
            db.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(self.schema)))
            db.execute("SET LOCAL statement_timeout TO '5s'")
            yield db

    def ping(self) -> None:
        with self.transaction() as db:
            db.execute("SELECT version FROM schema_migrations LIMIT 1")

    @contextmanager
    def try_advisory_lock(self, key: str) -> Iterator[bool]:
        """Hold a lock across transactions on a dedicated, autocommit connection."""
        with connect(self._dsn, autocommit=True, connect_timeout=3) as db:
            row = db.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
                (f"zhrag:{self.schema}:{key}",),
            ).fetchone()
            assert row is not None
            yield bool(row[0])

    def migrate(self) -> None:
        with self.transaction() as db:
            db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"zhrag schema migration: {self.schema}",),
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            applied = [
                row["version"]
                for row in db.execute("SELECT version FROM schema_migrations ORDER BY version")
            ]
            if applied != list(range(1, len(applied) + 1)) or len(applied) > len(_MIGRATIONS):
                raise ValueError("unsupported PostgreSQL schema version")
            for version, filename in enumerate(_MIGRATIONS[len(applied) :], len(applied) + 1):
                db.execute(read_text(Path(__file__).with_name("migrations") / filename))
                db.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
