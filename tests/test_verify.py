"""The checker must pass when both sides match and fail loudly when they don't."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from pg2ch.seed import seed_orders
from pg2ch.sync import sync_orders
from pg2ch.verify import compare_totals, verify

DAY1, DAY2 = date(2026, 1, 1), date(2026, 1, 2)
PAID1 = (DAY1, "Nordics", "paid")
PAID2 = (DAY2, "Nordics", "paid")
CANCELLED1 = (DAY1, "Nordics", "cancelled")


# --- unit tests: no database needed -------------------------------------------------

def test_identical_totals_have_no_problems():
    totals = {PAID1: (3, Decimal("30.00")), PAID2: (1, Decimal("5.50"))}
    assert compare_totals(totals, dict(totals)) == []


def test_missing_group_is_reported():
    source = {PAID1: (3, Decimal("30.00")), PAID2: (1, Decimal("5.50"))}
    target = {PAID1: (3, Decimal("30.00"))}
    assert compare_totals(source, target) == [
        "2026-01-02 Nordics paid: missing in ClickHouse (PostgreSQL has 1 orders)"
    ]


def test_same_count_but_different_revenue_is_reported():
    source = {PAID1: (3, Decimal("30.00"))}
    target = {PAID1: (3, Decimal("29.99"))}
    [problem] = compare_totals(source, target)
    assert "revenue 30.00 vs 29.99" in problem


def test_extra_group_in_target_is_reported():
    assert compare_totals({}, {PAID1: (1, Decimal("1.00"))}) == [
        "2026-01-01 Nordics paid: only in ClickHouse (1 orders)"
    ]


def test_status_change_with_same_daily_totals_is_reported():
    # Per day, both sides have 1 order worth 10.00; only the status differs.
    source = {CANCELLED1: (1, Decimal("10.00"))}
    target = {PAID1: (1, Decimal("10.00"))}
    assert len(compare_totals(source, target)) == 2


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


def test_status_change_that_never_arrived_fails_verification(pg, ch):
    _synced(pg, ch)
    # Same count, same amount, so only a check that looks at status can notice.
    pg.execute("UPDATE orders SET status = CASE WHEN status = 'cancelled' THEN 'paid' ELSE 'cancelled' END WHERE id = 7")

    report = verify(pg, ch)

    assert not report.ok
