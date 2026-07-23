# Cycle 0 — TPC-H SF10 ingest + first-touch findings

Loaded via the platform's own ingestion API (`POST /ingest/{cat.ns}/{table}/parquet`,
chunked 5M rows, decimal128→double normalized). Loader: `scripts/bench-lake/load_tpch.py`.
Manifest: `tpch-load-manifest.json`. Raw log: `tpch-load.log`.

## Dataset loaded — `bench.bench_tpch.*` (verified)
| table | rows | load time | parity (duckdb vs datafusion) |
|---|---|---|---|
| region | 5 | 1s | ✓ |
| nation | 25 | 1s | ✓ |
| supplier | 100,000 | 2s | ✓ |
| customer | 1,500,000 | 12s | ✓ |
| part | 2,000,000 | 20s | ✓ |
| partsupp | 8,000,000 | 42s | ✓ |
| orders | 15,000,000 | 74s | ✓ |
| lineitem | 59,986,052 | 334s | count OK (loader); full-scan query OOMs — see below |

All 8 row counts exact vs generator. 7/8 count-parity confirmed live on both engines;
lineitem row count confirmed exact by loader append total (59,986,052).

Layout note: chunked append created multiple Iceberg data files per large table
(lineitem ≈ 12 files, orders 3, partsupp 2). Small-files / compaction is a
deliberate Cycle-1+ lever (matches Workstream E small-files stress).

## FINDING C0-F1 (CRITICAL) — API pod OOMKilled by large-table queries
- `SELECT count(*) FROM bench.bench_tpch.lineitem` (60M rows) via DuckDB
  (`POST /query/sql`) drives the **api** pod past its **6Gi** memory limit →
  **OOMKilled (exit 137)**, 4 restarts observed. Traefik then returns
  `503 no available server`.
- Cascade: while api is down/restarting, **DataFusion** (`POST catalyst-flight/query`)
  returns `500 "Query execution failed"` for any table not already cached in the
  rust process — because rust-flight resolves table metadata + S3 creds through the
  Python API's Iceberg REST catalog. So an api OOM takes BOTH engines down.
- Also observed during INGEST: repeated 503s on lineitem chunk 5 (api liveness
  failures under the whole-file-into-memory parquet read, ingestion.py:407).
- api pod resources: limits cpu=2 memory=6Gi, requests cpu=500m memory=2Gi.
- Mechanism (confirmed via core/query.py, `_setup_duckdb_with_tables`): DuckDB path
  does `scan.to_arrow()` (query.py:799) → full table into pod Arrow memory → then
  `con.register` + `CREATE TABLE ... AS SELECT *` (query.py:803-807) = a SECOND full
  copy inside DuckDB. Two full copies of the referenced table per query.
- CONFIRMED trigger (pinned live, api healthy at start each time):
  - `SELECT count(*) FROM bench.bench_tpch.lineitem`  → **HTTP 200, 538ms**,
    returns 59,986,052 (metadata fast-path, zero rows read). GOOD.
  - `SELECT count(*) AS n FROM bench.bench_tpch.lineitem` → **HTTP 502 after 24.7s**,
    api pod OOMKilled. The **column alias `AS n` defeats the fast-path detection**
    (`_try_count_star_fast_path`, query.py:606-653), falling through to the 60M-row
    double-materialization. A 0.5s metadata query becomes a pod-killing full scan
    purely because of an output alias — high-value, low-risk Cycle-1 fix (widen
    fast-path detection to tolerate aliases / simple projections over count(*)).
- Column pruning + predicate pushdown exist (query.py:741-796) but `count(*)`
  disables pruning (:247-248 → all columns); any WHERE/JOIN/GROUP-BY on lineitem
  falls to full materialization → OOM regardless.
- Implication for baseline: engine_suite must run each engine in a SEPARATE pass
  (DataFusion first while api healthy; DuckDB second, accepting OOM/503 as recorded
  results) so a DuckDB OOM does not corrupt DataFusion measurements via cascade.
  This is the headline Cycle-1 target (relates to parked CAT-92 DuckDB double-copy,
  CAT-84 DuckDB mem/threads — do NOT promote; file our own perf ticket).
