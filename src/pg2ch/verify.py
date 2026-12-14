"""Check that ClickHouse matches PostgreSQL.

Two checks:
  1. total row count;
  2. number of orders and revenue for every (day, region, status) group.

Grouping by region and status, not only by day, matters: an order whose status
changed (paid -> cancelled) but never arrived keeps the same count and revenue
per day, yet makes the revenue report wrong. In this finer grouping it moves
from one group to another, so the check catches it. Together the groups cover
every column the reports use (created_at, region, status, amount).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import psycopg
from clickhouse_connect.driver.client import Client

GroupKey = tuple[date, str, str]  # (day, region, status)
Totals = dict[GroupKey, tuple[int, Decimal]]  # -> (orders, revenue)

PG_TOTALS = """
SELECT (created_at AT TIME ZONE 'UTC')::date AS day, region, status, count(*), sum(amount)
FROM orders
GROUP BY day, region, status
"""

CH_TOTALS = """
SELECT toDate(created_at, 'UTC') AS day, region, status, count(), sum(amount)
FROM orders FINAL
GROUP BY day, region, status
"""


@dataclass
class VerifyReport:
    pg_rows: int
    ch_rows: int
    groups_checked: int
    mismatches: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches


def _to_totals(rows) -> Totals:
    return {(day, region, status): (int(n), Decimal(total)) for day, region, status, n, total in rows}


def postgres_totals(pg: psycopg.Connection) -> Totals:
    return _to_totals(pg.execute(PG_TOTALS))


def clickhouse_totals(ch: Client) -> Totals:
    return _to_totals(ch.query(CH_TOTALS).result_rows)


def _label(key: GroupKey) -> str:
    day, region, status = key
    return f"{day} {region} {status}"


def compare_totals(source: Totals, target: Totals) -> list[str]:
    """Return one readable line per group that differs (empty list = all good)."""
    problems = []
    for key in sorted(source.keys() | target.keys()):
        s, t = source.get(key), target.get(key)
        if s == t:
            continue
        if t is None:
            problems.append(f"{_label(key)}: missing in ClickHouse (PostgreSQL has {s[0]} orders)")
        elif s is None:
            problems.append(f"{_label(key)}: only in ClickHouse ({t[0]} orders)")
        else:
            problems.append(
                f"{_label(key)}: orders {s[0]} vs {t[0]}, revenue {s[1]} vs {t[1]} (PostgreSQL vs ClickHouse)"
            )
    return problems


def verify(pg: psycopg.Connection, ch: Client) -> VerifyReport:
    pg_rows = pg.execute("SELECT count(*) FROM orders").fetchone()[0]
    ch_rows = ch.query("SELECT count() FROM orders FINAL").result_rows[0][0]
    source, target = postgres_totals(pg), clickhouse_totals(ch)

    mismatches = []
    if pg_rows != ch_rows:
        mismatches.append(f"row count: PostgreSQL {pg_rows:,} vs ClickHouse {ch_rows:,}")
    mismatches += compare_totals(source, target)
    return VerifyReport(pg_rows, ch_rows, len(source.keys() | target.keys()), mismatches)
