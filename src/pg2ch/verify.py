"""Check that ClickHouse matches PostgreSQL: total row count, plus count and revenue per day.

Per-day totals catch problems a single row count would miss, for example a
changed amount that never arrived, or one missing row hidden by one extra row.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import psycopg
from clickhouse_connect.driver.client import Client

DailyTotals = dict[date, tuple[int, Decimal]]  # day -> (orders, revenue)

PG_DAILY = """
SELECT (created_at AT TIME ZONE 'UTC')::date AS day, count(*), sum(amount)
FROM orders
GROUP BY day
ORDER BY day
"""

CH_DAILY = """
SELECT toDate(created_at, 'UTC') AS day, count(), sum(amount)
FROM orders FINAL
GROUP BY day
ORDER BY day
"""


@dataclass
class VerifyReport:
    pg_rows: int
    ch_rows: int
    days_checked: int
    mismatches: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches


def postgres_daily_totals(pg: psycopg.Connection) -> DailyTotals:
    return {day: (int(n), Decimal(total)) for day, n, total in pg.execute(PG_DAILY)}


def clickhouse_daily_totals(ch: Client) -> DailyTotals:
    return {day: (int(n), Decimal(total)) for day, n, total in ch.query(CH_DAILY).result_rows}


def compare_daily_totals(source: DailyTotals, target: DailyTotals) -> list[str]:
    """Return one readable line per day that differs (empty list = all good)."""
    problems = []
    for day in sorted(source.keys() | target.keys()):
        s, t = source.get(day), target.get(day)
        if s == t:
            continue
        if t is None:
            problems.append(f"{day}: missing in ClickHouse (PostgreSQL has {s[0]} orders)")
        elif s is None:
            problems.append(f"{day}: only in ClickHouse ({t[0]} orders)")
        else:
            problems.append(
                f"{day}: orders {s[0]} vs {t[0]}, revenue {s[1]} vs {t[1]} (PostgreSQL vs ClickHouse)"
            )
    return problems


def verify(pg: psycopg.Connection, ch: Client) -> VerifyReport:
    pg_rows = pg.execute("SELECT count(*) FROM orders").fetchone()[0]
    ch_rows = ch.query("SELECT count() FROM orders FINAL").result_rows[0][0]
    source, target = postgres_daily_totals(pg), clickhouse_daily_totals(ch)

    mismatches = []
    if pg_rows != ch_rows:
        mismatches.append(f"row count: PostgreSQL {pg_rows:,} vs ClickHouse {ch_rows:,}")
    mismatches += compare_daily_totals(source, target)
    return VerifyReport(pg_rows, ch_rows, len(source.keys() | target.keys()), mismatches)
