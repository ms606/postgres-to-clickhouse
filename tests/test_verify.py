"""The checker must pass when both sides match and fail loudly when they don't."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from pg2ch.seed import seed_orders
from pg2ch.sync import sync_orders
from pg2ch.verify import compare_daily_totals, verify

DAY1, DAY2 = date(2026, 1, 1), date(2026, 1, 2)


# --- unit tests: no database needed -------------------------------------------------

def test_identical_totals_have_no_problems():
    totals = {DAY1: (3, Decimal("30.00")), DAY2: (1, Decimal("5.50"))}
    assert compare_daily_totals(totals, dict(totals)) == []


def test_missing_day_is_reported():
    source = {DAY1: (3, Decimal("30.00")), DAY2: (1, Decimal("5.50"))}
    target = {DAY1: (3, Decimal("30.00"))}
    assert compare_daily_totals(source, target) == [
        "2026-01-02: missing in ClickHouse (PostgreSQL has 1 orders)"
    ]


def test_same_count_but_different_revenue_is_reported():
    source = {DAY1: (3, Decimal("30.00"))}
    target = {DAY1: (3, Decimal("29.99"))}
    [problem] = compare_daily_totals(source, target)
    assert "revenue 30.00 vs 29.99" in problem


def test_extra_day_in_target_is_reported():
    assert compare_daily_totals({}, {DAY1: (1, Decimal("1.00"))}) == [
        "2026-01-01: only in ClickHouse (1 orders)"
    ]


# --- integration tests: real databases ----------------------------------------------

def _synced(pg, ch):
    seed_orders(pg, 1_000, chunk=1_000, seed=0.2)
    sync_orders(pg, ch, batch_size=400, lookback=timedelta(0))
    assert verify(pg, ch).ok


def test_extra_row_in_clickhouse_fails_verification(pg, ch):
    _synced(pg, ch)
    now = datetime.now(timezone.utc)
    ch.insert(
        "orders",
        [[999_999, 1, "Nordics", "paid", Decimal("10.00"), now, now]],
        column_names=["id", "customer_id", "region", "status", "amount", "created_at", "updated_at"],
    )

    report = verify(pg, ch)

    assert not report.ok
    assert report.mismatches[0] == "row count: PostgreSQL 1,000 vs ClickHouse 1,001"


def test_changed_amount_that_never_arrived_fails_verification(pg, ch):
    _synced(pg, ch)
    pg.execute("UPDATE orders SET amount = amount + 1 WHERE id = 7")  # not synced

    report = verify(pg, ch)

    assert not report.ok
    assert report.pg_rows == report.ch_rows  # the count alone would have missed it
    assert len(report.mismatches) == 1 and "revenue" in report.mismatches[0]
