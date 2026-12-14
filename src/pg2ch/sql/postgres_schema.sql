-- Source table: the transactional side. One row per order, updated in place.
CREATE TABLE IF NOT EXISTS orders (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id  integer        NOT NULL,
    region       text           NOT NULL,
    status       text           NOT NULL,
    amount       numeric(12, 2) NOT NULL,
    created_at   timestamptz    NOT NULL DEFAULT now(),
    updated_at   timestamptz    NOT NULL DEFAULT now()
);

-- Any UPDATE bumps updated_at, so the sync worker can see that the row changed.
-- (Doing this in the database, not in the app, means no code path can forget it.)
-- clock_timestamp(), not now(): now() is when the *transaction started*, so with two
-- overlapping transactions the one that commits last could carry the older time, and
-- ClickHouse (which keeps the newest updated_at) would keep the stale version.
-- This trigger runs after the row lock is taken, so the last writer gets the latest time.
CREATE OR REPLACE FUNCTION orders_touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER orders_touch_updated_at
    BEFORE UPDATE ON orders
    FOR EACH ROW EXECUTE FUNCTION orders_touch_updated_at();
