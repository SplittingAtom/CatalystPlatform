# How the two query engines execute SQL

The rules in this folder follow from how each engine reads Iceberg. This page covers the facts
that affect how you write SQL. It is verified against code at `main` and the live cluster
on 2026-12-11.

## Entry points

| Entry point | Engine |
|---|---|
| `POST /query/sql` `{"sql", "read_only": true, "engine"?}` | `engine`: `duckdb`, `datafusion` or `auto`. If omitted: `auto` while the `query_auto_routing` flag is on (it is, live). |
| MCP `query_sql_readonly` / `query_sql` | Same as `/query/sql` |
| MCP `query_sql_datafusion`, rust-flight `POST /query` | DataFusion |
| `POST /query/ctas` | **Always DuckDB** (not routed) |
| `POST /query/explain` | DuckDB plan (`EXPLAIN` via `/query/sql` is refused by the read-only guard) |

Responses tell you what ran: `"engine": "datafusion", "routed_reason": "auto:size"`.

## Routing (`api/query_routing.py`)

- An explicit `engine` always wins.
- `auto` sums the current-snapshot `total-records` and `total-files-size` of every
  `catalog.namespace.table` the SQL references. **≥ 10,000,000 rows or ≥ 64 MiB → DataFusion**,
  otherwise DuckDB. If the size is unknown (bad name, no tables) the query goes to DuckDB.
- When an auto-routed DataFusion query fails (anything other than 401/403/429) it is retried on
  DuckDB, but only if the tables total ≤ 512 MiB. This hides DataFusion-only failures (CTEs,
  unsigned columns) on mid-size tables and turns them into slow DuckDB queries.
- Size is the only input. The router does not look at SQL features, so a query that only one
  engine supports needs an explicit `engine`.

## DuckDB engine (`duckdb-query` pods)

**Execution model.** For each query, every referenced table is read through PyIceberg into Arrow
and registered in a fresh DuckDB connection, and then DuckDB runs the SQL. Live sizing: 3–8 pods
(HPA), each with 2 CPUs, a 4 GiB pod limit, `memory_limit` 768 MB and 2 threads. Each pod keeps a
768 MiB LRU of immutable Iceberg files (files ≤ 64 MiB), so a repeat query on the same pod is
often 5–10× faster (17 s cold → 2–3 s warm in our runs). Pods don't share the cache.

Before DuckDB sees your SQL, the platform derives three things from its **text**:

1. **Column pruning.** Only the columns whose names appear in the SQL are read. `SELECT *` anywhere,
   or a query starting with `SELECT COUNT(*)`, disables pruning and reads every column.
2. **Streaming vs. materialization.** A table is streamed one data file at a time (bounded memory,
   but sequential and roughly 1 s per 40 MB file) only when the query references **exactly one
   table, exactly once, by its three-part name**. Joins, self-joins, a CTE read twice or a UNION
   of the same table materialize every table fully in memory.
3. **Predicate pushdown.** This is the rule set that matters most:
   - The engine takes the text from the **first** `WHERE` up to the next `GROUP BY`,
     `ORDER BY`, `LIMIT`, `HAVING`, `UNION`, `EXCEPT`, `INTERSECT`, `WINDOW` or the end of the
     string. Parentheses are ignored.
   - It rejects the clause if it contains `SELECT`, `LIKE`, `;` or a comment.
   - Otherwise the clause goes to PyIceberg's expression parser as a `row_filter`, which prunes
     partitions, files and row groups. It is all-or-nothing: one unparseable conjunct and nothing
     is pushed.
   - If parsing fails, a fallback regex pushes only `col OP 'YYYY-MM-DD[ HH:MM:SS]'` comparisons
     on columns whose names contain `date`, `time`, `_at` or `_on`.
   - The same clause is applied to **every** table in the query.
   - A subquery anywhere in the WHERE (`IN (SELECT …)`, `EXISTS`) disables pushdown, and it also
     adds a second table reference, which means full materialization. On a big table that
     OOM-kills the pod (measured: an orphan check on the 201M-row table → 502).
   - Parsing is checked when the query is planned, but **binding to the table schema happens at
     load**, and a bind error is an **HTTP 500 "Failed to load table"** (CAT-321).

Pushdown outcomes, measured live:

| WHERE shape | Outcome |
|---|---|
| `col = 'x'`, `col IN (…)`, `BETWEEN`, `<>`, `IS NULL`, numeric comparisons | pushed |
| date column `= '2025-06-15'` | pushed |
| timestamp column `>= '2025-06-15T00:00:00'` | pushed (0.4 s for a day of 201M rows) |
| timestamptz column | needs an offset: `'2025-06-15T00:00:00+00:00'` |
| `DATE '…'`, `TIMESTAMP '…'` typed literals | not pushed: full scan, 74–77 s |
| any `::`/`CAST`, function, arithmetic, column-vs-column conjunct | whole clause not pushed |
| `count(x) FILTER (WHERE …)` before the main `WHERE` | captured first, not pushed (74 s) |
| inner `WHERE` followed by an outer `WHERE` with no clause keyword between | not pushed (70 s) |
| WHERE inside a derived table / `SUMMARIZE (…)` that runs straight into `)` | not pushed (77 s); add `LIMIT 2000000000` before `)` (0.7 s) |
| timestamp column `>= '2025-06-15'` or `'2025-06-15 00:00:00'` | **HTTP 500** |
| alias-qualified `t.col = …` | **HTTP 500** |
| upper-case column name in the WHERE | **HTTP 500** |
| decimal(7,2) `> 1000.5` (scale mismatch) | **HTTP 500** (`> 1000.00` or `> 1000` works) |
| any WHERE in a join (bound against a table lacking the column) | **HTTP 500** |
| outer `WHERE rn = 1` over a window subquery | **HTTP 500** (use `QUALIFY`) |

Other DuckDB facts:
- The exact shape `SELECT COUNT(*) FROM c.n.t` is answered from manifests (~100 ms on any size).
- Results are capped at 1,000,000 rows **by truncation**. The response doesn't say so; ask for less.
- Each request has a fresh connection, so nothing persists between queries. DDL/DML from admins
  runs in memory and never reaches Iceberg.

## DataFusion engine (`flight-rust` pods)

**Execution model.** iceberg-rust table providers inside a shared DataFusion `SessionContext`. Live
sizing: 3–6 pods, 2 CPUs, a 5 GiB pod limit, a 3 GiB fair-spill memory pool, at most 4 concurrent
queries per pod (16 queued, 10 s queue timeout, then 429), and a 110 s query timeout. A 1 GiB
per-pod LRU caches Iceberg file byte ranges; requests are balanced per query, so warm hits depend
on which pod you land on.

- **Real planner pushdown.** Projection and filters are pushed into the Iceberg scan: partition
  pruning, file/manifest statistics and row-group pruning. Literal formats don't matter here
  (`DATE '…'` and `'…'` both run in about 1 s). **Expressions on the column do**: filtering
  `date_trunc('month', ts) = …` took 30 s against 1 s for the partition-column equality.
- `LIMIT` only stops the stream early. It doesn't prune files, so `ORDER BY x LIMIT 10` over the
  full history still reads it all (25 s).
- Each table is scanned as a single stream before repartitioning. Wide multi-partition scans are
  still about 6× faster than DuckDB (12 months: 2.6 s vs 15 s).
- The `count(*)` metadata fast path covers only the exact `SELECT count(*) FROM c.n.t`, and
  only while the table has no delete files (merge-on-read deletes from Spark, Trino or Flink). Any other
  count is a scan.
- Tables must be referenced as `catalog.namespace.table`. Session names (`c_n_t`),
  `information_schema`, table functions and, currently, **every CTE** are refused with *"Tables
  must be referenced as catalog.namespace.table"* (CAT-320).
- Results are built in memory and returned as JSON with `truncated: true` past the row cap
  (default 1M). Nested types (lists, structs) come back as the string `"<complex>"`.
- Parquet `UInt64` columns fail with *"UInt64 is not supported"*, which surfaces as `Query
  execution failed`. Today that affects every `nyc.tlc.*` gold table (CAT-322).
- Freshness: about 30 s (API catalog cache) plus 10 s (flight table refresh) after a write.

## Limits that apply to both

| Limit | Value | What you see |
|---|---|---|
| Queries per user | 20/min, 200/hour (shared by every entry point; overrides per platform user id) | 429 + `Retry-After` |
| Timeout | DuckDB 120 s; DataFusion 110 s | 504/timeout. The DuckDB query keeps running server-side. |
| Result rows | 1,000,000 | DuckDB: silent truncation. DataFusion: `truncated: true`. |
| SQL length | 100 KB | 400 |
| Read-only guard | one statement; SELECT/WITH/DESCRIBE/SUMMARIZE/SHOW | 400 *"Only SELECT queries are allowed"* |
| `PIVOT` | needs an explicit `IN (…)` list | 400 |

## Failure signatures

| You see | Likely cause | Fix |
|---|---|---|
| DuckDB 500 *"Failed to load table X"* in < 1 s | a pushdown bind error: ts literal without `T`, `alias.col`, upper-case column, decimal scale, WHERE in a join, outer WHERE on a window column | Use the literal rules above; move join filters into `ON`; use `QUALIFY` |
| 400 *"Tables must be referenced as catalog.namespace.table"* | a CTE or table function on DataFusion, or a 2-part name | Use an inline subquery, use the 3-part name, or pin `engine: "duckdb"` |
| 500 *"Query execution failed"* on DataFusion | a DuckDB-only function (see [dialect.md](dialect.md)), or a UInt64 column | Use the portable form, or pin DuckDB |
| A query on a big table takes 60–80 s on DuckDB | pushdown lost: a typed literal, FILTER-before-WHERE, a function or cast in the WHERE | Reshape the WHERE (rule 4) or use DataFusion |
| A count right after a write is wrong | read-after-write staleness | Wait ≥ 60 s, or check the snapshots endpoint |
| 400 *"returns more than 1,000,000 rows"* from CTAS | the write limit (CAT-319); nothing was written | Chunk the CTAS |
| 502 *Bad Gateway* after 20–30 s on DuckDB | the duckdb-query pod was **OOM-killed**: a multi-table or subquery-in-WHERE query on a big table (everything materialized) | Don't retry. Run it on DataFusion. Tell the user a pod restarted. |
| 429 | rate limit | Wait for `Retry-After`; don't parallelise |
| 400 *"Catalog Error: … does not exist"* right after a CTAS | another pod hasn't seen the new table yet | Retry after 30–60 s |
