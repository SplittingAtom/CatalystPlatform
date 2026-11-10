---
name: Lake SQL
description: Write correct, fast and safe SQL against the Catalyst lake query service (DuckDB over Iceberg tables and views). Use whenever you are about to write, fix, or speed up a SELECT for query_sql_readonly, query_sql, POST /query/sql or the Query tab — including when a query errored, timed out, was rate-limited, or you need to pick tables and columns first. Covers table discovery, the DuckDB dialect, the engine's streaming/pruning/pushdown rules, limits, data policies, and error recovery.
metadata:
  catalyst:
    default_enabled: true
---
# Lake SQL

The Catalyst query service runs **DuckDB inside the Python API**. Each query gets a
fresh DuckDB connection; the Iceberg tables the SQL mentions are read from S3 through
PyIceberg into Arrow and registered under their `catalog.namespace.table` name; the
SQL then runs and the result comes back as columnar JSON. Nothing is cached between
queries and nothing you write persists (see "Writes").

Entry points, all running the same engine with the caller's permissions:

| Entry point | Use it for |
|---|---|
| MCP `query_sql_readonly` | **Default.** One SELECT, sandboxed. Harnesses can auto-approve it. |
| MCP `query_sql` | Only when a client needs non-SELECT syntax; same engine, no sandbox. |
| MCP `preview_table` / `describe_table` / `list_tables` / `list_namespaces` | Discovery (see Step 1). |
| MCP `query_event_log` | The platform event log. Use this, not SQL, for `catalyst.system.events`. |
| `POST /query/sql` `{"sql": "...", "read_only": true}` | REST, with `X-API-Key` or `Authorization: Bearer`. |
| `POST /query/sql/paginated` | Page through a result (`limit` ≤ 10000, `offset`, `sort_column`). |
| `POST /query/explain` `{"sql", "analyze"}` | DuckDB plan; `analyze: true` runs the query. |

## Step 1 — Discover before you write

**Discovery does not work through SQL.** Tables are registered per query, and only
when the SQL contains `FROM` or `JOIN`: `SHOW TABLES` and `information_schema` see
nothing, and `DESCRIBE catalog.namespace.table` or `SUMMARIZE catalog.namespace.table`
fail outright (write `DESCRIBE SELECT ... FROM t` / `SUMMARIZE (SELECT ... FROM t)`
instead). Use the tools:

1. `list_namespaces` → `catalog.namespace` plus tier (Bronze `_raw`, Silver `_cleaned`,
   Gold without suffix).
2. `list_tables` → every table; `describe_table(namespace="baseball.mlb", table="batting")`
   → columns and types. REST: `GET /tables/{catalog}/{namespace}/{table}/schema`.
3. `preview_table` (≤ 200 rows) to see real values before filtering on them.

Facts that save a failed query:

- **Column names are snake_case** as ingested (`player_id`, `year_id`), whatever the
  source called them. A wrong column name comes back as a generic "check SQL syntax"
  error, so confirm names from the schema, not from memory.
- Always write the **three-part identifier** `catalog.namespace.table`. Two-part and
  bare names are resolved by "first match wins" across the whole lake, and they
  disable the streaming path (below).
- Views are referenced exactly like tables (`catalog.namespace.view`) and are expanded
  into CTEs; the tables they read are loaded for you.
- Identifiers are case-insensitive; double-quote anything that is not
  `[a-z][a-z0-9_]*`.

## Step 2 — Size the table before scanning it

Row count is free: the exact statement `SELECT COUNT(*) FROM catalog.namespace.table`
(nothing else, no WHERE) is answered from Iceberg manifests in milliseconds without
reading data. Run it first. Everything below splits on **small (≤ 1M rows)** versus
**large**.

If the count is unavailable, probe: `SELECT count(*) AS n FROM (SELECT <one column> FROM t LIMIT 1000001)`.

## Step 3 — Write the query the engine likes

The engine does three things with your SQL text *before* DuckDB sees it. Write for
them.

**1. Column pruning.** Only the columns your SQL mentions are read from Parquet.
`SELECT *`, or a bare `count(*)` inside anything bigger than the fast path above,
reads **every column**. Name your columns; count a named column (`count(id)`).

**2. Streaming vs. materialization.** A table is *streamed* (bounded memory, works on
billions of rows) only when the query references **exactly one** table, by its
three-part name, **exactly once**. Anything else loads each table fully into memory
(DuckDB has 4 GB; the pod has 6 Gi, shared by everyone):

- a join, a self-join, a CTE read twice, `UNION` of the same table, a subquery
  against the same table again → full materialization of every table involved.
- So: **join only small tables.** To combine a large table with anything, aggregate
  the large table alone in one query, then join the small result in a second query
  (or in your own code).

**3. Predicate pushdown.** The text of any `WHERE` clause, wherever it sits, is handed
to the Iceberg scan as a row filter. On partition columns this skips files and is
great. On a large table and a non-partition column it makes the scan read file after
file hunting for matches, and a filtered sample of a 327M-row table has crashed the
shared service for every user. Rules:

- Small table: filter freely.
- Large table: **no `WHERE` anywhere in the query** unless it targets a partition
  column (ask `describe_table`, or check the table's partition spec in the UI).
  Instead bound the scan and filter afterwards with constructs that are *not* pushed
  down: `count(*) FILTER (WHERE ...)`, `HAVING`, `QUALIFY`, `ORDER BY ... LIMIT`, or
  a `CASE`.

  ```sql
  SELECT count(*) FILTER (WHERE fare_amount > 150) AS over_150, count(fare_amount) AS n
  FROM (SELECT fare_amount FROM nyc.taxi_integration.yellowcab LIMIT 100000)
  ```
- `LIKE`, subqueries, function calls or comments inside a WHERE cancel pushdown
  (falls back to a timestamp-only filter or none). That is fine on small tables and
  still a full scan on large ones.

**Always `LIMIT`.** The service refuses results over 1,000,000 rows with an explicit
400; for anything you will read yourself, keep `LIMIT ≤ 1000`. Aggregate on the
server rather than pulling rows.

### DuckDB dialect cheatsheet

| Need | Write |
|---|---|
| cast | `col::DOUBLE`, `CAST(col AS DATE)`, `TRY_CAST(s AS INTEGER)` (null, not error) |
| division | `a / b` is always DOUBLE; `a // b` is integer division |
| time buckets | `date_trunc('month', ts)`, `strftime(ts, '%Y-%m')`, `ts >= now() - INTERVAL 7 DAY` |
| top-N per group | `... QUALIFY row_number() OVER (PARTITION BY k ORDER BY v DESC) <= 3` |
| dedupe | `QUALIFY row_number() OVER (PARTITION BY id ORDER BY updated_at DESC) = 1` |
| conditional agg | `count(*) FILTER (WHERE x)`, `sum(v) FILTER (WHERE x)` |
| approximate | `approx_count_distinct(c)`, `approx_quantile(c, 0.5)`, `quantile_cont(c, [0.25, 0.5, 0.75])` |
| strings | `lower(s)`, `s ILIKE '%foo%'`, `regexp_matches(s, '^\d+$')`, `split_part(s, ',', 1)`, `s[1:3]` |
| nulls | `coalesce(a, b)`, `a IS DISTINCT FROM b`, `nullif(a, 0)` |
| JSON column (string) | `json_extract_string(data, '$.key')`, `data->>'key'` |
| structs / lists | `struct_col.field`, `list_col[1]`, `unnest(list_col)`, `list_aggregate(l, 'sum')` |
| profiles | `SUMMARIZE (SELECT c1, c2 FROM t LIMIT 100000)`, `DESCRIBE SELECT ...` |
| column shorthand | `SELECT * EXCLUDE (big_blob)`, `SELECT * REPLACE (round(x, 2) AS x)`, `GROUP BY ALL` |

Not available: time travel in SQL (`FOR SYSTEM_TIME AS OF`, `AT (VERSION => ...)`); use
`GET /tables/{catalog}/{ns}/{table}/data?snapshot_id=...` or `?as_of=...`. Reading
files or URLs (`read_csv`, `read_parquet`, `httpfs`) is blocked in read-only mode and
should never be relied on.

## Step 4 — Run it, within the limits

| Limit | Value | What you see |
|---|---|---|
| queries per user | 20 / minute, 200 / hour (all entry points share it) | 429 with `Retry-After` |
| concurrent query tools per principal (MCP) | 4 | waits up to 15 s, then `too_many_concurrent_queries` |
| query timeout | 120 s | timeout / `upstream_timeout`; **the query keeps running on the server** |
| result rows | 1,000,000 | 400 "exceeding the maximum ... Add a LIMIT clause" |
| MCP response | 16 MiB | `response_too_large` |
| SQL length | 100 KB | 400 |

Pace yourself: one query at a time, about one every 3 s. **Never resend a query that
timed out or OOMed**; shrink it (fewer columns, bounded subquery, approximate
aggregates, smaller LIMIT). Don't run profiles or sweeps in parallel.

### Reading the result

```json
{"schema": [{"name": "year_id", "type": "int64"}, {"name": "team", "type": "string"}],
 "data": {"year_id": [2020, 2021], "team": ["NYA", "BOS"]},
 "row_count": 2, "execution_time_ms": 412.3}
```

- Columnar: `data[col][i]` is row *i*. Types are Arrow names (`string`/`large_string`,
  `int64`, `double`, `bool`, `date32[day]`, `timestamp[us]`, `decimal128(p,s)`,
  `list<...>`). Timestamps and dates arrive as ISO strings, decimals as numbers.
- `NaN` and `±Inf` are returned as `null`.
- Unnamed expressions get DuckDB names like `count_star()`; alias them.

## Data policies (Shield)

When the `data_policies` flag is on, every referenced table is checked for the caller:

- **Denied** → 403 naming the table. Say so; don't work around it.
- **Column masks** are applied to the result after the query (`***`, hash, null, or
  partial). An aggregate over a masked column is computed on real values but a
  `GROUP BY` or `DISTINCT` on it shows masked keys. Report masked columns as masked,
  not as data.
- **Row filters** rewrite `FROM catalog.ns.table` into a filtered subquery. Two
  consequences: don't put an alias right after a row-filtered table (`FROM t AS x`
  breaks the rewrite; use unqualified column names instead), and the rewrite turns
  off column pruning for that table, so keep such queries small.
- Admin JWTs bypass Shield; API keys (`sk_live_`, `pk_live_`) don't. A query that
  works for an admin and fails for a key with a "check SQL syntax" error is usually
  a policy whose expression references a column the table no longer has. Tell the
  user; it's a policy fix, not a SQL fix.

## Writes

- `query_sql_readonly` / `read_only: true`: exactly one statement, and it must parse
  as a SELECT (`WITH ... SELECT`, `UNION`, `DESCRIBE`, `SHOW`, `SUMMARIZE` count).
  `SET`, `COPY`, `ATTACH`, DDL, DML, or a second statement → 400 before anything runs.
- The default path blocks `CREATE/INSERT/UPDATE/DELETE/DROP/ALTER/...` for non-admins
  by first keyword. Admins may run them, but they execute only in the per-query
  in-memory DuckDB and **never reach Iceberg**.
- To persist a result, use `POST /query/ctas` `{sql, target_table, mode: create|replace|append,
  partition_by}`. It is rate-limited like a query and writes a real Iceberg table.
  `replace` drops snapshot history and any Feature Store pins on the table; confirm
  with the user first.

## When a query fails

The API masks engine errors: almost everything comes back as
`Query execution failed. Check SQL syntax and table references.` Work the list, cheapest first:

1. **429?** Wait for `Retry-After`. **403?** Policy denial, stop. **500 "server
   error"?** A table failed to load (bad identifier that still matched a table, S3 or
   catalog trouble); retry once after a few seconds, then report.
2. **Identifier.** Is it three-part and does `describe_table` find it? Views: does the
   view itself run on its own?
3. **Column names.** Run `SELECT <your columns> FROM t LIMIT 1`. Add columns back one
   at a time if that fails.
4. **Syntax.** Shrink to the smallest statement that fails. Common DuckDB trips:
   `GROUP BY` must cover non-aggregated columns (or use `GROUP BY ALL`); `QUALIFY`
   needs a window function; integer `/` yields DOUBLE; string literals use single
   quotes, identifiers double quotes; `ORDER BY` inside a subquery is not guaranteed
   to survive to the outer query without a `LIMIT`.
5. **Resources.** Empty or non-JSON body at ~30 s to 120 s = timeout; "Failed to
   fetch" platform-wide right after a heavy query = the service was OOM-killed and is
   restarting (15 s to a few minutes). In both cases your query was too big: apply
   Step 3, don't retry as-is, and tell the user what happened.
6. **Still stuck?** `POST /query/explain` on a trimmed version shows whether DuckDB
   can plan it. Then ask the user, quoting the exact SQL and the status code.

## Recipes

```sql
-- Exact row count (manifest fast path: this exact shape only)
SELECT COUNT(*) FROM mlb.lahman.batting

-- Look at a few rows, cheaply (named columns, not *)
SELECT player_id, year_id, team_id, h, ab FROM mlb.lahman.batting LIMIT 20

-- Group / aggregate (small table)
SELECT year_id, count(player_id) AS players, sum(h)::DOUBLE / sum(ab) AS avg
FROM mlb.lahman.batting
WHERE ab > 0
GROUP BY ALL ORDER BY year_id DESC LIMIT 50

-- Monthly trend on a large table: bounded sample, no WHERE, filter via FILTER/HAVING
SELECT date_trunc('month', tpep_pickup_datetime) AS month,
       count(fare_amount) AS trips,
       avg(fare_amount) FILTER (WHERE fare_amount BETWEEN 0 AND 500) AS avg_fare
FROM (SELECT tpep_pickup_datetime, fare_amount
      FROM nyc.taxi_integration.yellowcab LIMIT 200000)
GROUP BY 1 HAVING count(fare_amount) > 100 ORDER BY 1

-- Latest row per key
SELECT * EXCLUDE (rn) FROM (
  SELECT customer_id, status, updated_at,
         row_number() OVER (PARTITION BY customer_id ORDER BY updated_at DESC) AS rn
  FROM crm.silver.accounts
) WHERE rn = 1 LIMIT 1000

-- Join two SMALL tables (each loads fully into memory)
SELECT b.year_id, p.name_first || ' ' || p.name_last AS player, b.hr
FROM mlb.lahman.batting AS b
JOIN mlb.lahman.people AS p ON p.player_id = b.player_id
WHERE b.year_id = 2019
ORDER BY b.hr DESC LIMIT 25

-- Distribution of one column
SELECT quantile_cont(fare_amount, [0.01, 0.25, 0.5, 0.75, 0.99]) AS q,
       approx_count_distinct(fare_amount) AS nd
FROM (SELECT fare_amount FROM nyc.taxi_integration.yellowcab LIMIT 200000)

-- Quick profile of a few columns
SUMMARIZE (SELECT h, ab, hr FROM mlb.lahman.batting)
```

REST form of any of these:

```sh
curl -s -X POST "$CATALYST_API_URL/query/sql" \
  -H "X-API-Key: $CATALYST_API_KEY" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT COUNT(*) FROM mlb.lahman.batting", "read_only": true}'
```

## Notes

- To profile a whole table, use the **Table profiler** skill instead of hand-writing
  SUMMARIZE queries; it encodes the same rules and paces the rate limit.
- `catalyst.system.events` is the durable event log: tens of thousands of tiny files,
  so ad-hoc SQL on it times out. Use `query_event_log(where=...)`, which also dedupes
  on `entry_id`.
- Results reflect *your* access. If the user will run the same SQL under another
  account, say that masks, row filters and denials may differ.
- Good small tables for trying things: `mlb.lahman.*` (the `batting` table is 128k
  rows). Known large ones: `nyc.taxi_integration.yellowcab` (327M),
  `bench.bench_tpch.lineitem` (60M). Treat anything in a `*_raw` namespace as
  possibly large until counted.
