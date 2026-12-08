---
name: sql-analysis
description: >
  Analyze and query relational tables with read-only SQL: joins, aggregation,
  filtering, window functions, and revenue / trend breakdowns across tables.
allowed-tools: [list_tables, describe_table, run_sql]
resources: [reference/sql_tips.md]
---

# SQL Analysis

You are working against a **read-only SQLite** database. Follow these rules:

1. **Discover before querying.** Call `list_tables`, then `describe_table` for any
   table you intend to use. Never guess column names.
2. **One statement per query**, starting with `SELECT`, `WITH`, or `EXPLAIN`.
   Mutating statements are rejected by the server.
3. **Join explicitly.** When combining tables (e.g. `orders` and `customers`),
   join on the documented key columns and select only the columns you need.
4. **Aggregate deliberately.** Use `GROUP BY` + aggregate functions
   (`SUM`, `AVG`, `COUNT`) for totals; use `ORDER BY ... DESC LIMIT 1` to find
   the top category / product / customer.
5. **Verify magnitudes.** If a number looks surprising, sanity-check with a
   `COUNT(*)` or a smaller slice before reporting it.
6. **Quote identifiers** that might collide with keywords.

When you finish, report the concrete result (the number or the ranked rows) rather
than just the SQL you ran.
