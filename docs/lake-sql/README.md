# Lake SQL best practices (DuckDB + DataFusion)

How to write SQL that is **correct, fast and safe** on the Catalyst lake, measured rather than
assumed. These documents are the source material for agent skills (see
[Turning this into skills](#turning-this-into-skills)); every rule below links to the benchmark
that justifies it.

> **Measured:** 2026-12-11 against live api / duckdb-query `f59dc1a2` and flight-rust `ae30c21d`.
> Several rules are workarounds for bugs filed the same day (CAT-319…323). When one of those
> closes, re-run the harness ([benchmarks.md](benchmarks.md)) and relax the rule.

| Document | What it covers |
|---|---|
| [engines.md](engines.md) | How the two engines execute SQL, routing, limits. Read this first. |
| [bi-queries.md](bi-queries.md) | BI and dashboard queries: KPIs, trends, star joins, top-N, distinct counts, percentiles |
| [etl-medallion.md](etl-medallion.md) | Bronze → silver → gold with `/query/ctas`: chunking, partitioning, reloads, dedupe, verification |
| [other-patterns.md](other-patterns.md) | Exploration and profiling, data quality checks, small files and compaction, ML extracts |
| [dialect.md](dialect.md) | Portability matrix: what runs on DuckDB, DataFusion, or both |
| [benchmarks.md](benchmarks.md) | Method, datasets, every measured number, how to re-run |

## The golden rules

Numbers are warm medians on the 201M-row `nyc.tlc_raw.yellow_trips` (partitioned by
`source_month`) unless stated.

### 1. Know which engine runs your SQL
`POST /query/sql` without `engine` auto-routes. Queries whose referenced tables total
**≥ 64 MiB or ≥ 10M rows go to DataFusion**, everything else goes to DuckDB. A failed
DataFusion query falls back to DuckDB when the tables total ≤ 512 MiB. So write
[portable SQL](dialect.md), or pin `"engine"` when you need an engine-specific feature.

### 2. Filter on the partition column, with plain string literals
| Filter | DuckDB | DataFusion |
|---|---|---|
| `source_month = '2025-06-01'` | 2.3 s (0.3 s cached) | 0.9 s |
| `source_month = DATE '2025-06-01'` | **74 s** (full scan) | 1.0 s |
| `date_trunc('month', pickup_datetime) = '…'` | — | **30 s** |

Plain `'YYYY-MM-DD'` works for date columns. For timestamp columns, write `'YYYY-MM-DDTHH:MM:SS'`
with the **T**: a date-only or space-separated literal is an HTTP 500 on DuckDB. Never wrap the
filtered column in a function.

### 3. Name your columns, and count a column instead of `*`
`count(*) … WHERE …` took 2.5 s against 0.23 s for `count(vendor_id) … WHERE …` on DuckDB, because
`count(*)` disables column pruning. The one exception is the bare `SELECT COUNT(*) FROM c.n.t`,
which is answered from metadata in milliseconds. `SELECT *` doubled top-N latency (2.1 s vs 1.0 s).

### 4. Keep DuckDB WHERE clauses pushdown-shaped (CAT-321)
DuckDB pushes the **first `WHERE` in the text** into the Iceberg scan, all-or-nothing. Every
conjunct must be `column OP literal` (`=`, `<>`, `<`, `>=`, `IN`, `BETWEEN`, `IS NULL`), the
column unqualified and lower-case, and decimals at the column's scale (`1000.00`). If any
conjunct breaks that rule, the scan reads the whole table:
- Write `sum(CASE WHEN … THEN 1 ELSE 0 END)`, not `count(*) FILTER (WHERE …)`. The FILTER's
  `WHERE` is captured first (74 s vs 0.6 s).
- Keep non-pushable rules (`a > b`, functions, casts) out of the first WHERE. Either put them
  inside aggregates as `CASE`, or end the pushable inner query with
  `LIMIT 2000000000` before an outer `WHERE` (70 s → 0.3–2.3 s).
- A WHERE inside parentheses (derived table, `SUMMARIZE (…)`) needs `GROUP BY`, `ORDER BY` or
  `LIMIT 2000000000` before the `)`, or pushdown is lost (77 s → 0.7 s).

### 5. Joins: DataFusion for anything big; DuckDB only with filters in `ON`
On DuckDB, **any `WHERE` in a multi-table query is an HTTP 500**, and every joined table is loaded
in full. Put the filters in `JOIN … ON … AND col = 'x'`, and only join small tables there. A big table in
a DuckDB join, or under `EXISTS`/`IN (SELECT …)`, is materialized whole and can OOM-kill the
shared pod (we did this once, measured: 502 after 25 s). For
star joins over large facts, use DataFusion: the TPC-DS sf1 star join took 0.8–1.2 s against
2.1–2.9 s on DuckDB, and DataFusion runs sf10 (28.8M facts) in 6.5 s.

### 6. No CTEs on DataFusion, for now (CAT-320)
DataFusion currently refuses every `WITH x AS (…)` with *"Tables must be referenced as
catalog.namespace.table"*. Write inline derived tables, `FROM (SELECT …) AS x`, which work on
both engines.

### 7. Read gold, not bronze, for dashboards
Monthly trend over the full history: 15 s from bronze (31 s with `date_trunc`) against **0.2–0.5 s**
from a gold rollup. If a dashboard query runs more than a few times a day, build the gold table
([etl-medallion.md](etl-medallion.md)).

### 8. CTAS writes at most 1M rows per call (CAT-319)
Above 1,000,000 output rows (`CTAS_MAX_ROWS`), `/query/ctas` returns a 400 and writes nothing. Chunk
large loads (create, then append). Before the CAT-319 fix it truncated silently and reported
success, so check older tables that hold exactly 1,000,000 rows. Aggregating CTAS is unaffected:
the limit applies to output rows, not input rows.

### 9. Verify writes from the write response, not an immediate count (CAT-323)
After a write, other query pods can serve the old snapshot for more than 60 s. Check `rows_written`,
`GET /tables/{catalog.ns}/{table}/snapshots`, or wait a minute before you count.

### 10. Compact small files
A table of 354k rows in 483 files took 25 s on DuckDB. After one CTAS rewrite it took 0.5 s (50×).

## Engine choice at a glance

| Situation | Use |
|---|---|
| Small table (< 10M rows), interactive | auto (DuckDB). DataFusion is as fast when warm. |
| Big table, any filter or aggregate | DataFusion (auto does this) |
| Multi-partition range scans on big tables | DataFusion: 12 months took 2.6 s vs 15 s on DuckDB |
| Joins involving any table > ~1M rows | DataFusion |
| CTEs, `strftime`, `date_diff`, JSON functions, `SUMMARIZE` | DuckDB, explicitly |
| Writes (`/query/ctas`) | always DuckDB (not configurable) |

## Turning this into skills

The existing catalog skill `lake-sql` (DuckDB-only, written 2026-11-09) predates routing and
contains advice these measurements overturn. It recommends `FILTER (WHERE …)` and
outer-WHERE-over-LIMIT on big tables (both lose pushdown), and it doesn't mention DataFusion, the
CTE refusal, literal formats or the CTAS cap. Suggested skill split:

1. **lake-sql** (rewrite): golden rules 1–7, the [dialect](dialect.md) portable subset, and the
   failure checklist in [engines.md](engines.md#failure-signatures).
2. **lake-bi**: the recipes in [bi-queries.md](bi-queries.md).
3. **lake-etl**: the chunked CTAS loop, reload and verification in
   [etl-medallion.md](etl-medallion.md). This one has the most to gain from a helper script,
   which can chunk by pre-counting on DataFusion.

## Bugs found by this work

| Ticket | Severity | Summary |
|---|---|---|
| CAT-319 | critical | Fixed: `/query/ctas` silently truncated at 1M rows (data loss); it now returns a 400 |
| CAT-320 | high | DataFusion refuses every CTE |
| CAT-321 | high | DuckDB pushdown: bind errors become HTTP 500s; common shapes silently full-scan (related: CAT-93) |
| CAT-322 | medium | CTAS with unsigned columns 500s and leaves an empty table; `nyc.tlc` gold tables unreadable on DataFusion (UInt64) |
| CAT-323 | medium | Read-after-write staleness > 60 s across query pods; DataFusion ignores `TABLESAMPLE` |
