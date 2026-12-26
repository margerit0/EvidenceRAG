"""Exercise migration from the deployed shared-service schema."""

from __future__ import annotations

import os
import uuid

import pytest
from psycopg import connect, sql

from zhrag.identity import IdentityStore
from zhrag.library_releases import ReleaseRegistry, ReleaseState
from zhrag.postgres import Postgres


def test_release_migration_preserves_legacy_run(monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = os.environ.get("ZHRAG_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set ZHRAG_TEST_DATABASE_URL for the PostgreSQL integration tests")
    schema = f"zhrag_release_migration_{uuid.uuid4().hex}"
    with connect(dsn) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        database = Postgres(dsn, schema=schema)
        with monkeypatch.context() as patch:
            patch.setattr("zhrag.postgres._MIGRATIONS", ("001_identity_and_investigations.sql",))
            database.migrate()
        identity = IdentityStore(database)
        actor = identity.create_account("legacy-user", "synthetic-legacy-password")
        identity.create_library("legacy", "原创合成文档", all_users=True)
        with database.transaction() as db:
            db.execute(
                """INSERT INTO runs
                (id, created_by, library_id, create_key, request, schema_version, query, model,
                 profile, snapshot, settings, status, version, created_at, updated_at)
                VALUES ('old', %s, 'legacy', 'original', '{}', 1, 'synthetic', 'demo',
                        'original-profile', 'original-snapshot', '{}', 'paused', 1, 0, 0)""",
                (actor,),
            )
        database.migrate()
        database.migrate()
        assert ReleaseRegistry(database).active("legacy") == ReleaseState(None, None, 0)
        with database.transaction() as db:
            assert db.execute(
                "SELECT snapshot, profile, status, library_release FROM runs WHERE id='old'"
            ).fetchone() == {
                "snapshot": "original-snapshot",
                "profile": "original-profile",
                "status": "paused",
                "library_release": None,
            }
            assert db.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall() == [{"version": version} for version in range(1, 16)]
            assert db.execute(
                "SELECT library_id, snapshot, library_release FROM investigation_libraries "
                "WHERE run_id='old'"
            ).fetchall() == [
                {
                    "library_id": "legacy",
                    "snapshot": "original-snapshot",
                    "library_release": None,
                }
            ]
    finally:
        with connect(dsn) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
