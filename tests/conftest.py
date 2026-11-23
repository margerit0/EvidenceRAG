"""Provision one isolated PostgreSQL schema for each durable service test."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from psycopg import connect, sql

from zhrag.identity import IdentityStore
from zhrag.postgres import Postgres

TEST_USER = "test-investigator"
TEST_PASSWORD = "synthetic-development-password"
TEST_LIBRARY = "synthetic"
LOOPBACK_ORIGIN = "http://127.0.0.1"


@pytest.fixture
def pg_database() -> Iterator[Postgres]:
    dsn = os.environ.get("ZHRAG_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set ZHRAG_TEST_DATABASE_URL for the PostgreSQL integration tests")
    schema = f"zhrag_test_{uuid.uuid4().hex}"
    with connect(dsn, connect_timeout=3) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        database = Postgres(dsn, schema=schema)
        database.migrate()
        yield database
    finally:
        with connect(dsn, connect_timeout=3) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@dataclass(frozen=True)
class PgCase:
    database: Postgres
    user_id: str


@pytest.fixture
def pg_case(pg_database: Postgres) -> PgCase:
    identity = IdentityStore(pg_database)
    user_id = identity.create_account(TEST_USER, TEST_PASSWORD)
    identity.create_library(TEST_LIBRARY, "原创合成文档", all_users=True)
    return PgCase(pg_database, user_id)
