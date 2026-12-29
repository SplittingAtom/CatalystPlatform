# Evidence: before and after

Measured 2026-12-11 on the live lake (api/duckdb-query `f59dc1a2`, flight-rust `ae30c21d`).
Harness and raw results: `scripts/bench-lake/sql-practices/` in the platform repo.

Median wall time across all successful runs (2–5 per variant), naive form against the
best-practice form, on the same table and engine unless the change itself switches engine.
Computed from `scripts/bench-lake/sql-practices/results/*.jsonl`.

| Use case | Before (naive) | After (best practice) | Speedup |
|---|---|---|---|
| 1-day slice, DuckDB: `TIMESTAMP '…'` → `'…T00:00:00'` | 77.3 s | 0.54 s | 143× |
| Small-file table, DuckDB: 483 files → compacted with one CTAS | 25.6 s | 0.51 s | 50× |
| Conditional count, DuckDB: `FILTER (WHERE …)` → `sum(CASE …)` | 74.5 s | 1.65 s | 45× |
| Monthly trend: bronze `date_trunc` (DataFusion) → gold rollup | 31.2 s | 0.79 s | 40× |
| 1-month KPI, DuckDB: `DATE '…'` → `'2025-06-01'` | 73.8 s | 2.28 s | 32× |
| Column-vs-column filter, DuckDB: one WHERE → inner `LIMIT` split | 69.6 s | 2.39 s | 29× |
| 1-month KPI, DataFusion: `date_trunc(col) = …` → partition filter | 30.1 s | 1.23 s | 25× |
| ETL one-day CTAS: naive WHERE → pushdown-safe WHERE + `LIMIT` | 22.4 s | 1.44 s | 16× |
| Filtered count, DuckDB: `count(*)` → `count(col)` | 2.43 s | 0.23 s | 11× |
| Dedupe a month, DataFusion: `row_number()` → `DISTINCT` | 11.1 s | 1.85 s | 6× |
| 12-month range: DuckDB → DataFusion | 15.5 s | 2.74 s | 6× |
| Gold build: from bronze → from silver | 22.2 s | 4.19 s | 5× |
| Distinct count over 201M rows, DataFusion: approximate → exact | 11.5 s | 4.05 s | 3× |
| Top-10 rows, DuckDB: `SELECT *` → named columns | 2.11 s | 1.04 s | 2× |

The "approximate → exact" row is counter-intuitive: on that low-cardinality column,
`approx_distinct` was slower than the exact count.

Fixes where the "before" was an error or a wrong answer, not a slow query:

| Use case | Before | After |
|---|---|---|
| Month CTAS (4,052,230 rows) | 200 OK, but only 1,000,000 rows written (CAT-319) | Chunked: all 4,052,230 rows written, about 69 s total |
| DuckDB star join with filters in `WHERE` | HTTP 500 | Filters in `JOIN … ON`: 2.1–2.9 s (DataFusion: 0.75–1.3 s) |
| DuckDB timestamp literal without `T`, alias-qualified or upper-case column | HTTP 500 | Correct form: 0.2–0.7 s |
| CTE on DataFusion | HTTP 400 (CAT-320) | Inline derived table: works on both engines |
| DuckDB orphan check (`NOT EXISTS`) on 201M rows | duckdb-query pod out of memory, 502 | Same query on DataFusion: 0.75 s |

Small tables (lahman, gold) run in 0.1–0.4 s on either engine whichever way you write the
query, so the rules pay off on big tables.

