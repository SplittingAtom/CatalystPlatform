# BI and dashboard queries

Recipes for the BI questions agents get asked most often, each benchmarked naive against
best. Unless stated, the fact table is `nyc.tlc_raw.yellow_trips` (bronze, 201M rows, 81
files, identity-partitioned by `source_month`, a date). Times are warm medians of 3 runs
(wall clock, including HTTP). Raw data: `scripts/bench-lake/sql-practices/results/bi1.md`,
`bi2.md`, `join.md`.

General shape of a good BI query: **one big table, filtered on its partition column with plain
literals, named columns, aggregated on the server, joined to small dimensions after
aggregating, with `LIMIT`.**

## 1. KPI tiles (single-row aggregates over a time window)

```sql
SELECT count(vendor_id)  AS trips,
       sum(total_amount) AS revenue,
       avg(trip_distance) AS avg_mi
FROM nyc.tlc_raw.yellow_trips
WHERE source_month = '2025-06-01'
```

| Variant | DuckDB | DataFusion |
|---|---|---|
| ✅ partition column, string literal | 2.3 s (0.3 s cached) | 0.9 s |
| ❌ partition column, `DATE '2025-06-01'` | 74 s | 1.0 s |
| ❌ event-time range with `TIMESTAMP '…'` | 73–75 s | — |
| ✅ partition + event-time `'2025-06-10T00:00:00'` range (one week) | 0.8 s | 1.0 s |
| ❌ `date_trunc('month', pickup_datetime) = '…'` | — | 30 s |
| `count(*) … WHERE` vs `count(vendor_id) … WHERE` | 2.5 s vs **0.23 s** | 0.32 s vs 0.23 s |
| auto routing (went to DataFusion) | — | 0.35 s |

Rules:
- Find the partition column first (`GET /tables/{catalog.ns}/{table}/partitions`) and filter on
  it. Add an event-time range inside the partition for finer windows.
- Timestamp literals need ISO-8601 with `T`. Never wrap the filtered column in a function.
- Count a named, non-null column. `count(*)` with any WHERE reads every column on DuckDB.
- Conditional KPIs use `sum(CASE WHEN … THEN 1 ELSE 0 END)`. On DuckDB, `count(*) FILTER (WHERE …)`
  placed before the main WHERE cost 74 s against 0.6 s.

## 2. Trends (time series)

| Variant | Engine | Time |
|---|---|---|
| ❌ full history from bronze, `GROUP BY date_trunc('month', pickup_datetime)` | DataFusion | 31 s |
| full history from bronze, `GROUP BY source_month` (partition column) | DataFusion | 15 s |
| ✅ full history from a gold rollup (`nyc.tlc.zone_monthly`) | DuckDB | **0.2–0.5 s** |
| 12 months from bronze, `source_month BETWEEN '2025-01-01' AND '2025-12-01'` | DataFusion | 2.6 s |
| same | DuckDB | 15 s |

```sql
-- best: read the gold rollup
SELECT source_month, sum(trips) AS trips, sum(total_usd) AS revenue
FROM nyc.tlc.zone_monthly
WHERE taxi_type = 'yellow'
GROUP BY source_month
ORDER BY source_month
```

Rules:
- Check for a gold table (namespace without `_raw`/`_cleaned` suffix) before aggregating bronze.
  Gold was 30–60× faster here.
- If you must aggregate raw data, group by the partition column when its grain fits. Computing
  `date_trunc` per row doubled the time.
- Multi-partition ranges on big tables belong on DataFusion (6× faster than DuckDB's sequential
  per-file scan).
- `nyc.tlc.*` gold tables currently fail on DataFusion (UInt64 counts, CAT-322). DuckDB reads them
  fine and auto routing sends them there.

## 3. Fact × dimension (top-N by a dimension attribute)

```sql
-- best on both engines: aggregate the fact in a derived table, then join the small dimension
SELECT z.borough, z.zone, f.trips
FROM (SELECT pu_location_id, count(vendor_id) AS trips
      FROM nyc.tlc_raw.yellow_trips
      WHERE source_month = '2025-06-01'
      GROUP BY pu_location_id) AS f
JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = f.pu_location_id
ORDER BY f.trips DESC
LIMIT 10
```

| Variant | DuckDB | DataFusion |
|---|---|---|
| join then aggregate, `WHERE t.source_month = …` | 500 (see below) | 0.48 s |
| join with the filter in `ON` | not run (materializes 201M rows) | 0.65 s |
| ✅ aggregate in a derived table, then join | 500 (WHERE applied to the dimension) | **0.29 s** |
| gold table | 0.28 s | 500 (CAT-322) |

**DuckDB and joins.** Every table in a DuckDB join is loaded in full, and any `WHERE` is bound
against every table, which is an HTTP 500 whenever one table lacks the column. On DuckDB:
- only join tables that are small in their entirety (a few million rows at most);
- put every filter in the `ON` clauses and write no `WHERE` at all:

```sql
-- DuckDB-safe star join (TPC-DS sf1, 2.88M-row fact): 2.1–2.9 s
SELECT d.d_year, i.i_brand, sum(ss.ss_ext_sales_price) AS sales
FROM tpcds.sf1.store_sales ss
JOIN tpcds.sf1.date_dim d ON d.d_date_sk = ss.ss_sold_date_sk AND d.d_moy = 11
JOIN tpcds.sf1.item i     ON i.i_item_sk = ss.ss_item_sk     AND i.i_manufact_id = 128
GROUP BY d.d_year, i.i_brand
ORDER BY sales DESC
LIMIT 10
```

| Star join (TPC-DS Q3 shape) | DuckDB | DataFusion |
|---|---|---|
| sf1 (2.88M fact), filters in `WHERE` | **500** | 0.75–1.3 s |
| sf1, filters in `ON` | 2.1–2.9 s | 1.1–1.2 s |
| sf1, pre-aggregated fact in a CTE | 3.4–5.1 s | 400 (CTE refused, CAT-320) |
| sf10 (28.8M fact), filters in `WHERE` | — | 6.3–6.8 s |
| sf10 plus a literal fact-key range | — | 6.9–8.3 s (no gain: fact is unpartitioned and unsorted) |

On DataFusion, the classic form (joins plus `WHERE` filters on the dimensions) is fine; the
optimizer handles it. Adding redundant key ranges doesn't help unless the fact is partitioned
or sorted on that key.

## 4. Distinct counts and percentiles

| Query (one month, 4.3M rows) | DuckDB | DataFusion |
|---|---|---|
| `count(DISTINCT pu_location_id)` | 0.26 s | 0.26 s |
| approximate distinct | 0.18 s | 0.42 s |
| `median(fare_amount)` | 0.33 s | 0.60 s |
| `percentile_cont(0.95) WITHIN GROUP (ORDER BY fare_amount)` (portable) | 0.31 s | 0.63 s |
| approximate percentile | 0.54 s | 0.26 s |
| **full history (201M)**: exact distinct vs `approx_distinct` | — | 4.0 s vs **11.5 s** |

Rules:
- Exact functions are fast enough at BI scale. Approximate ones gave no win and, on a
  low-cardinality column over the full history, were 3× slower. Use exact unless measured
  otherwise.
- The portable forms are `count(DISTINCT x)`, `median(x)`, `percentile_cont(p) WITHIN GROUP
  (ORDER BY x)` and `quantile_cont(x, p)`. Approximate names differ per engine
  (`approx_count_distinct`/`approx_quantile` on DuckDB, `approx_distinct`/
  `approx_percentile_cont` on DataFusion). Each is an error on the other engine.

## 5. Top-N detail rows

| Variant | DuckDB | DataFusion |
|---|---|---|
| ✅ named columns, one partition, `ORDER BY total_amount DESC LIMIT 10` | 1.0 s | 0.84 s |
| ❌ `SELECT *`, same | 2.1 s | 2.1 s |
| named columns, full history | — | 25 s (LIMIT doesn't prune files) |

Always bound the scan with a partition filter. `LIMIT` alone doesn't make a full-table sort cheap.

## 6. Small tables and gold tables (< 10M rows)

| Query (5 runs) | DuckDB | DataFusion | auto |
|---|---|---|---|
| `mlb.lahman.batting` 128k rows, group by year | 0.42 s | 0.25 s | — |
| lahman join (filter in `ON`) | 0.26 s | 0.12 s | — |
| gold `nyc.tlc.daily_summary`, 100 rows | 0.24 s | 500 (CAT-322) | 0.19 s |

Both engines answer small queries in a few hundred ms, and DataFusion is often a little faster
when warm. Default to auto. Pin DataFusion for joins (filters can stay in `WHERE`); pin DuckDB for
DuckDB-only syntax.

## BI checklist for an agent

1. Prefer a gold table. If you can't find one, look up the bronze/silver table's partition
   column.
2. Filter on the partition column with `'YYYY-MM-DD'`. For timestamps, use `'YYYY-MM-DDTHH:MM:SS'`.
3. Name the columns. Use `count(<col>)`, and `sum(CASE …)` for conditional counts.
4. Aggregate the fact in a derived table, then join dimensions. No CTEs if the query might reach
   DataFusion.
5. `ORDER BY … LIMIT ≤ 1000`, and alias every expression (DataFusion otherwise names it
   `sum(c_n_t.col)`).
6. Big tables (≥ 10M rows) or joins → DataFusion. If it fails with *Tables must be referenced…*,
   remove the CTE.
