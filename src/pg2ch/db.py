"""Connections to both databases, and loading the SQL files that ship with the package."""

from __future__ import annotations

import re
from importlib.resources import files

import clickhouse_connect
import psycopg
from clickhouse_connect.driver.client import Client

from pg2ch.config import Settings


def connect_postgres(dsn: str) -> psycopg.Connection:
    # autocommit: each statement stands alone; nothing is left holding locks between batches.
    conn = psycopg.connect(dsn, autocommit=True)
    # Work in UTC on both sides so "which day does this order belong to" agrees.
    conn.execute("SET TIME ZONE 'UTC'")
    return conn


def connect_clickhouse(settings: Settings, database: str | None = None) -> Client:
    return clickhouse_connect.get_client(
        host=settings.ch_host,
        port=settings.ch_port,
        username=settings.ch_user,
        password=settings.ch_password,
        database=database or settings.ch_database,
    )


def ensure_clickhouse_database(settings: Settings) -> None:
    name = settings.ch_database
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError(f"unsafe ClickHouse database name: {name!r}")
    client = connect_clickhouse(settings, database="default")
    try:
        client.command(f"CREATE DATABASE IF NOT EXISTS {name}")
    finally:
        client.close()


def read_sql(name: str) -> str:
    return files("pg2ch").joinpath("sql", name).read_text(encoding="utf-8")


def clickhouse_statements(script: str) -> list[str]:
    """ClickHouse takes one statement per request, so split a script on ';'.

    Comment lines are removed first, so a ';' inside a comment can't split a statement.
    """
    code = "\n".join(line for line in script.splitlines() if not line.strip().startswith("--"))
    return [statement.strip() for statement in code.split(";") if statement.strip()]
