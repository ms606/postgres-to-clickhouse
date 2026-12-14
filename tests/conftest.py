"""Test fixtures: a separate test database on each side, emptied before every test.

Integration tests need PostgreSQL and ClickHouse running (docker compose up -d).
Locally they are skipped if the databases are down; in CI (REQUIRE_DATABASES=1)
that is an error instead, so a broken setup can never look like a green build.
"""

from __future__ import annotations

import os

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from pg2ch import db, schema
from pg2ch.config import Settings

SETTINGS = Settings(
    pg_dsn=os.getenv("TEST_PG_DSN", "postgresql://app:app@localhost:5432/shop_test"),
    ch_host=os.getenv("CH_HOST", "localhost"),
    ch_port=int(os.getenv("CH_PORT", "8123")),
    ch_user=os.getenv("CH_USER", "app"),
    ch_password=os.getenv("CH_PASSWORD", "app"),
    ch_database=os.getenv("TEST_CH_DATABASE", "analytics_test"),
)


def _ensure_postgres_database(dsn: str) -> None:
    name = conninfo_to_dict(dsn)["dbname"]
    with psycopg.connect(make_conninfo(dsn, dbname="postgres"), autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name]).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def databases():
    try:
        _ensure_postgres_database(SETTINGS.pg_dsn)
        db.ensure_clickhouse_database(SETTINGS)
    except Exception as exc:  # noqa: BLE001 - any connection problem means "not available"
        if os.getenv("REQUIRE_DATABASES") == "1":
            raise
        pytest.skip(f"PostgreSQL/ClickHouse not reachable ({exc}); run: docker compose up -d")


@pytest.fixture
def pg_dsn(databases) -> str:
    """For tests that need a second, independent PostgreSQL connection."""
    return SETTINGS.pg_dsn


@pytest.fixture
def pg(databases):
    conn = db.connect_postgres(SETTINGS.pg_dsn)
    schema.drop_postgres_schema(conn)
    schema.create_postgres_schema(conn)
    yield conn
    conn.close()


@pytest.fixture
def ch(databases):
    client = db.connect_clickhouse(SETTINGS)
    schema.drop_clickhouse_schema(client)
    schema.create_clickhouse_schema(client)
    yield client
    client.close()
