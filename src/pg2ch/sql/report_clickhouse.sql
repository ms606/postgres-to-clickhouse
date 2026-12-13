-- Revenue by day and region (completed orders only).
-- Same question as report_postgres.sql; FINAL makes sure each order is counted once.
SELECT
    toDate(created_at, 'UTC') AS day,
    region,
    count()     AS orders,
    sum(amount) AS revenue
FROM orders FINAL
WHERE status IN ('paid', 'shipped', 'delivered')
GROUP BY day, region
ORDER BY day, region
