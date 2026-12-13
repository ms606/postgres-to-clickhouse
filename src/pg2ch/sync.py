"""Incremental sync: copy orders that are new or changed since the last run.

How it works:
  1. Read the bookmark (last updated_at, id copied) from ClickHouse.
  2. Ask PostgreSQL for the next batch of rows after the bookmark, oldest change first.
  3. Write the batch to ClickHouse, then move the bookmark forward. Repeat.

Why re-runs are safe: if the worker dies after writing a batch but before saving
the bookmark, the next run writes that batch again. ReplacingMergeTree keeps only
the newest version of each order id, so the repeat does no harm.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg
from clickhouse_connect.driver.client import Client

log = logging.getLogger(__name__)

JOB = "orders"
COLUMNS = ["id", "customer_id", "region", "status", "amount", "created_at", "updated_at"]
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

# (updated_at, id) together give every row a unique place in line, so rows that
# share a timestamp are neither skipped nor read twice when a batch ends between them.
NEXT_BATCH = f"""
SELECT {", ".join(COLUMNS)}
FROM orders
WHERE (updated_at, id) > (%(after_ts)s::timestamptz, %(after_id)s::bigint)
ORDER BY updated_at, id
LIMIT %(limit)s
"""


@dataclass(frozen=True, order=True)
class Watermark:
    """The bookmark: everything up to and including this (updated_at, id) has been copied."""

    updated_at: datetime
    id: int

    def __str__(self) -> str:
        return f"{self.updated_at.isoformat()} / id {self.id}"


@dataclass(frozen=True)
class SyncResult:
    rows_copied: int
    batches: int
    watermark: Watermark | None
    seconds: float


def _as_utc(ts: datetime) -> datetime:
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)


def load_watermark(ch: Client, job: str = JOB) -> Watermark | None:
    rows = ch.query(
        "SELECT last_updated_at, last_id FROM sync_state FINAL WHERE job = {job:String}",
        parameters={"job": job},
    ).result_rows
    if not rows:
        return None
    ts, last_id = rows[0]
    return Watermark(_as_utc(ts), int(last_id))


def save_watermark(ch: Client, watermark: Watermark, job: str = JOB) -> None:
    ch.insert(
        "sync_state",
        [[job, watermark.updated_at, watermark.id]],
        column_names=["job", "last_updated_at", "last_id"],
    )


def sync_orders(
    pg: psycopg.Connection,
    ch: Client,
    batch_size: int = 50_000,
    lookback: timedelta = timedelta(seconds=60),
    job: str = JOB,
) -> SyncResult:
    started = time.perf_counter()
    saved = load_watermark(ch, job)

    # Where to start reading. With a bookmark, step back a little (the lookback) to
    # catch rows whose transaction started before the bookmark but committed after it.
    if saved is None:
        cursor = Watermark(EPOCH, 0)
    else:
        cursor = Watermark(saved.updated_at - lookback, 0) if lookback else saved
    log.info("starting sync from %s (bookmark: %s)", cursor, saved)

    high_water = saved
    rows_copied = batches = 0
    while True:
        rows = pg.execute(
            NEXT_BATCH,
            {"after_ts": cursor.updated_at, "after_id": cursor.id, "limit": batch_size},
        ).fetchall()
        if not rows:
            break

        ch.insert("orders", rows, column_names=COLUMNS)

        last = Watermark(_as_utc(rows[-1][-1]), int(rows[-1][0]))
        cursor = last
        # The lookback re-reads old rows; never let that move the bookmark backwards.
        if high_water is None or last > high_water:
            high_water = last
            save_watermark(ch, high_water, job)

        batches += 1
        rows_copied += len(rows)
        elapsed = time.perf_counter() - started
        log.info(
            "batch %d: %s rows (total %s, %s rows/s), up to %s",
            batches, f"{len(rows):,}", f"{rows_copied:,}",
            f"{rows_copied / elapsed:,.0f}", last.updated_at.isoformat(),
        )
        if len(rows) < batch_size:
            break

    seconds = time.perf_counter() - started
    log.info("sync done: %s rows in %d batches, %.1fs", f"{rows_copied:,}", batches, seconds)
    return SyncResult(rows_copied, batches, high_water, seconds)


def follow(
    pg: psycopg.Connection,
    ch: Client,
    batch_size: int,
    lookback: timedelta,
    interval: float,
) -> None:
    """Keep syncing forever: the 'polling' worker. Ctrl+C to stop."""
    log.info("following changes every %.1fs (Ctrl+C to stop)", interval)
    try:
        while True:
            sync_orders(pg, ch, batch_size=batch_size, lookback=lookback)
            time.sleep(interval)
    except KeyboardInterrupt:
        log.info("stopped")
