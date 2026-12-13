-- Revenue by day and region (completed orders only).
SELECT
    (created_at AT TIME ZONE 'UTC')::date AS day,
    region,
    count(*)    AS orders,
    sum(amount) AS revenue
FROM orders
WHERE status IN ('paid', 'shipped', 'delivered')
GROUP BY day, region
ORDER BY day, region
