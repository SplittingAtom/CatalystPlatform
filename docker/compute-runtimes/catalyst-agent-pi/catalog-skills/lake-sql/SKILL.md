---
name: Lake SQL
description: Write correct, fast and safe SQL for the Catalyst lake on its two engines, DuckDB and DataFusion (rust-flight). Use whenever you write, fix or speed up SQL for query_sql_readonly, query_sql, query_sql_datafusion, POST /query/sql or /query/ctas, or the Query tab. Covers which engine runs your query and when to pick each one, the DuckDB pushdown rules (literal formats, WHERE shapes, joins), DataFusion rules (no CTEs, no functions on filter columns), portable SQL, limits, writes, and how to read errors (500 "Failed to load table", 400 "Tables must be referenced", 502, 429). Rules are benchmarked on the live lake; breaking them costs 10–140× in speed or an error.
metadata:
  catalyst:
    default_enabled: true
---
# Lake SQL

The lake has **two SQL engines** and the platform picks one for you by table size. SQL that
is fast on one can fail on the other. This skill tells you which engine will run your query,
when to choose each one, and how to write SQL each engine executes well. Every rule was
measured on the live lake (2026-12-11; evidence in `resources/evidence.md`).

| Engine | What it is | Strong at | Weak at |
|---|---|---|---|
| **DuckDB** (duckdb-query pods) | PyIceberg reads each table into Arrow, then DuckDB runs the SQL | small tables, rich SQL dialect (CTEs, JSON, `strftime`, `SUMMARIZE`), writes (`/query/ctas`) | big tables unless the WHERE is pushdown-shaped; any join/subquery on a big table (loads everything, can OOM) |
| **DataFusion** (rust-flight) | Rust engine reading Iceberg directly, real planner pushdown | big tables, multi-partition scans, joins, star schemas | CTEs (refused today), DuckDB-only functions, unsigned columns |

## Step 1: Discover, then size the table

Discovery doesn't work through SQL on either engine (`SHOW TABLES`, `information_schema` are
empty or refused). Use the tools:

1. `list_namespaces` / `list_tables`, then `describe_table` for columns and types. Columns are
   **snake_case** as ingested; confirm them, because a wrong name gives a generic error.
2. **Size:** `SELECT COUNT(*) FROM catalog.namespace.table`, exactly that shape (answered from
   metadata in ~0.1 s on any size). REST: `GET /tables/{catalog.ns}/{table}/snapshots`, where the
   last `summary` has `total-records`, `total-data-files` and `total-files-size`.
3. **Partition column:** `GET /tables/{catalog.ns}/{table}/partitions`. Filtering on it is the
   single biggest speed lever on both engines.
4. **Prefer gold.** If a namespace without a `_raw`/`_cleaned` suffix has a rollup of what you
   need, read that. A gold rollup answered a trend in 0.8 s against 31 s from bronze.

Always write the **three-part name** `catalog.namespace.table`.

## Step 2: Know which engine runs it, and choose

### What happens by default

| You call | Engine |
|---|---|
| MCP `query_sql_readonly`, `query_sql`; REST `/query/sql` without `engine` | **auto**: DataFusion if the referenced tables total **≥ 10M rows or ≥ 64 MiB**, else DuckDB |
| MCP `query_sql_datafusion`; REST `/query/sql` `"engine": "datafusion"` | DataFusion (MCP `max_rows` default 1,000, maximum 10,000) |
| REST `/query/sql` `"engine": "duckdb"` | DuckDB (the only way to force it) |
| `/query/ctas` | always DuckDB |

The response says what ran: `"engine": "datafusion", "routed_reason": "auto:size"`. When an
auto-routed DataFusion query fails and the tables total ≤ 512 MiB, it is retried on DuckDB. That
fallback hides DataFusion-only errors behind a slower DuckDB run.

### When to use which

| Situation | Use | Why (measured) |
|---|---|---|
| Table < 10M rows, simple query | **auto** (DuckDB) | Both answer in 0.1–0.4 s |
| Any table ≥ 10M rows | **DataFusion** (auto does it) | DuckDB scans files one at a time; without perfect pushdown a month of a 201M-row table took 74 s, DataFusion 1 s |
| Range over many partitions (months, days) | **DataFusion** | 12 months: 2.7 s vs 15.5 s on DuckDB |
| Any join where one side is > ~1M rows | **DataFusion** | DuckDB loads every joined table whole; a big one OOM-kills the pod (502) |
| Join with filters on dimensions (star schema) | **DataFusion** | DuckDB fails any WHERE in a join (500); DataFusion runs TPC-DS sf10 (28.8M rows) in 6.5 s |
| `EXISTS` / `IN (SELECT …)` against a big table | **DataFusion** | On DuckDB this materialized 201M rows and killed the pod |
| You need CTEs, JSON functions, `strftime`, `date_diff`, `SUMMARIZE`, `USING SAMPLE`, `approx_quantile` on a small/medium table | **DuckDB** (REST `"engine": "duckdb"`, or rely on auto for small tables) | DataFusion refuses or lacks them |
| Table written with unsigned integer columns (e.g. `nyc.tlc.*` gold today) | **DuckDB** | DataFusion fails with *UInt64 is not supported* |
| Writing a table (CTAS) | DuckDB (fixed) | Write the source SELECT by the DuckDB rules |
| Unsure | **Portable SQL** + auto | Works on whichever engine runs it |

**Default habit:** write portable SQL (Step 3). Pin DataFusion for joins and big tables; pin
DuckDB only for a feature DataFusion lacks, and only on tables small enough for DuckDB.

## Step 3: Rules for both engines (portable SQL)

1. **Filter on the partition column with a plain string literal**: `source_month = '2025-06-01'`.
   Timestamp columns: `'2025-06-15T00:00:00'` with the **T**. No `DATE`/`TIMESTAMP` keywords, and
   never wrap the filtered column in a function (`date_trunc(col) = …`, `CAST(col …)`): 30 s vs
   1.2 s on DataFusion, 74 s vs 2.3 s on DuckDB.
2. **Name your columns.** `SELECT *` doubled top-N time. Count a non-null column (`count(id)`),
   not `count(*)`, whenever there is a WHERE (0.23 s vs 2.4 s). The bare
   `SELECT COUNT(*) FROM t` is the exception (metadata).
3. **No CTEs**: use derived tables, `FROM (SELECT …) AS x`. CTEs fail on DataFusion (CAT-320),
   and auto may send your query there. (The `query_sql_datafusion` tool description says `WITH`
   is fine; it isn't, as of 2026-12-11.)
4. **Aggregate on the server, then join small dimensions** to the aggregated derived table.
5. **Conditional aggregates:** `sum(CASE WHEN cond THEN 1 ELSE 0 END)`, not
   `count(*) FILTER (WHERE …)` (FILTER kills DuckDB pushdown: 74 s vs 1.7 s).
6. **"Top/latest per group":** `QUALIFY row_number() OVER (PARTITION BY k ORDER BY v DESC) = 1`
   (both engines). Never wrap the window in a subquery with `WHERE rn = 1` (500 on DuckDB).
   For exact duplicates use `DISTINCT` (6× faster than `row_number`).
7. **Exact over approximate:** `count(DISTINCT x)`, `median(x)`,
   `percentile_cont(p) WITHIN GROUP (ORDER BY x)` run on both and were as fast or faster than the
   approximate functions, whose names differ per engine.
8. **Ratios:** `CAST(a AS DOUBLE) / b`. Integer `7 / 2` is 3.5 on DuckDB and **3** on DataFusion.
9. **Alias every expression.** Unaliased DataFusion aggregates are named `sum(c_n_t.col)`. Read
   column order from the response's `schema` array, not from `data` key order.
10. **`ORDER BY … LIMIT`** on anything you will read yourself (≤ 1000 rows). `LIMIT` doesn't
   make a full-table sort cheap; bound it with a partition filter.
11. **Sampling:** `WHERE random() < 0.1`. `TABLESAMPLE` is silently ignored on DataFusion.

Portable vs engine-only constructs: `resources/dialect.md`.

## Step 4a: Writing SQL for DuckDB

Applies to small tables under auto, to `"engine": "duckdb"`, and to every `/query/ctas` source.

**How it reads.** Only tables named in the SQL are loaded. The platform derives three things
from your SQL **text** before DuckDB runs:
- **Columns:** only column names that appear in the SQL are read. `SELECT *` or a leading
  `SELECT COUNT(*)` reads all of them.
- **Streaming:** a table is streamed with bounded memory only if the query references
  **exactly one table, once**. Joins, self-joins, a CTE read twice, a UNION of the same table, or a
  subquery against another table load **every table fully into memory** (768 MB DuckDB limit,
  4 GiB pod, shared by other users).
- **Pushdown:** the text from the **first `WHERE`** up to the next `GROUP BY` / `ORDER BY` /
  `LIMIT` / `HAVING` / `UNION` / `WINDOW` (or the end of the query) becomes an Iceberg filter,
  **all or nothing**, applied to **every** table in the query.

**Pushdown-shaped WHERE (the first one in the text):**
- Every conjunct is `column OP literal`: `=`, `<>`, `<`, `<=`, `>`, `>=`, `IN (…)`,
  `BETWEEN … AND …`, `IS [NOT] NULL`, combined with `AND`/`OR`/`NOT`.
- The column is **unqualified and lower-case**: `source_month`, not `t.source_month` (500) or
  `SOURCE_MONTH` (500).
- The literal matches the column type:

  | Column type | Write | Fails (500) | Silently not pushed |
  |---|---|---|---|
  | date | `'2025-06-15'` | `'2025-06-15T00:00:00'` | `DATE '2025-06-15'` |
  | timestamp | `'2025-06-15T00:00:00'` | `'2025-06-15'`, `'2025-06-15 00:00:00'` | `TIMESTAMP '…'` |
  | timestamptz | `'2025-06-15T00:00:00+00:00'` | no offset | `TIMESTAMPTZ '…'` |
  | decimal(p,s) | the column's scale (`1000.00`) or an integer | `1000.5` on scale 2 | — |
  | string / int / double | `'x'`, `5`, `2.5` | — | — |

- Nothing else in that WHERE: no `::`/`CAST`, functions, arithmetic, column-vs-column
  comparisons, `LIKE`, subqueries or comments. Any one of them drops pushdown for the whole
  clause, which means a full scan.
- **Inside parentheses** (a derived table, `SUMMARIZE (…)`), end the WHERE with
  `GROUP BY`, `ORDER BY` or `LIMIT 2000000000` before the `)`. Otherwise the capture runs past
  the `)` and pushdown is lost: 77 s vs 0.7 s for a derived table, 77 s vs 2.6 s for `SUMMARIZE`.

**When you need a non-pushable condition** (e.g. `dropoff > pickup`, `lower(x) = …`):
- Put it inside the aggregate: `sum(CASE WHEN dropoff > pickup THEN 1 ELSE 0 END)` (0.4 s), or
- Split it: a pushable inner WHERE ended by `LIMIT 2000000000`, the rest in the outer WHERE
  (70 s → 2.4 s). Without the `LIMIT` the outer WHERE is swallowed into the captured clause.

```sql
SELECT count(vendor_id) AS valid_trips
FROM (SELECT vendor_id, pickup_datetime, dropoff_datetime
      FROM nyc.tlc_raw.yellow_trips
      WHERE source_month = '2025-06-01'
      LIMIT 2000000000) AS s
WHERE dropoff_datetime > pickup_datetime
```

**Joins on DuckDB:** write **no `WHERE` at all**. Put every filter in the `ON` clauses, and
only join tables that are small in full. Any WHERE in a multi-table query is bound to every
table, so it returns HTTP 500 "Failed to load table".

```sql
SELECT d.d_year, i.i_brand, sum(ss.ss_ext_sales_price) AS sales
FROM tpcds.sf1.store_sales ss
JOIN tpcds.sf1.date_dim d ON d.d_date_sk = ss.ss_sold_date_sk AND d.d_moy = 11
JOIN tpcds.sf1.item i     ON i.i_item_sk = ss.ss_item_sk     AND i.i_manufact_id = 128
GROUP BY d.d_year, i.i_brand ORDER BY sales DESC LIMIT 10
```

**DuckDB-only niceties** (fine on small tables or when pinned): CTEs, `strftime`,
`date_diff('minute', a, b)`, `json_extract_string` / `->>`, `SUMMARIZE (SELECT …)`,
`USING SAMPLE`, `approx_count_distinct`, `approx_quantile`, `count_if`, `arg_max`, `ANTI JOIN`,
`generate_series`.

**Other DuckDB facts.** Results over 1,000,000 rows are **silently truncated**, so always
aggregate or `LIMIT`. Files are cached per pod: the first run of a query can be 5–10× slower
than a repeat.

## Step 4b: Writing SQL for DataFusion

Applies to big tables under auto, `query_sql_datafusion`, and `"engine": "datafusion"`.

**How it reads.** The Iceberg scan gets real planner pushdown: projection, partition pruning,
file statistics and row-group pruning, with any literal style. Joins are planned properly, so
filters in `WHERE` are fine. 4 concurrent queries per pod (then a 10 s queue, then 429), 110 s
timeout, 3 GiB memory with spill.

**Rules:**
- **No CTEs** (`WITH x AS …`) and no table functions (`generate_series`, `range`): both give
  *"Tables must be referenced as catalog.namespace.table"*. Use derived tables.
- **Don't compute on the filtered column.** `WHERE date_trunc('month', ts) = …` took 30 s;
  `WHERE source_month = '…'` took 1.2 s. Grouping by a computed key costs too: `GROUP BY
  date_trunc('month', ts)` was 2× slower than `GROUP BY source_month`.
- **`LIMIT` doesn't prune files.** `ORDER BY x LIMIT 10` over 201M rows took 25 s. Add a
  partition filter.
- Joins: the classic form (fact `JOIN` dims, `WHERE` filters on the dims) is the best form.
  Adding redundant fact-key ranges didn't help on unpartitioned facts.
- Function names differ from DuckDB: `approx_distinct`, `approx_percentile_cont`,
  `to_char(ts, '%Y-%m')`, `regexp_like`, `first_value(x ORDER BY v)`. Prefer the portable forms
  in `resources/dialect.md`.
- `array_agg` and other nested results come back as the string `"<complex>"`; use `string_agg`.
- Integer division truncates (`7 / 2 = 3`); cast to `DOUBLE`.
- `TABLESAMPLE` is ignored (all rows returned).
- Tables with unsigned integer columns fail (*UInt64 is not supported* → "Query execution
  failed"); use DuckDB for those.
- Results: up to `max_rows` (MCP) or 1M (REST), with `"truncated": true` when cut.

## Step 5: Limits

| Limit | Value | What you see |
|---|---|---|
| Queries per user (all entry points, both engines) | 20/min, 200/hour | 429 + `Retry-After` |
| MCP concurrent query tools per principal | 4 | waits 15 s, then `too_many_concurrent_queries` |
| Timeout | DuckDB 120 s (keeps running server-side), DataFusion 110 s | timeout / 504 |
| Result rows | 1,000,000 | DuckDB truncates silently; DataFusion sets `truncated` |
| SQL length | 100 KB | 400 |
| Read-only path | one SELECT / WITH / UNION / DESCRIBE statement | 400 "Only SELECT queries are allowed" |

Run one query at a time, about one every 3 s. **Never resend a query that timed out or
OOMed**: reshape it, or move it to DataFusion.

## Step 6: Writes (`POST /query/ctas`)

`{sql, target_table: "c.ns.table", mode: create|append|replace, partition_by}` runs the SELECT
on **DuckDB** and writes an Iceberg table.

- **One call writes at most 1,000,000 rows.** Above that it returns 400 and writes nothing. Keep
  each call under ~900k rows, `create` then `append`. Aggregating CTAS is fine: the limit applies
  to output rows. A table written before the CAT-319 fix that holds exactly 1,000,000 rows was
  probably truncated.
- Write the source SELECT by the DuckDB pushdown rules, or every chunk rescans the whole
  source.
- Cast hashes and unsigned values to `BIGINT`. An unsigned column makes CTAS fail **after**
  creating an empty table.
- `replace` drops snapshot history and Feature Store pins. Ask the user first.
- Verify with the sum of `rows_written` and the snapshots endpoint, not with a `count(*)` right
  away: other pods can serve the old snapshot for more than 60 s.

Full bronze → silver → gold procedure (chunk planning, templates, reloads, dedupe, gold):
`resources/etl.md`.

## Step 7: When a query fails

The API often masks the engine error. Match the symptom:

| Symptom | Cause | Do this |
|---|---|---|
| 500 *"Failed to load table X"* in under 1 s (DuckDB) | a pushdown bind error: ts literal without `T`, `alias.col` or upper-case column in WHERE, decimal scale, any WHERE in a join, `WHERE rn = …` over a window | Fix the literal/column per Step 4a; move join filters into `ON`; use `QUALIFY`; or run on DataFusion |
| 400 *"Tables must be referenced as catalog.namespace.table"* | CTE or table function on DataFusion, or a 2-part name | Use a derived table / 3-part name, or force DuckDB on a small table |
| 500 *"Query execution failed"* (DataFusion) | DuckDB-only function, or an unsigned column | Use the portable form (`resources/dialect.md`), or DuckDB |
| 400 *"Catalog Error: Scalar Function … does not exist"* (DuckDB) | DataFusion-only function | Use the portable form |
| 60–80 s for a query on a big table (DuckDB) | pushdown lost: typed literal, FILTER-before-WHERE, function/cast/col-vs-col in the WHERE | Reshape per Step 4a, or use DataFusion |
| 502 *Bad Gateway* after 20–30 s (DuckDB) | the pod was **OOM-killed**: a big table in a join/subquery | Don't retry. Use DataFusion and tell the user a pod restarted. |
| 429 | rate limit | Wait for `Retry-After` |
| 403 | data policy denies the table | Stop and tell the user |
| A count right after a write is wrong / *"does not exist"* | read-after-write staleness | Wait ~60 s, or check `/snapshots` |
| 400 *"returns more than 1,000,000 rows"* | CTAS write limit; nothing was written | Re-split into smaller chunks |
| Generic *"check SQL syntax"* | wrong column name (snake_case), Shield policy on a missing column | `describe_table`; run `SELECT <cols> FROM t LIMIT 1` |

## Recipes (portable unless marked)

```sql
-- Exact row count (metadata fast path, this exact shape only)
SELECT COUNT(*) FROM nyc.tlc_raw.yellow_trips

-- KPI for one partition
SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue, avg(trip_distance) AS avg_mi
FROM nyc.tlc_raw.yellow_trips
WHERE source_month = '2025-06-01'

-- Finer window inside a partition (timestamp literals with T)
SELECT count(vendor_id) AS trips
FROM nyc.tlc_raw.yellow_trips
WHERE source_month = '2025-06-01'
  AND pickup_datetime >= '2025-06-10T00:00:00' AND pickup_datetime < '2025-06-17T00:00:00'

-- Trend: from gold when it exists
SELECT source_month, sum(trips) AS trips
FROM nyc.tlc.zone_monthly WHERE taxi_type = 'yellow'
GROUP BY source_month ORDER BY source_month

-- Top-N by a dimension: aggregate the fact in a derived table, then join (big fact → DataFusion)
SELECT z.borough, z.zone, f.trips
FROM (SELECT pu_location_id, count(vendor_id) AS trips
      FROM nyc.tlc_raw.yellow_trips WHERE source_month = '2025-06-01'
      GROUP BY pu_location_id) AS f
JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = f.pu_location_id
ORDER BY f.trips DESC LIMIT 10

-- Data-quality checks in one pass (col-vs-col rules inside CASE)
SELECT count(vendor_id) AS rows_,
       count(vendor_id) - count(passenger_count) AS null_passenger_count,
       sum(CASE WHEN dropoff_datetime <= pickup_datetime THEN 1 ELSE 0 END) AS bad_durations,
       min(pickup_datetime) AS first_pickup, max(pickup_datetime) AS last_pickup
FROM nyc.tlc_raw.yellow_trips WHERE source_month = '2025-06-01'

-- Latest row per key
SELECT player_id, year_id, team_id
FROM mlb.lahman.batting
QUALIFY row_number() OVER (PARTITION BY player_id ORDER BY year_id DESC, stint DESC) = 1
LIMIT 1000

-- Percentiles
SELECT median(fare_amount) AS p50,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY fare_amount) AS p95
FROM nyc.tlc_raw.yellow_trips WHERE source_month = '2025-06-01'

-- Profile a few columns (DuckDB only, small or partition-bounded)
SUMMARIZE (SELECT trip_distance, fare_amount FROM nyc.tlc_raw.yellow_trips
           WHERE source_month = '2025-06-01' LIMIT 2000000000)   -- LIMIT keeps pushdown
```

REST form:

```sh
curl -s -X POST "$CATALYST_API_URL/query/sql" \
  -H "X-API-Key: $CATALYST_API_KEY" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT COUNT(*) FROM mlb.lahman.batting", "read_only": true, "engine": "datafusion"}'
```

## Notes

- Data policies (Shield) apply on both engines for API keys: denied tables → 403; masked
  columns come back masked (report them as masked); row filters restrict what you see. Admin
  JWTs bypass Shield, so the same SQL can return different rows for other users.
- `catalyst.system.events` is tens of thousands of tiny files; use `query_event_log`, not SQL.
  Tables with many small files are slow on DuckDB (483 files: 25 s, compacted: 0.5 s). Suggest
  compaction (`resources/etl.md`).
- Time travel isn't available in SQL; use `GET /tables/{c.ns}/{t}/data?snapshot_id=…`.
- Test tables: `mlb.lahman.*` (small), `tpcds.sf1.*` / `tpcds.sf10.*` (star schema),
  `nyc.tlc_raw.yellow_trips` (201M rows, partition `source_month`), `nyc.tlc.*` (gold).
- To profile a whole table, use the **Table profiler** skill.
- Background and full benchmark tables: `docs/lake-sql/` in the platform repo.
