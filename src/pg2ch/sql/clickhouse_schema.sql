-- Target table: the analytical copy.
-- ReplacingMergeTree keeps only the newest version (highest updated_at) of each id,
-- so writing the same row twice is harmless: that is what makes re-runs safe.
-- Duplicates are removed in the background; queries use FINAL to see the clean result.
CREATE TABLE IF NOT EXISTS orders
(
    id           UInt64,
    customer_id  UInt32,
    region       LowCardinality(String),
    status       LowCardinality(String),
    amount       Decimal(12, 2),
    created_at   DateTime64(6, 'UTC'),
    updated_at   DateTime64(6, 'UTC')
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY toYYYYMM(created_at)
ORDER BY id;

-- The worker's bookmark: the last (updated_at, id) it copied successfully.
-- Stored next to the data, so a new worker on another machine resumes correctly.
CREATE TABLE IF NOT EXISTS sync_state
(
    job              String,
    last_updated_at  DateTime64(6, 'UTC'),
    last_id          UInt64,
    saved_at         DateTime64(6, 'UTC') DEFAULT now64(6)
)
ENGINE = ReplacingMergeTree(saved_at)
ORDER BY job;
