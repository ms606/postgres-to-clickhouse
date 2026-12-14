"""Command line: pg2ch init | seed | simulate | sync | verify | bench | reset-target."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import timedelta
from pathlib import Path

from pg2ch import bench, db, schema, seed, sync, verify
from pg2ch.config import Settings


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pg2ch", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create the tables in PostgreSQL and ClickHouse")

    s = sub.add_parser("seed", help="fill PostgreSQL with fake orders (drops the table first)")
    s.add_argument("--rows", type=int, default=5_000_000)
    s.add_argument("--chunk", type=int, default=500_000)
    s.add_argument("--seed", type=float, default=0.42, help="random seed in [-1, 1], for repeatable data")

    s = sub.add_parser("simulate", help="insert and change some orders, like a live shop")
    s.add_argument("--inserts", type=int, default=10_000)
    s.add_argument("--updates", type=int, default=10_000)

    s = sub.add_parser("sync", help="copy new and changed orders to ClickHouse")
    s.add_argument("--batch-size", type=int, help="rows per batch (default from SYNC_BATCH_SIZE or 50000)")
    s.add_argument("--lookback-seconds", type=int, help="re-read window before the bookmark (default 60)")
    s.add_argument("--follow", action="store_true", help="keep running and poll for changes")
    s.add_argument("--interval", type=float, default=5.0, help="seconds between polls with --follow")

    sub.add_parser("verify", help="compare both sides; exit code 1 if they differ")

    s = sub.add_parser("bench", help="time the same report on both databases")
    s.add_argument("--repeats", type=int, default=5)
    s.add_argument("--out", type=Path, default=Path("results"))

    sub.add_parser("reset-target", help="empty ClickHouse (tables and bookmark) to force a full re-copy")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-5s %(message)s", datefmt="%H:%M:%S")
    settings = Settings.from_env()

    pg = db.connect_postgres(settings.pg_dsn)
    db.ensure_clickhouse_database(settings)
    ch = db.connect_clickhouse(settings)
    try:
        if args.command == "init":
            schema.create_postgres_schema(pg)
            schema.create_clickhouse_schema(ch)
        elif args.command == "seed":
            seed.reset_and_seed(pg, rows=args.rows, chunk=args.chunk, seed=args.seed)
        elif args.command == "simulate":
            seed.simulate_changes(pg, inserts=args.inserts, updates=args.updates)
        elif args.command == "sync":
            schema.create_clickhouse_schema(ch)
            batch_size = args.batch_size or settings.batch_size
            lookback = timedelta(seconds=args.lookback_seconds if args.lookback_seconds is not None
                                 else settings.lookback_seconds)
            if args.follow:
                sync.follow(pg, ch, batch_size, lookback, args.interval)
            else:
                sync.sync_orders(pg, ch, batch_size=batch_size, lookback=lookback)
        elif args.command == "verify":
            report = verify.verify(pg, ch)
            print(f"PostgreSQL rows: {report.pg_rows:,}")
            print(f"ClickHouse rows: {report.ch_rows:,}")
            print(f"Groups compared: {report.groups_checked:,} (day x region x status)")
            if report.ok:
                print("OK: both sides match (row count, and orders + revenue per group)")
                return 0
            print(f"MISMATCH: {len(report.mismatches)} problem(s)", file=sys.stderr)
            for line in report.mismatches[:20]:
                print(f"  {line}", file=sys.stderr)
            return 1
        elif args.command == "bench":
            results = bench.run_benchmark(pg, ch, repeats=args.repeats, out_dir=args.out)
            print(bench.to_markdown(results))
            return 0 if results["results_match"] else 1
        elif args.command == "reset-target":
            schema.drop_clickhouse_schema(ch)
            schema.create_clickhouse_schema(ch)
    finally:
        pg.close()
        ch.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
