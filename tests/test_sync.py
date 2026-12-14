"""The sync must copy everything, pick up changes, and survive re-runs and crashes."""

from __future__ import annotations

import time
from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest

from pg2ch import sync as sync_module
from pg2ch.seed import seed_orders, simulate_changes
from pg2ch.sync import load_watermark, sync_orders
from pg2ch.verify import verify

ROWS = 2_000
BATCH = 500  # small batches so every test goes through several of them
NO_LOOKBACK = timedelta(0)


def ch_count(ch) -> int:
    return ch.query("SELECT count() FROM orders FINAL").result_rows[0][0]


def run_sync(pg, ch, lookback=NO_LOOKBACK):
    return sync_orders(pg, ch, batch_size=BATCH, lookback=lookback)


@pytest.fixture
def seeded(pg, ch):
    seed_orders(pg, ROWS, chunk=1_000, seed=0.1)
    return pg, ch


def test_first_sync_copies_every_row(seeded):
    pg, ch = seeded
    result = run_sync(pg, ch)

    assert result.rows_copied == ROWS
    assert result.batches == ROWS // BATCH
    assert ch_count(ch) == ROWS
    assert verify(pg, ch).ok


def test_second_run_copies_nothing_and_creates_no_duplicates(seeded):
    pg, ch = seeded
    run_sync(pg, ch)
    second = run_sync(pg, ch)

    assert second.rows_copied == 0
    assert ch_count(ch) == ROWS


def test_rewriting_everything_again_still_gives_one_row_per_order(seeded):
    pg, ch = seeded
    run_sync(pg, ch)
    # A lookback of ten years forces the worker to send every row a second time.
    again = run_sync(pg, ch, lookback=timedelta(days=3650))

    assert again.rows_copied == ROWS
    assert ch_count(ch) == ROWS
    assert verify(pg, ch).ok


def test_changed_rows_are_picked_up(seeded):
    pg, ch = seeded
    run_sync(pg, ch)
    pg.execute("UPDATE orders SET amount = 12345.67, status = 'refunded' WHERE id = 42")

    result = run_sync(pg, ch)

    assert result.rows_copied == 1
    assert ch.query("SELECT amount, status FROM orders FINAL WHERE id = 42").result_rows == [
        (Decimal("12345.67"), "refunded")
    ]
    assert ch_count(ch) == ROWS
    assert verify(pg, ch).ok


def test_new_and_changed_rows_from_a_live_shop(seeded):
    pg, ch = seeded
    run_sync(pg, ch)
    inserted, updated = simulate_changes(pg, inserts=300, updates=200)

    result = run_sync(pg, ch)

    assert result.rows_copied == inserted + updated
    assert ch_count(ch) == ROWS + inserted
    assert verify(pg, ch).ok


def test_crash_after_writing_but_before_saving_bookmark_is_safe(seeded, monkeypatch):
    pg, ch = seeded
    real_save = sync_module.save_watermark
    calls = 0

    def crash_on_second_save(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("simulated crash")
        return real_save(*args, **kwargs)

    monkeypatch.setattr(sync_module, "save_watermark", crash_on_second_save)
    with pytest.raises(RuntimeError, match="simulated crash"):
        run_sync(pg, ch)
    monkeypatch.undo()

    # Batch 2 reached ClickHouse but its bookmark was never saved, so the
    # restart sends batch 2 again. The table engine absorbs the duplicate.
    resumed = run_sync(pg, ch)

    assert resumed.rows_copied == ROWS - BATCH
    assert ch_count(ch) == ROWS
    assert verify(pg, ch).ok


def test_lookback_catches_a_row_that_committed_late(seeded):
    pg, ch = seeded
    first = run_sync(pg, ch)
    bookmark = first.watermark
    # A slow transaction: its row is stamped *before* the bookmark but only appears now.
    late = bookmark.updated_at - timedelta(seconds=10)
    pg.execute(
        "INSERT INTO orders (customer_id, region, status, amount, created_at, updated_at) "
        "VALUES (1, 'Nordics', 'paid', 10.00, %s, %s)",
        [late, late],
    )

    assert run_sync(pg, ch, lookback=NO_LOOKBACK).rows_copied == 0  # the weakness...
    assert not verify(pg, ch).ok

    assert run_sync(pg, ch, lookback=timedelta(seconds=60)).rows_copied >= 1  # ...and the fix
    assert verify(pg, ch).ok
    assert load_watermark(ch) == bookmark  # re-reading old rows never moves the bookmark back


def test_bookmark_survives_between_runs(seeded):
    pg, ch = seeded
    assert load_watermark(ch) is None
    result = run_sync(pg, ch)

    newest = pg.execute("SELECT updated_at, id FROM orders ORDER BY updated_at DESC, id DESC LIMIT 1").fetchone()
    assert load_watermark(ch) == result.watermark
    assert (result.watermark.updated_at, result.watermark.id) == newest


def test_overlapping_transactions_keep_the_last_committed_version(seeded, pg_dsn):
    """Transaction 1 starts first but commits last. ClickHouse must end up with its version."""
    pg, ch = seeded
    run_sync(pg, ch)

    with psycopg.connect(pg_dsn, autocommit=False) as slow:
        slow.execute("SELECT 1")  # transaction 1 starts now
        time.sleep(0.05)
        pg.execute("UPDATE orders SET amount = 111.11 WHERE id = 42")  # transaction 2 commits first
        run_sync(pg, ch, lookback=timedelta(seconds=60))  # the worker copies transaction 2's version
        slow.execute("UPDATE orders SET amount = 222.22 WHERE id = 42")
        slow.commit()  # transaction 1 commits last: 222.22 is the truth

    run_sync(pg, ch, lookback=timedelta(seconds=60))

    assert pg.execute("SELECT amount FROM orders WHERE id = 42").fetchone()[0] == Decimal("222.22")
    assert ch.query("SELECT amount FROM orders FINAL WHERE id = 42").result_rows[0][0] == Decimal("222.22")
    assert verify(pg, ch).ok
