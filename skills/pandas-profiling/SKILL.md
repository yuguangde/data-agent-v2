---
name: pandas-profiling
description: >
  Profile and explore loaded CSV DataFrames: shape, dtypes, missing values,
  numeric summary statistics, and quick per-column distributions.
allowed-tools: [load_csv, run_pandas, profile_frame]
entrypoints: [tools.py]
---

# Pandas Profiling

Use this skill when the request concerns a CSV rather than the SQL database.

1. **Load first.** Call `load_csv` with the file name under the uploads directory
   (e.g. `sales.csv`). This registers the frame under a name you'll reuse.
2. **Profile.** Call `profile_frame(name)` for an at-a-glance summary: row/column
   counts, dtypes, missingness, and numeric summary stats.
3. **Analyze with `run_pandas`.** A snippet has `df`, `pd`, and `result` available.
   Assign the final object to `result`:

   ```python
   result = df.groupby("month")["total"].sum().reset_index()
   ```

   Imports are not allowed; stick to pandas methods on `df`.
4. **Report concrete numbers** (totals, means, top rows), not just the code.
