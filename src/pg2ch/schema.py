"""Create and drop the tables on both sides."""

from __future__ import annotations

import psycopg
from clickhouse_connect.driver.client import Client

from pg2ch.db import clickhouse_statements, read_sql


def create_postgres_schema(pg: psycopg.Connection, with_indexes: bool = True) -> None:
    pg.execute(read_sql("postgres_schema.sql"))
    if with_indexes:
        create_postgres_indexes(pg)


def create_postgres_indexes(pg: psycopg.Connection) -> None:
    pg.execute(read_sql("postgres_indexes.sql"))


def drop_postgres_schema(pg: psycopg.Connection) -> None:
    pg.execute("DROP TABLE IF EXISTS orders")
    pg.execute("DROP FUNCTION IF EXISTS orders_touch_updated_at()")


def create_clickhouse_schema(ch: Client) -> None:
    for statement in clickhouse_statements(read_sql("clickhouse_schema.sql")):
        ch.command(statement)


def drop_clickhouse_schema(ch: Client) -> None:
    ch.command("DROP TABLE IF EXISTS orders SYNC")
    ch.command("DROP TABLE IF EXISTS sync_state SYNC")
