# pg2ch: PostgreSQL → ClickHouse, copied, checked, and measured

A small Python service that copies an `orders` table from **PostgreSQL** (the transactional database where orders are written) into **ClickHouse** (an analytical database built for reports). It then **checks that both sides match** and **times the same report on each**.

> This is a personal project I built to learn ClickHouse. It is not production code, but I tried to make the design decisions the way I would at work, and they are explained below.

## Results (5 million orders, laptop, Docker)

| | PostgreSQL 17 | ClickHouse 25.8 |
|---|---|---|
| Report "revenue by day and region", median of 5 runs | **0.67 s** | **0.24 s** (2.8x faster) |
| Same report, 5 separate benchmark runs | 0.67 to 0.87 s | 0.23 to 0.25 s (**2.7x to 3.7x** faster) |
| Table size on disk | 425 MB, plus 271 MB of indexes | 141 MB (compressed columns, ~3x smaller than the table alone) |
| Same answer on both sides (2,928 result rows compared) | ✔ | ✔ |

| Sync step | Result |
|---|---|
| First full copy, 5,000,000 rows | 35 s (~140,000 rows/s, 100 batches of 50,000) |
| 10,000 new + ~10,000 changed orders | picked up in 0.3 s, `verify` OK |
| Re-run straight after | re-sent 36,408 rows from the 60 s safety window, `verify` OK |
| Duplicates written vs. counted | ClickHouse physically held 5,056,017 rows, but exactly 5,010,000 orders after de-duplication, matching PostgreSQL, with 0 duplicate ids |
| `verify` with 2,000 changes not yet synced | **failed** with exit code 1 and 1,663 problems, including orders that moved from `paid` to `delivered` (same day, same total, different status) |

The whole sequence runs from empty databases with `make demo` in about 80 seconds. Raw output: [`results/benchmark.json`](results/benchmark.json), PostgreSQL plan [`results/postgres_explain.txt`](results/postgres_explain.txt).

**What I learned from the first measurement.** My first run said ClickHouse was **17x** faster (3.6 s vs 0.21 s). Before believing it, I read PostgreSQL's `EXPLAIN` output. PostgreSQL had estimated ~4 million groups for a report that has ~3,000, so it sorted all rows and spilled 120 MB to disk. Adding extended statistics (`CREATE STATISTICS` on the day expression and region) fixed the estimate. It then used a parallel in-memory aggregation and ran in about 0.7 s. To be sure the statistics were the cause, I removed only them: the slow on-disk plan came straight back (4.3 s), and returned to normal when I put them back. I also checked PostgreSQL's JIT compilation, which costs ~20 ms here, less than the run-to-run noise. The fair gap is about 3x, not 17x. Both plans are kept in [`results/before_statistics/`](results/before_statistics/) and [`results/`](results/).

**What correctness costs on the ClickHouse side.** The query uses `FINAL` so that rows not yet de-duplicated by background merges are not counted twice. Without `FINAL` the same report took 0.1 to 0.2 s, but could over-count. I kept the correct version.

## Bugs I found by trying to break it

After the first version worked, I went back and tried to break it. For each suspicion I first wrote a test and ran it against the existing code. Both tests failed, which proved the bugs were real, and both pass after the fix.

1. **The check could miss a status change.** `verify` compared orders and revenue *per day*. An order changing from `paid` to `cancelled` keeps the same day, count and amount, so if that change never reached ClickHouse, `verify` still said OK, while the revenue report (which filters by status) was wrong. Fix: compare per *day, region and status*.
2. **Overlapping transactions could leave a stale version in ClickHouse.** The trigger stamped `updated_at` with `now()`, which in PostgreSQL is the time the *transaction started*. Transaction 1 starts, transaction 2 updates order 42 and commits, the worker copies it, then transaction 1 updates order 42 and commits last. Transaction 1's version is the truth but carries the *older* timestamp, so `ReplacingMergeTree`, which keeps the newest timestamp, kept the stale one. Fix: `clock_timestamp()`, the actual time when the row is written. The trigger runs only after the row lock is acquired, so the last writer always gets the latest time.
3. **`make demo` skipped steps.** Listed as prerequisites, `sync` and `verify` ran only once, because make builds each target once. The benchmark would then run on unsynced data. Fix: spell the steps out as commands.

I also re-checked the claims, not only the code. The storage comparison first counted PostgreSQL's indexes, which made ClickHouse look 5x smaller instead of 3x. I re-ran the benchmark five times to report a range rather than one lucky number.

## What it does

```mermaid
flowchart LR
    PG[("PostgreSQL: orders")] -->|"1. rows changed since bookmark, 50,000 at a time"| W["Python sync worker"]
    W -->|"2. insert batch"| CH[("ClickHouse: orders (ReplacingMergeTree)")]
    W -->|"3. save bookmark"| S[("ClickHouse: sync_state")]
    V["verify"] -.->|"row count + totals per day, region, status"| PG
    V -.-> CH
    B["bench"] -.->|"same report, timed"| PG
    B -.-> CH
```

| Command | What it does |
|---|---|
| `pg2ch seed --rows 5000000` | Creates the `orders` table in PostgreSQL and fills it with fake orders spread over the last year |
| `pg2ch sync` | Copies new or changed rows to ClickHouse in batches and saves a bookmark after each batch. `--follow` keeps polling |
| `pg2ch simulate` | Inserts and updates some orders, like a live shop, so there is something new to sync |
| `pg2ch verify` | Compares total rows, then orders and revenue for every day, region and status. **Exits with code 1 if anything differs** |
| `pg2ch bench` | Runs "revenue by day and region" on both databases, checks the answers are identical, and saves timings and `EXPLAIN` output to [`results/`](results/) |
| `pg2ch reset-target` | Empties ClickHouse (data and bookmark) to force a full re-copy |

## Run it

Needs Docker and Python 3.11+ (CI tests 3.11 and 3.13).

```bash
make install      # .venv + dependencies
make up           # PostgreSQL 17 + ClickHouse 25.8 in Docker
make demo         # seed 5M rows → sync → verify → simulate changes → sync → verify → bench
make test         # pytest (the same suite runs in GitHub Actions)
```

Or step by step: `.venv/bin/pg2ch seed`, `pg2ch sync`, `pg2ch verify`, `pg2ch bench`. Connection settings come from environment variables (`PG_DSN`, `CH_HOST`, `CH_PORT`, `CH_USER`, `CH_PASSWORD`, `CH_DATABASE`, `SYNC_BATCH_SIZE`, `SYNC_LOOKBACK_SECONDS`). The defaults match `docker-compose.yml`.

## Design choices

**Incremental sync by `updated_at`, with a bookmark.** Each run asks PostgreSQL only for rows changed since the last run, so the cost depends on how much changed, not on the size of the table. A trigger sets `updated_at` on every `UPDATE`, so the application can't forget to. It uses `clock_timestamp()`, not `now()` (see bug 2 above). An index on `(updated_at, id)` makes "rows after the bookmark" a quick lookup instead of a full scan.

**The bookmark is `(updated_at, id)`, not only `updated_at`.** Many rows can share a timestamp, for example everything written by one transaction. If a batch ends in the middle of such a group, a timestamp-only bookmark would either skip the rest of the group or read it twice. Adding `id` gives every row a unique place in the queue.

**Re-runs are safe because writes are idempotent.** The ClickHouse table uses `ReplacingMergeTree(updated_at)` ordered by `id`: if the same order arrives twice, only the newest version is kept. The worker therefore only needs *at-least-once* delivery. If it crashes after writing a batch but before saving the bookmark, the restart re-sends that batch and nothing is double-counted. There is a test for exactly that crash.

**The bookmark lives in ClickHouse, next to the data.** If the worker moves to another machine, it still knows where to continue. It is saved *after* each batch is written, never before, so a crash can repeat work but never skip it.

**A 60-second lookback.** A transaction can stamp a row with `updated_at = 10:00:00` but only commit at `10:00:05`. If the worker runs in between, it moves its bookmark past 10:00:00 and never sees that row. Each run therefore re-reads the last 60 seconds before the bookmark. That costs a few re-sent rows, which idempotent writes make harmless. A test reproduces the missed row with no lookback and shows the lookback fixes it. The window must be longer than the longest write transaction; a transaction slower than that could still be missed, which is one reason to move to change data capture (below).

**Batches of 50,000 rows.** ClickHouse works best with few large inserts, because every insert creates a new data part on disk that has to be merged later. Each batch is also a checkpoint, so a crash loses at most one batch of work.

**Queries on ClickHouse use `FINAL`.** Duplicates are removed by background merges, which happen eventually, not immediately. `FINAL` removes them at query time, so `verify` and the report are always exact.

**Verification by row count *and* totals per day, region and status.** A row count alone misses a changed amount that never arrived, or one missing row hidden by one extra row. Totals per day catch those, but not an order whose status changed (bug 1 above). Grouping by day, region and status (14,640 groups, still one cheap query per side) covers every column the reports use and points at the exact group that is wrong. It does not compare columns no report uses, such as `customer_id`.

**A fair benchmark.** Both reports answer the same question, and the script checks the two result sets are identical row by row before reporting any timing. Each side gets one untimed warm-up run, then the median of 5 runs is reported, and the whole benchmark was repeated to get a range. PostgreSQL got more memory than its tiny defaults, plus extended statistics so it plans the report well (see Results). It has no index for this report: the report reads every row, and an index helps you *find a few* rows, not *summarise all* of them.

**Fake data is generated inside PostgreSQL** (`generate_series` + `random()`), with a fixed seed so runs are repeatable. Generating 5 million rows in Python and sending them over the network would be the slowest part of the whole project.

## Known limitations (and what I'd do next)

- **Hard deletes are not copied.** Polling by `updated_at` can't see a row that no longer exists. Options: soft deletes (an `is_deleted` flag, which `ReplacingMergeTree` can use directly), or change data capture (below).
- **Polling adds delay and load.** The worker asks "anything new?" on a timer. The next step would be change data capture: reading PostgreSQL's write-ahead log with Debezium into **Kafka**, and letting ClickHouse consume the stream. Changes then arrive within seconds, deletes included, without extra queries on the source.
- **`verify` assumes a quiet moment.** If orders change while it runs, the two sides are compared at slightly different points in time. In production I would verify up to the bookmark, or compare closed days only.
- **Only the latest state is kept**, not the history of each order. That's fine for revenue reports, but not an audit trail.
- **Ran on a laptop in Docker, with 5 million rows.** At this size the whole PostgreSQL table fits in memory. The numbers show the relative difference on this machine, not what either database does on proper hardware or at a larger scale.
- **Next:** run it on managed PostgreSQL and ClickHouse (e.g. Aiven), with the infrastructure defined in Terraform.

## Project layout

```
src/pg2ch/
  sync.py        incremental copy with bookmark and lookback
  verify.py      row counts + totals per day/region/status, exit code 1 on mismatch
  bench.py       timed report on both sides, results/ + EXPLAIN output
  seed.py        fake orders and "live shop" changes
  cli.py         the pg2ch command
  sql/           table definitions and the two report queries, as plain SQL
tests/           pytest: sync, re-runs, crash recovery, late and overlapping transactions, verification, benchmark
results/         measured numbers and query plans
```
