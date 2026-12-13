"""Fill PostgreSQL with fake orders, and simulate a live shop changing them.

The rows are generated inside PostgreSQL (generate_series + random()) instead of
in Python: sending 5 million rows over the network from Python would be the slow part.
"""

from __future__ import annotations

import logging
import time

import psycopg

from pg2ch import schema

log = logging.getLogger(__name__)

REGIONS = [
    "Nordics", "DACH", "Benelux", "UK & Ireland",
    "France", "Southern Europe", "North America", "APAC",
]
# Repeats act as weights: most orders end up paid/shipped/delivered.
STATUSES = [
    "paid", "paid", "paid", "shipped", "shipped",
    "delivered", "delivered", "delivered", "cancelled", "refunded",
]

INSERT_FAKE_ORDERS = """
INSERT INTO orders (customer_id, region, status, amount, created_at, updated_at)
SELECT
    1 + floor(random() * 200000)::int,
    (%(regions)s::text[])[1 + floor(random() * cardinality(%(regions)s::text[]))::int],
    (%(statuses)s::text[])[1 + floor(random() * cardinality(%(statuses)s::text[]))::int],
    round((5 + random() * 495)::numeric, 2),
    created_at,
    least(now(), created_at + random() * interval '3 days')
FROM (
    SELECT now() - random() * make_interval(days => %(days)s) AS created_at
    FROM generate_series(1, %(n)s)
) AS g
"""

UPDATE_RANDOM_ORDERS = """
UPDATE orders
SET status = (%(statuses)s::text[])[1 + floor(random() * cardinality(%(statuses)s::text[]))::int],
    amount = round((amount * (0.8 + random() * 0.4))::numeric, 2)
WHERE id IN (
    SELECT 1 + floor(random() * %(max_id)s)::bigint
    FROM generate_series(1, %(n)s)
)
"""


def seed_orders(
    pg: psycopg.Connection,
    rows: int,
    chunk: int = 500_000,
    days: int = 365,
    seed: float | None = None,
) -> int:
    """Insert `rows` fake orders spread over the last `days` days."""
    if seed is not None:
        pg.execute("SELECT setseed(%s)", [seed])  # repeatable data for the same seed
    done = 0
    started = time.perf_counter()
    while done < rows:
        n = min(chunk, rows - done)
        pg.execute(
            INSERT_FAKE_ORDERS,
            {"regions": REGIONS, "statuses": STATUSES, "days": days, "n": n},
        )
        done += n
        log.info("seeded %s / %s rows", f"{done:,}", f"{rows:,}")
    log.info("seeding took %.1fs", time.perf_counter() - started)
    return done


def reset_and_seed(pg: psycopg.Connection, rows: int, chunk: int, seed: float | None) -> None:
    """Fresh table, bulk load, then index and refresh planner statistics."""
    schema.drop_postgres_schema(pg)
    schema.create_postgres_schema(pg, with_indexes=False)
    seed_orders(pg, rows, chunk=chunk, seed=seed)
    log.info("building index and statistics")
    schema.create_postgres_indexes(pg)
    pg.execute("VACUUM ANALYZE orders")


def simulate_changes(pg: psycopg.Connection, inserts: int, updates: int) -> tuple[int, int]:
    """Behave like a live shop: some new orders, some existing orders change."""
    updated = 0
    if updates:
        max_id = pg.execute("SELECT coalesce(max(id), 0) FROM orders").fetchone()[0]
        if max_id:
            cur = pg.execute(
                UPDATE_RANDOM_ORDERS,
                {"statuses": STATUSES, "max_id": max_id, "n": updates},
            )
            updated = cur.rowcount
    if inserts:
        seed_orders(pg, inserts, chunk=inserts, days=0)
    log.info("simulated %s new and %s changed orders", f"{inserts:,}", f"{updated:,}")
    return inserts, updated
