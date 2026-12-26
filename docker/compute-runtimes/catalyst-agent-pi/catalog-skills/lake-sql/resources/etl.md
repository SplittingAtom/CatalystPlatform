# ETL: bronze → silver → gold with SQL

How to build cleaned (silver) and business-ready (gold) tables from raw (bronze) data using
`POST /query/ctas`. All results were measured by turning one month of
`nyc.tlc_raw.yellow_trips` (4,052,230 rows after cleaning) into silver
`sqlbench.trips_cleaned.yellow_trips` and gold `sqlbench.trips.zone_daily_*`. Raw data:
`scripts/bench-lake/sql-practices/results/etl*.md`, `reload.md`, `join.md`.

## What the platform gives you

| Operation | Endpoint | Notes |
|---|---|---|
| Create table from a SELECT | `POST /query/ctas` `{sql, target_table, mode: "create", partition_by}` | Fails if the table exists |
| Append a SELECT's rows | `POST /query/ctas` `{…, mode: "append"}` | Fails if the table is missing; `partition_by` ignored |
| Drop + recreate | `POST /query/ctas` `{…, mode: "replace"}` | Drops snapshot history and Feature Store pins (CAT-151). Ask before using it. |
| Delete rows | `DELETE /tables/{catalog.ns}/{table}/data` `{filter, confirm: true}` | PyIceberg filter expression (the literal rules below apply) |
| Upsert from files | `POST /ingest/bulk/merge?mode=upsert&key_columns=…` | No SQL MERGE exists |

There is no `INSERT`, `UPDATE` or `MERGE` that persists. Admin DML runs in an in-memory DuckDB
and is lost. `target_table` must match `^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$`.
CTAS source SQL always runs on **DuckDB**, so every DuckDB rule in engines.md (docs/lake-sql/engines.md)
applies to it.

## Rule 1: never write more than ~900k rows per CTAS call (CAT-319)

| Attempt | Result |
|---|---|
| One CTAS of the whole month (4,052,230 rows), before the fix | **200 OK, `rows_written: 1000000`, table holds 1,000,000 rows.** 3M rows silently lost. |
| The same CTAS since the CAT-319 fix | 400 error, nothing written |
| Five chunks (`create` + 4×`append`), each 228k–984k rows | 4,052,230 rows = source, exact |

One call can write at most 1M rows (`CTAS_MAX_ROWS`). Aggregating CTAS is unaffected: the
gold build below read 4M rows and wrote 7,338.

**Chunking loop** (what an ETL skill should automate):

1. Count rows per natural slice (day or partition) on **DataFusion**, which is fast and has no
   pushdown traps:
   ```sql
   SELECT CAST(pickup_datetime AS DATE) AS d, count(vendor_id) AS n
   FROM nyc.tlc_raw.yellow_trips WHERE source_month = '2025-06-01' GROUP BY 1 ORDER BY 1
   ```
2. Pack consecutive slices into chunks of **≤ 900k** rows.
3. First chunk: `mode: "create"` with `partition_by`. Remaining chunks: `mode: "append"`.
4. If a call returns 400 *"returns more than 1,000,000 rows"*, that chunk wrote nothing: re-split it
   and retry. Chunks already written are unaffected.
5. At the end, compare `sum(rows_written)` with the source count from step 1.

## Rule 2: write the source SELECT so DuckDB can push it down

The slice filter must reach the Iceberg scan. Otherwise every chunk re-reads the whole bronze
table.

| One-day silver slice (107k–126k rows) | Time |
|---|---|
| ❌ cleaning rules and slice filter in one WHERE, with a col-vs-col rule (`dropoff > pickup`) | 22 s (cold) / 17 s / 3 s cached |
| ✅ slice filter alone in an inner WHERE ended by `LIMIT 2000000000`, cleaning rules outside | **1.4 s** |
| ❌ `source_month = '…' AND dropoff > pickup` (fallback can't rescue the partition column) | 68–83 s |

Template:

```sql
SELECT vendor_id,
       pickup_datetime,
       dropoff_datetime,
       CAST(pickup_datetime AS DATE)                           AS pickup_date,
       CAST(passenger_count AS INTEGER)                        AS passenger_count,
       trip_distance, pu_location_id, do_location_id, payment_type,
       fare_amount, tip_amount, total_amount,
       date_diff('minute', pickup_datetime, dropoff_datetime) AS duration_min,
       source_month
FROM (
    -- 1) pushable slice: col OP literal only, plain/ISO literals, unqualified lower-case columns
    SELECT vendor_id, pickup_datetime, dropoff_datetime, passenger_count, trip_distance,
           pu_location_id, do_location_id, payment_type, fare_amount, tip_amount,
           total_amount, source_month
    FROM nyc.tlc_raw.yellow_trips
    WHERE source_month = '2025-06-01'
      AND pickup_datetime >= '2025-06-15T00:00:00' AND pickup_datetime < '2025-06-16T00:00:00'
      AND trip_distance > 0 AND trip_distance < 200
      AND total_amount >= 0 AND total_amount < 1000
    LIMIT 2000000000          -- ends the captured WHERE; keep it
) AS src
-- 2) everything else: column-vs-column checks, functions, casts
WHERE dropoff_datetime > pickup_datetime
```

Literal rules for the pushable part (each mistake is a full scan or an HTTP 500):
- date column: `'2025-06-15'`
- timestamp column: `'2025-06-15T00:00:00'` (the `T` is required; `'2025-06-15'` → 500)
- timestamptz: `'2025-06-15T00:00:00+00:00'`
- decimal(p,s): write the literal at scale s (`1000.00`) or as an integer
- no `DATE`/`TIMESTAMP` keywords, casts, functions, `LIKE`, aliases or upper-case column names

## Rule 3: partition silver by the column readers filter on

| Silver write (946k rows) | Time |
|---|---|
| unpartitioned | 6.7 s |
| `partition_by: [{source_column: "pickup_date", transform: "identity"}]` | 4.6 s |
| `transform: "month"` | 4.6 s |

Partitioning cost nothing at write time. It pays off on reads and on reloads:

| Read one day | DuckDB | DataFusion |
|---|---|---|
| silver, day-partitioned, `WHERE pickup_date = '2025-06-15'` | 0.1–0.5 s | 0.07–0.6 s |
| bronze, partition + timestamp range | 500 (literal without `T`) / 0.4 s with `T` | 0.45–0.6 s |

Pick a grain that keeps partitions above ~100k rows; tiny partitions become small-file tables
(see other-patterns.md (docs/lake-sql/other-patterns.md)). Transforms available:
`identity`, `year`, `month`, `day`, `hour`, `bucket` (N), `truncate` (W).

## Rule 4: idempotent reloads = delete the slice, append the slice

```text
DELETE /tables/sqlbench.trips_cleaned/yellow_trips/data
  {"filter": "pickup_date = '2025-06-15'", "confirm": true}      -> 0.74 s, metadata-only
POST /query/ctas {mode: "append", sql: <one-day template>}        -> 1.4 s, 119,448 rows
```

- If the delete filter matches whole partitions, it only drops files (snapshot summary:
  `deleted-data-files: 1`). Filters that cut through files rewrite them.
- The two steps are separate snapshots, so a reader in between sees the slice missing. Schedule
  reloads off-peak, or build into a staging table and swap with `replace` (which loses
  history).
- Incremental loads: read the target's watermark (`SELECT max(pickup_datetime) AS w FROM silver`)
  and append the slice `>= w` from bronze. Use `>` plus a dedupe if timestamps can repeat.

## Rule 5: build gold from silver, and keep it small

```sql
SELECT pickup_date, pu_location_id,
       count(vendor_id)   AS trips,        -- BIGINT: fine
       sum(total_amount)  AS revenue,
       sum(tip_amount)    AS tips,
       avg(trip_distance) AS avg_distance_mi,
       avg(duration_min)  AS avg_duration_min
FROM sqlbench.trips_cleaned.yellow_trips
GROUP BY pickup_date, pu_location_id
```

| Gold build (month → 7,338 rows) | Time |
|---|---|
| ✅ from silver | 4.2 s |
| from bronze (cleaning subquery inline) | 22 s |

- Gold rows are what dashboards read. A gold rollup answered trend queries 30–60× faster than
  bronze (bi-queries.md (docs/lake-sql/bi-queries.md)).
- Rebuild gold with `replace` only if nothing pins it. Otherwise delete the affected dates and
  append.
- **Types:** never write unsigned integers. DuckDB `hash()` returns UBIGINT, and a CTAS with an
  unsigned column fails with a 500 **after creating an empty table** (CAT-322); delete that table
  before retrying `create`. Tables written outside the lake with unsigned columns (the `nyc.tlc`
  gold tables) can't be read by DataFusion. Cast to `BIGINT`, or `DECIMAL(20,0)` for hashes.
- Alias every column. CTAS column names come from the SELECT.

## Rule 6: dedupe with DISTINCT, use row_number only for "latest per key"

| Dedupe | DuckDB (one day, 119k) | DataFusion (month, 4.05M) |
|---|---|---|
| ✅ `SELECT DISTINCT <key cols>` | 0.1–0.2 s | 1.8 s |
| `GROUP BY ALL` | 0.2–0.9 s | — |
| `QUALIFY row_number() OVER (PARTITION BY … ) = 1` | 0.7 s | — |
| `row_number()` in a subquery + `WHERE rn = 1` | **500** (outer WHERE pushed) | 11 s |

For exact duplicates use `DISTINCT`. For "latest version per id" use `QUALIFY row_number() OVER
(PARTITION BY id ORDER BY updated_at DESC) = 1`, which works on both engines. Never write
`WHERE rn = 1` around it on DuckDB. To count duplicates on DataFusion, count a `DISTINCT` subquery
rather than `count(DISTINCT (a, b, …))`, which failed with timestamp/double members.

## Rule 7: verify from the write, not from an immediate read (CAT-323)

- A count straight after an append returned the **pre-append** total, and one DuckDB pod was still
  stale more than 60 s later. A table created seconds earlier was *"schema does not exist"* on
  another pod.
- Verify with: the sum of `rows_written` across calls (each at most 1,000,000), plus
  `GET /tables/{catalog.ns}/{table}/snapshots` → last snapshot `summary.total-records`. If you must
  verify by query, wait ≥ 60 s and run it on `engine: "datafusion"`, which was correct
  immediately in our runs.

## ETL checklist for an agent

1. Create the target namespace with the right tier (`POST /namespaces`: silver for cleaned, gold
   for aggregates).
2. Count the source per slice on DataFusion; plan chunks of ≤ 900k rows.
3. Write the source SELECT with a pushable inner WHERE, ISO literals and `LIMIT 2000000000`;
   put cleaning rules outside.
4. `create` with `partition_by` on the reader's filter column, then `append` the rest.
   On a 400 for too many rows, re-split that chunk; it wrote nothing.
5. Cast hashes and unsigned values to `BIGINT`. Alias every column.
6. Verify via `rows_written` totals and the snapshots endpoint.
7. Build gold from silver with aggregating CTAS; keep it to thousands or millions of rows.
8. Reload = partition-aligned `DELETE` + `append`. Avoid `replace` on pinned or history-bearing
   tables.

## Compacting small-file tables

A table with many small files (check `total-data-files` against `total-records` in the
snapshot summary) is slow on DuckDB: 354k rows in 483 files took 25 s, and after one CTAS
rewrite into a new table 0.5 s (DataFusion: 5.3 s → 0.4 s). Rewrite with CTAS into a new
table (chunked if > 900k rows), move readers over, then drop the old table. `replace` onto the
same name also works, but drops history and Feature Store pins, so ask first.
