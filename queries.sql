--SQL

--1) Top 10 products by revenue last month (relative to latest date in revenue_trends)
WITH bounds AS (
  SELECT date(max(date), 'start of month') AS start_curr
  FROM revenue_trends
)
SELECT
  rt.stock_code,
  SUM(rt.sales) AS revenue
FROM revenue_trends rt
JOIN bounds b
WHERE rt.date >= date(b.start_curr, '-1 month')
  AND rt.date <  b.start_curr
GROUP BY rt.stock_code
ORDER BY revenue DESC
LIMIT 10;

--2) Average order value by month
WITH invoices AS (
    SELECT DISTINCT invoice_no, month, year, purchase_amount
    FROM time_based_planning
)
SELECT year,
       month,
       AVG(purchase_amount) AS avg_order_value,
       COUNT(*) AS orders
FROM invoices
GROUP BY year, month
ORDER BY year, month;

--3) Product mix change over time (revenue share per product by month)
WITH monthly_product AS (
    SELECT year,
           month,
           stock_code,
           SUM(sales) AS revenue
    FROM revenue_trends
    GROUP BY year, month, stock_code
),
monthly_total AS (
    SELECT year, month, SUM(revenue) AS total_revenue
    FROM monthly_product
    GROUP BY year, month
)

SELECT mp.year,
       mp.month,
       mp.stock_code,
       mp.revenue,
       mt.total_revenue,
       mp.revenue * 1.0 / NULLIF(mt.total_revenue, 0) AS revenue_share
FROM monthly_product mp
JOIN monthly_total mt
  ON mp.year = mt.year AND mp.month = mt.month
ORDER BY mp.year, mp.month, revenue_share DESC;

--4) Customers with more than 5 purchases (using purchase_count from average_revenue_per_customer)
SELECT customer_id,
       purchase_count
FROM average_revenue_per_customer
WHERE purchase_count > 5
ORDER BY purchase_count DESC;

--5) Countries with the most orders (count of invoices) in Q4 2011
SELECT
    op.country,
    COUNT(*) AS orders_q4
FROM operations op
JOIN revenue_trends rt
    USING (invoice_no)
WHERE op.invoice_date >= '2011-10-01'
  AND op.invoice_date <  '2012-01-01'
GROUP BY op.country
ORDER BY orders_q4 DESC;
