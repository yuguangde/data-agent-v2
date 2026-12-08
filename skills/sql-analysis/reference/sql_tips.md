# SQLite cheatsheet for analysis

- **Top N by a metric**

  ```sql
  SELECT category, SUM(quantity * unit_price) AS revenue
  FROM order_items
  GROUP BY category
  ORDER BY revenue DESC
  LIMIT 5;
  ```

- **Join orders to customers**

  ```sql
  SELECT c.name, SUM(o.total) AS spend
  FROM orders o
  JOIN customers c ON c.id = o.customer_id
  GROUP BY c.name
  ORDER BY spend DESC;
  ```

- **Monthly trend** (SQLite `strftime`)

  ```sql
  SELECT strftime('%Y-%m', order_date) AS month, SUM(total) AS revenue
  FROM orders
  GROUP BY month
  ORDER BY month;
  ```

- **Rank within a group** (window function)

  ```sql
  SELECT * FROM (
    SELECT category, product, revenue,
           RANK() OVER (PARTITION BY category ORDER BY revenue DESC) AS rnk
    FROM sales
  ) WHERE rnk = 1;
  ```

Pitfalls: SQLite does integer division for two integer operands — multiply by
`1.0` when you need a float ratio. Dates are stored as text in `YYYY-MM-DD`, so
lexical comparison works but arithmetic does not.
