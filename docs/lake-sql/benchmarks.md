# Benchmarks: method, data and how to re-run

## Method

- **Harness:** `scripts/bench-lake/sql-practices/bench.py`. It posts each case to `/query/sql`
  with an explicit `engine` (or to `/query/ctas`), records wall time, engine time, row count,
  routed engine and error to JSONL, and `bench.py report` prints a table. The median drops the
  first (cold) repetition when there are ≥ 3 successful runs.
- **Cases:** `cases_*.py`, one file per round, kept so the iterations stay reproducible:

  | Round | File | Question |
  |---|---|---|
  | BI 1 | `cases_bi1.py` | Time-filter shapes, trends, joins, distinct/percentiles, top-N (stopped early once the typed-literal finding was clear) |
  | Pushdown | `cases_push.py` | Exactly which WHERE shapes DuckDB pushes, full-scans, or fails on |
  | ETL 1–3 | `cases_etl1.py` … `cases_etl3.py` | CTAS cap, read-vs-write cost, partitioned writes, chunked month load, gold builds |
  | Joins | `cases_join.py` | DuckDB WHERE-in-join, filters in ON, star joins sf1/sf10, dedupe, small files |
  | Dialect | `cases_dialect.py` | ~80 constructs on both engines |
  | Reload | `cases_reload.py` | Partition delete + re-append, read-after-write |
  | BI 2 | `cases_bi2.py` | BI 1 remainder with the corrected forms; small-table engine choice |
  | Types | `cases_types.py`, `cases_gold_df.py` | Unsigned columns; why gold tables fail on DataFusion |
  | Docs | `cases_docverify.py` | Every SQL example in these docs, run verbatim |
  | Skill | `cases_skill.py`, `cases_skill2.py` | Every recipe in the `lake-sql` skill, run verbatim; parenthesised-WHERE trap |

- **Principal:** `claude@splittingatom.com` (role `user`, so Shield applies as it does to agents).
  It is the only principal with a query rate-limit override; any other account is held to
  20 queries/min.
- **Environment (2026-12-11):** api/duckdb-query `f59dc1a2` (3 pods, DuckDB 768 MB, 2 threads);
  flight-rust `ae30c21d` (3 pods, 3 GiB pool); MinIO on one host. The run was sequential, one
  query at a time, with other tenants' light background load.
- **Caveats:** per-pod file caches make the first hit on each pod slow (up to ~17 s for a cold
  bronze day on DuckDB) and later hits fast, so look at medians *and* minimums. Single-run (n=1)
  rows prove behaviour (works / fails / full scan), not precise latency.

## Datasets

| Table | Rows | Layout | Used for |
|---|---|---|---|
| `nyc.tlc_raw.yellow_trips` | 201,438,045 | 81 files, identity partition `source_month` (57 months) | big fact: BI and ETL source |
| `nyc.tlc_raw.taxi_zones` | 265 | 1 file | dimension |
| `nyc.tlc.*` (gold) | 3k–100k | 1 file each, UInt64 counts | gold reads |
| `tpcds.sf1.*`, `tpcds.sf10.*` | store_sales 2.88M / 28.8M | unpartitioned | star joins |
| `mlb.lahman.batting`, `people` | 128k, 21k | 1 file | small tables, dialect |
| `home.assistant.states` | 354,522 | **483 files** | small-file effect |
| `sqlbench.*` (created by these runs) | up to 4.05M | day-partitioned silver, gold | ETL outputs |

## Before and after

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

## Results

Every table below is generated by `bench.py report` and lives in
`scripts/bench-lake/sql-practices/results/<round>.md`, next to the raw `<round>.jsonl`. The
headline numbers are quoted in the topic pages:

- [bi-queries.md](bi-queries.md): from `bi1`, `bi2`, `join`
- [etl-medallion.md](etl-medallion.md): from `etl1`–`etl3`, `reload`, `join` (dedupe), `types`
- [engines.md](engines.md): pushdown table from `push`
- [dialect.md](dialect.md): from `dialect`
- [other-patterns.md](other-patterns.md): from `join` (small files), `docverify`

### How the rules evolved (iteration log)

1. **Baseline:** a one-month KPI on DuckDB took 74 s while DataFusion took 1 s. Hypothesis: the
   `DATE '…'` literal defeats pushdown. Confirmed: a plain string literal took 2.3 s.
2. Offline parse/bind tests against PyIceberg mapped the literal grammar: typed literals, casts
   and functions are not parsed; a timestamp without `T` and a decimal at the wrong scale fail to
   bind. The live run confirmed every row, and showed that bind failures are HTTP 500s.
3. **ETL 1:** a month-sized CTAS wrote exactly 1,000,000 of 4,052,230 rows and reported success
   (CAT-319). Chunks of < 1M rows reproduced the source exactly.
4. **ETL 2/3:** splitting the WHERE (pushable inside, the rest outside) didn't help at first.
   Reading the extractor showed it captures until the next clause keyword, so the inner query
   needs `LIMIT 2000000000`. With that, 70 s → 0.3–2.3 s, and a one-day append fell from 22 s to
   1.4 s.
5. The same extractor logic predicted that `FILTER (WHERE …)` hijacks pushdown. Confirmed: 74 s
   vs 0.6 s with `CASE`.
6. **Joins:** any WHERE in a DuckDB join is a 500. Moving filters into `ON` works. This explains
   CAT-93's "filtered joins fail".
7. **Dialect:** DataFusion refuses every CTE (CAT-320), which led to the "derived tables, not
   CTEs" rule.
8. **BI 2:** re-ran the remaining BI cases with the corrected forms. Gold tables were 30–60×
   faster than bronze, but DataFusion couldn't read the `nyc.tlc` gold tables (UInt64, CAT-322).
9. **Skill verification:** running the rewritten `lake-sql` skill's recipes verbatim showed that
   a WHERE inside parentheses also loses pushdown when it runs straight into `)` (77 s). A
   `LIMIT 2000000000` before the `)` fixes it (0.7–2.6 s), so the LIMIT rule now covers every
   parenthesised WHERE.
10. **Docs verification:** every example was run verbatim. The DuckDB orphan check OOM-killed a
   pod, which became an explicit "DataFusion only" rule and a failure signature.

## Re-running

```bash
cd scripts/bench-lake/sql-practices
export BENCH_PASSWORD=…            # password of claude@splittingatom.com (see CLAUDE.md Accounts)
python3 bench.py run cases_push.py --out results/push-rerun.jsonl
python3 bench.py report results/push-rerun.jsonl
```

- Run rounds **one at a time**; concurrent runs distort timings and share the duckdb-query pods
  with other users.
- ETL rounds create tables under `sqlbench.*` and fail with "already exists" on a second run.
  Drop them first (`DELETE /tables/sqlbench.trips_cleaned/<table>`) or change the targets.
- `cases_bi1.py` contains the slow typed-literal DuckDB variants (~75 s each). Use `--only` to
  skip them.
- Never add DuckDB cases that join or subquery a > 10M-row table. One such case OOM-killed a pod
  during this work.
- After CAT-319…323 are fixed, re-run `cases_push.py`, `cases_etl1.py`, `cases_dialect.py` and
  `cases_types.py`, and update the rules they relax.
