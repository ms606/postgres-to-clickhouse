-- Lets the sync worker jump straight to "rows changed after my bookmark"
-- instead of scanning the whole table. Built after the bulk load, because
-- loading into an indexed table is slower than indexing once at the end.
CREATE INDEX IF NOT EXISTS orders_updated_at_id_idx ON orders (updated_at, id);

-- Tells the planner how many distinct (day, region) pairs exist. Without it,
-- PostgreSQL guessed ~4 million groups for the report (there are ~3,000), chose a
-- sort that spilled to disk, and ran ~4x slower. See results/ for both plans.
CREATE STATISTICS IF NOT EXISTS orders_day_region_stats
    ON ((created_at AT TIME ZONE 'UTC')::date), region FROM orders;
