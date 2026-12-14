"""Run the same report on both databases, time it, and save the evidence.

Fairness rules:
  * both queries answer the same question, and the results are compared row by row;
  * one warm-up run each (so neither side is measured with a cold cache), then N timed runs;
  * time is measured the same way for both: from Python, including fetching the result.
"""

from __future__ import annotations

import json
import logging
import platform
import statistics
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
from clickhouse_connect.driver.client import Client

from pg2ch.db import read_sql

log = logging.getLogger(__name__)


def _timed(run, repeats: int) -> list[float]:
    run()  # warm-up, not counted
    timings = []
    for _ in range(repeats):
        started = time.perf_counter()
        run()
        timings.append(time.perf_counter() - started)
    return timings


def _normalise(rows) -> list[tuple]:
    return [(day, region, int(n), Decimal(revenue)) for day, region, n, revenue in rows]


def run_benchmark(pg: psycopg.Connection, ch: Client, repeats: int = 5, out_dir: Path = Path("results")) -> dict:
    pg_sql, ch_sql = read_sql("report_postgres.sql"), read_sql("report_clickhouse.sql")

    log.info("running report on PostgreSQL (%d runs + warm-up)", repeats)
    pg_times = _timed(lambda: pg.execute(pg_sql).fetchall(), repeats)
    log.info("running report on ClickHouse (%d runs + warm-up)", repeats)
    ch_times = _timed(lambda: ch.query(ch_sql).result_rows, repeats)

    pg_rows = _normalise(pg.execute(pg_sql).fetchall())
    ch_result = ch.query(ch_sql)
    ch_rows = _normalise(ch_result.result_rows)

    pg_explain = "\n".join(
        r[0] for r in pg.execute("EXPLAIN (ANALYZE, BUFFERS) " + pg_sql).fetchall()
    )
    ch_explain = "\n".join(r[0] for r in ch.query("EXPLAIN " + ch_sql).result_rows)

    # Table and indexes separately: the fair comparison with ClickHouse is the table alone.
    pg_table, pg_indexes = pg.execute(
        "SELECT pg_table_size('orders'), pg_indexes_size('orders')"
    ).fetchone()
    ch_bytes, ch_raw_bytes = ch.query(
        "SELECT sum(bytes_on_disk), sum(data_uncompressed_bytes) FROM system.parts "
        "WHERE database = currentDatabase() AND table = 'orders' AND active"
    ).result_rows[0]

    pg_median, ch_median = statistics.median(pg_times), statistics.median(ch_times)
    results = {
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "machine": f"{platform.system()} {platform.machine()}, Docker on localhost",
        "rows_in_table": pg.execute("SELECT count(*) FROM orders").fetchone()[0],
        "report": "revenue by day and region (paid/shipped/delivered orders)",
        "report_result_rows": len(pg_rows),
        "results_match": pg_rows == ch_rows,
        "repeats": repeats,
        "postgres": {
            "version": pg.execute("SHOW server_version").fetchone()[0].split()[0],
            "seconds_median": round(pg_median, 4),
            "seconds_min": round(min(pg_times), 4),
            "seconds_all": [round(t, 4) for t in pg_times],
            "table_size_mb": round(pg_table / 1e6, 1),
            "index_size_mb": round(pg_indexes / 1e6, 1),
        },
        "clickhouse": {
            "version": ch.query("SELECT version()").result_rows[0][0],
            "seconds_median": round(ch_median, 4),
            "seconds_min": round(min(ch_times), 4),
            "seconds_all": [round(t, 4) for t in ch_times],
            "rows_read": int(ch_result.summary.get("read_rows", 0)),
            "bytes_read_mb": round(int(ch_result.summary.get("read_bytes", 0)) / 1e6, 1),
            "table_size_mb": round((ch_bytes or 0) / 1e6, 1),
            "table_size_uncompressed_mb": round((ch_raw_bytes or 0) / 1e6, 1),
        },
        "speedup": round(pg_median / ch_median, 1) if ch_median else None,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark.json").write_text(json.dumps(results, indent=2) + "\n")
    (out_dir / "postgres_explain.txt").write_text(pg_explain + "\n")
    (out_dir / "clickhouse_explain.txt").write_text(ch_explain + "\n")
    (out_dir / "benchmark.md").write_text(to_markdown(results))
    log.info("wrote results to %s/", out_dir)
    return results


def to_markdown(r: dict) -> str:
    pg, ch = r["postgres"], r["clickhouse"]
    return (
        f"| | PostgreSQL {pg['version']} | ClickHouse {ch['version']} |\n"
        f"|---|---|---|\n"
        f"| Report time (median of {r['repeats']}) | {pg['seconds_median']:.3f} s | {ch['seconds_median']:.3f} s |\n"
        f"| Fastest run | {pg['seconds_min']:.3f} s | {ch['seconds_min']:.3f} s |\n"
        f"| Table size on disk | {pg['table_size_mb']:,.0f} MB (+ {pg['index_size_mb']:,.0f} MB indexes) "
        f"| {ch['table_size_mb']:,.0f} MB |\n"
        f"\nRows: {r['rows_in_table']:,}. Same result on both sides: "
        f"{'yes' if r['results_match'] else 'NO'}. "
        f"ClickHouse was **{r['speedup']}x** faster on this report. Measured {r['measured_at']} "
        f"on {r['machine']}.\n"
    )
