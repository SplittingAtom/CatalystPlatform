# Other frequent query patterns

Exploration, data-quality checks, small-file maintenance and data extracts. Sections marked
**measured** have benchmark rows in `scripts/bench-lake/sql-practices/results/`. The rest apply
the measured rules from [engines.md](engines.md) to a new shape.

## Exploration before writing SQL

Discovery doesn't work through SQL on either engine: `SHOW TABLES` and `information_schema` are
empty on DuckDB and refused on DataFusion. Use the catalog:

| Need | Call |
|---|---|
| namespaces and tiers | `GET /namespaces`, MCP `list_namespaces` |
| tables in a namespace | `GET /tables/catalog/{catalog}/{namespace}`, MCP `list_tables` |
| columns and types | `GET /tables/{catalog.ns}/{table}/schema`, MCP `describe_table` |
| **partition spec** | `GET /tables/{catalog.ns}/{table}/partitions` |
| size (rows, files, bytes) | `GET /tables/{catalog.ns}/{table}/snapshots`: last `summary.total-records`, `total-data-files`, `total-files-size` |
| exact row count | `SELECT COUNT(*) FROM c.n.t`, exactly that shape (metadata, about 0.1 s at any size) |

The size tells you which engine auto-routing will choose (≥ 10M rows or ≥ 64 MiB → DataFusion)
and whether DuckDB-only syntax is safe. Columns are snake_case as ingested; confirm names from
the schema, because a wrong name is a generic 400/500.

## Profiling a table (measured)

- DuckDB: `SUMMARIZE (SELECT c1, c2 FROM c.n.t WHERE <partition filter> LIMIT 2000000000)` (pin
  `engine: "duckdb"`; DataFusion fails). The `LIMIT` before `)` keeps pushdown: without it,
  one month of the 201M-row table took 77 s, with it 2.6 s (measured). For a whole table, use the
  table-profiler skill.
- Portable: one aggregate pass with named columns:
  ```sql
  SELECT count(fare_amount)                          AS non_null,
         count(DISTINCT payment_type)                AS distinct_payment_types,
         min(fare_amount) AS min_fare, max(fare_amount) AS max_fare,
         median(fare_amount)                         AS p50_fare,
         sum(CASE WHEN fare_amount < 0 THEN 1 ELSE 0 END) AS negative_fares
  FROM nyc.tlc_raw.yellow_trips
  WHERE source_month = '2025-06-01'
  ```
  (0.8–2.6 s for a month of 4.3M rows on either engine; measured.)
- Samples: `WHERE random() < p` is portable, but on DuckDB it disables pushdown, so combine it
  with a partition filter in an inner query (see the split pattern in
  [etl-medallion.md](etl-medallion.md#rule-2-write-the-source-select-so-duckdb-can-push-it-down)).
  `TABLESAMPLE` is silently ignored on DataFusion.
- Peek at rows: name the columns, add a partition filter, `LIMIT 20`. `SELECT *` doubled
  latency in our top-N tests.

## Data-quality checks (measured)

Write them as single-pass aggregates that return one row, so one query answers several checks:

```sql
-- completeness + validity + range, one partition
SELECT count(vendor_id)                                              AS rows_,
       count(vendor_id) - count(passenger_count)                      AS null_passenger_count,
       sum(CASE WHEN dropoff_datetime <= pickup_datetime THEN 1 ELSE 0 END) AS bad_durations,
       sum(CASE WHEN total_amount < 0 THEN 1 ELSE 0 END)                    AS negative_totals,
       min(pickup_datetime) AS first_pickup, max(pickup_datetime) AS last_pickup
FROM nyc.tlc_raw.yellow_trips
WHERE source_month = '2025-06-01'
```

- Column-vs-column rules go **inside `CASE`**, never in the pushdown WHERE. As a CASE inside the
  aggregate the check ran in 0.4 s; in the WHERE it ran in 70 s (measured).
- Duplicates (measured): compare `count(*)` of the slice with `count(*)` of a
  `SELECT DISTINCT <key cols>` subquery. DataFusion did a 4M-row month in 1.8 s.
  `count(DISTINCT (many cols))` failed on DataFusion with timestamp/double members.
- Referential integrity (orphans): `NOT EXISTS` is portable, but on a big table **run it on
  DataFusion only** (measured). On DuckDB the `SELECT` inside the WHERE disables pushdown and the
  second table forces full materialization: this exact query on the 201M-row table **OOM-killed a
  duckdb-query pod** (502 after 25 s). DataFusion answered in 0.75 s:
  ```sql
  SELECT count(t.vendor_id) AS orphans
  FROM nyc.tlc_raw.yellow_trips t
  WHERE t.source_month = '2025-06-01'
    AND NOT EXISTS (SELECT 1 FROM nyc.tlc_raw.taxi_zones z WHERE z.location_id = t.pu_location_id)
  ```
  (pin `engine: "datafusion"`)
- Freshness: `max(event_time)` filtered to the latest partition, or the last snapshot's
  `timestamp_ms`.

## Small files and compaction (measured)

Streaming ingests (many tiny appends) produce many small files, and DuckDB opens them one at a
time:

| `home.assistant.states`, 354,522 rows | DuckDB | DataFusion |
|---|---|---|
| 483 files, group-by aggregate | 25–32 s | 5.3 s cold / 0.5 s warm |
| same data after one CTAS rewrite (1 file) | **0.5 s** | 0.39 s |
| cost of the rewrite (`/query/ctas` create, 354k rows) | 3.7 s | — |

- Check `total-data-files` against `total-records` in the snapshot summary. Under ~50k rows per
  file on a table you query often means it's worth compacting.
- Compaction via SQL: CTAS the table into a new table (chunked if it has > 900k rows), switch
  readers over, then drop the old one. There is no in-place compaction yet:
  `POST /tables/{ns}/{t}/maintain` only expires snapshots. `replace` onto the same name works
  but drops snapshot history and Feature Store pins.
- `catalyst.system.events` is the extreme case (tens of thousands of tiny files). Use MCP
  `query_event_log`, not SQL.

## Extracting data (ML training sets, exports)

- Every SQL entry point caps results at **1,000,000 rows**. DuckDB truncates silently;
  DataFusion sets `truncated: true`. JSON is also the slowest way to move rows.
- For training data, aggregate or sample in SQL first (features per entity, a `random() < p`
  sample inside a partition filter). Pull at most hundreds of thousands of rows.
- `POST /query/sql/paginated` (`limit` ≤ 10,000, `offset`, `sort_column`) pages through a
  result, but each page re-runs the query (DuckDB). Fine for UIs, slow for bulk.
- `GET /export/arrow?type=table&identifier=c.n.t&limit=…` returns a table as an Arrow IPC file
  (≤ 1M rows; needs the `arrow_export_enabled` flag; rate-limited like a query). For bulk reads, use the Arrow Flight endpoint
  (`catalyst-flight…:8816`, DataFusion), which streams record batches. Not benchmarked here.
- Better still, materialise the training set as a table (chunked CTAS) and read its Parquet
  files, or use the Feature Store datasets (`docs/feature-store.md`).

## Time travel

Not available in SQL on either engine (`FOR SYSTEM_TIME AS OF` and `AT (VERSION => …)` fail).
Use `GET /tables/{catalog.ns}/{table}/data?snapshot_id=…` or `?as_of=…`, and list snapshots
with `/snapshots`. `replace`-mode CTAS erases this history.
