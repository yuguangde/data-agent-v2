---
name: data-quality
description: >
  Assess data quality: missing values, duplicate rows, outliers, inconsistent
  categories, and referential integrity between tables. Instructions only.
---

# Data Quality Assessment

Apply a structured quality check before trusting any number. Work through these
dimensions and report a short scorecard with concrete counts.

1. **Completeness** — missing values per column.
   - SQL: `SELECT COUNT(*) - COUNT(col) AS missing FROM table;`
   - pandas: `df.isna().sum()`.
2. **Uniqueness** — duplicate keys / rows.
   - pandas: `df.duplicated(subset=["id"]).sum()`.
3. **Validity** — values outside the expected domain (negative quantities, dates
   in the future, unknown categories).
4. **Consistency** — do category spellings agree (e.g. "CA" vs "California")?
5. **Referential integrity** — orphan foreign keys.
   - SQL: rows in `orders` whose `customer_id` is absent from `customers`.
6. **Outliers** — flag numeric values beyond a sensible range (e.g. z-score > 3
   or outside the 1st/99th percentile).

Conclude with: which issues are **blocking** (change the answer) versus
**cosmetic** (note-and-move-on). Never silently drop rows — state what you excluded.
