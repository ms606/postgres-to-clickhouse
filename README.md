# pg2ch: PostgreSQL → ClickHouse, copied, checked, and measured

A small Python service that copies an `orders` table from **PostgreSQL** (the transactional database where orders are written) into **ClickHouse** (an analytical database built for reports). It then **checks that both sides match** and **times the same report on each**.

> This is a personal project I built to learn ClickHouse. It is not production code, but I tried to make the design decisions the way I would at work, and they are explained below.

## Results (5 million orders, laptop, Docker)

| | PostgreSQL 17 | ClickHouse 25.8 |
|---|---|---|
| Report "revenue by day and region", median of 5 runs | **0.72 s** | **0.23 s** (3.1x faster) |
| Table size on disk | 696 MB (incl. indexes) | 140 MB (columns compressed) |
| Same answer on both sides (2,928 rows compared) | ✔ | ✔ |

| Sync step | Result |
|---|---|
| First full copy, 5,000,000 rows | 34 s (~145,000 rows/s, 100 batches) |
| Re-run straight after | re-sent 20,581 rows from the 60 s safety window, still no duplicates, `verify` OK |
| 10,000 new + ~10,000 changed orders | picked up in 0.5 s, `verify` OK |
| `verify` before syncing those changes | **failed** (exit code 1): missing rows, and days with the right count but wrong revenue |

Raw output: [`results/benchmark.json`](results/benchmark.json), PostgreSQL plan [`results/postgres_explain.txt`](results/postgres_explain.txt).

**What I learned from the first measurement.** My first run said ClickHouse was **17x** faster (3.6 s vs 0.21 s). Before believing it, I read PostgreSQL's `EXPLAIN` output. PostgreSQL had estimated ~4 million groups for a report that has ~3,000, so it sorted all rows and spilled 120 MB to disk. Adding extended statistics (`CREATE STATISTICS` on the day expression and region) fixed the estimate. It then used a parallel in-memory aggregation and ran in 0.72 s. The fair gap is about 3x, not 17x. Both plans are kept in [`results/before_statistics/`](results/before_statistics/) and [`results/`](results/).

**What correctness costs on the ClickHouse side.** The query uses `FINAL` so that rows not yet de-duplicated by background merges are not counted twice. Without `FINAL` the same report took ~0.1 s, but could over-count. I kept the correct version.

## What it does

```mermaid
flowchart LR
    PG[(PostgreSQL<br/>orders)] -- "1. rows changed since bookmark<br/>(batches of 50,000)" --> W[Python sync worker]
    W -- "2. insert batch" --> CH[(ClickHouse<br/>orders · ReplacingMergeTree)]
    W -- "3. save bookmark" --> S[(ClickHouse<br/>sync_state)]
    V[verify] -. "row count + orders & revenue per day" .-> PG
    V -.-> CH
    B[bench] -. "same report, timed" .-> PG
    B -.-> CH
```

| Command | What it does |
|---|---|
| `pg2ch seed --rows 5000000` | Creates the `orders` table in PostgreSQL and fills it with fake orders spread over the last year |
| `pg2ch sync` | Copies new or changed rows to ClickHouse in batches and saves a bookmark after each batch. `--follow` keeps polling |
| `pg2ch simulate` | Inserts and updates some orders, like a live shop, so there is something new to sync |
| `pg2ch verify` | Compares total rows, then orders and revenue for every day. **Exits with code 1 if anything differs** |
| `pg2ch bench` | Runs "revenue by day and region" on both databases, checks the answers are identical, and saves timings and `EXPLAIN` output to [`results/`](results/) |
| `pg2ch reset-target` | Empties ClickHouse (data and bookmark) to force a full re-copy |

## Run it

Needs Docker and Python 3.11+.

```bash
make install      # .venv + dependencies
make up           # PostgreSQL 17 + ClickHouse 25.8 in Docker
make demo         # seed 5M rows → sync → verify → simulate changes → sync → verify → bench
make test         # pytest (the same suite runs in GitHub Actions)
```

Or step by step: `.venv/bin/pg2ch seed`, `pg2ch sync`, `pg2ch verify`, `pg2ch bench`. Connection settings come from environment variables (`PG_DSN`, `CH_HOST`, `CH_PORT`, `CH_USER`, `CH_PASSWORD`, `CH_DATABASE`, `SYNC_BATCH_SIZE`, `SYNC_LOOKBACK_SECONDS`). The defaults match `docker-compose.yml`.

## Design choices

**Incremental sync by `updated_at`, with a bookmark.** Each run asks PostgreSQL only for rows changed since the last run, so the cost depends on how much changed, not on the size of the table. A trigger sets `updated_at` on every `UPDATE`, so the application can't forget to. An index on `(updated_at, id)` makes "rows after the bookmark" a quick lookup instead of a full scan.

**The bookmark is `(updated_at, id)`, not only `updated_at`.** Many rows can share a timestamp, for example everything written by one transaction. If a batch ends in the middle of such a group, a timestamp-only bookmark would either skip the rest of the group or read it twice. Adding `id` gives every row a unique place in the queue.

**Re-runs are safe because writes are idempotent.** The ClickHouse table uses `ReplacingMergeTree(updated_at)` ordered by `id`: if the same order arrives twice, only the newest version is kept. The worker therefore only needs *at-least-once* delivery. If it crashes after writing a batch but before saving the bookmark, the restart re-sends that batch and nothing is double-counted. There is a test for exactly that crash.

**The bookmark lives in ClickHouse, next to the data.** If the worker moves to another machine, it still knows where to continue. It is saved *after* each batch is written, never before, so a crash can repeat work but never skip it.

**A 60-second lookback.** A transaction can stamp a row with `updated_at = 10:00:00` but only commit at `10:00:05`. If the worker runs in between, it moves its bookmark past 10:00:00 and never sees that row. Each run therefore re-reads the last 60 seconds before the bookmark. That costs a few re-sent rows, which idempotent writes make harmless. A test reproduces the missed row with no lookback and shows the lookback fixes it.

**Batches of 50,000 rows.** ClickHouse works best with few large inserts, because every insert creates a new data part on disk that has to be merged later. Each batch is also a checkpoint, so a crash loses at most one batch of work.

**Queries on ClickHouse use `FINAL`.** Duplicates are removed by background merges, which happen eventually, not immediately. `FINAL` removes them at query time, so `verify` and the report are always exact.

**Verification by row count *and* per-day totals.** A row count alone misses a changed amount that never arrived, or one missing row hidden by one extra row. Orders and revenue per day catch both, and point at the day that is wrong.

**A fair benchmark.** Both reports answer the same question, and the script checks the two result sets are identical row by row before reporting any timing. Each side gets one untimed warm-up run, then the median of 5 runs is reported. PostgreSQL got more memory than its tiny defaults, plus extended statistics so it plans the report well (see Results). It has no index for this report: the report reads every row, and an index helps you *find a few* rows, not *summarise all* of them.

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
  verify.py      row counts + per-day totals, exit code 1 on mismatch
  bench.py       timed report on both sides, results/ + EXPLAIN output
  seed.py        fake orders and "live shop" changes
  cli.py         the pg2ch command
  sql/           table definitions and the two report queries, as plain SQL
tests/           pytest: sync, re-runs, crash recovery, late commits, verification, benchmark
results/         measured numbers and query plans
```
