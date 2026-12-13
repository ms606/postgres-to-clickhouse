"""The benchmark must produce the same report on both sides and save its evidence."""

from __future__ import annotations

import json
from datetime import timedelta

from pg2ch.bench import run_benchmark
from pg2ch.seed import seed_orders
from pg2ch.sync import sync_orders


def test_report_is_identical_on_both_sides_and_files_are_written(pg, ch, tmp_path):
    seed_orders(pg, 3_000, chunk=3_000, seed=0.3)
    sync_orders(pg, ch, batch_size=1_000, lookback=timedelta(0))

    results = run_benchmark(pg, ch, repeats=1, out_dir=tmp_path)

    assert results["results_match"] is True
    assert results["report_result_rows"] > 0
    assert json.loads((tmp_path / "benchmark.json").read_text())["rows_in_table"] == 3_000
    assert "Execution Time" in (tmp_path / "postgres_explain.txt").read_text()
    assert (tmp_path / "benchmark.md").read_text().startswith("| | PostgreSQL")
