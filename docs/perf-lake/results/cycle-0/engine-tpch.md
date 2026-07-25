# Engine baseline — TPC-H SF10 (Cycle 0)

Suite: `scripts/bench-lake/suites/tpch.json` (9 queries) over `bench.bench_tpch.*` (lineitem 59,986,052 rows).
Engines: **DuckDB** = `POST catalyst-api/query/sql` (Python, 6Gi pod) · **DataFusion** = `POST catalyst-flight/query` (rust-flight, **1Gi** pod).
Params: `--warm 1 --timeout 240`. Numbers are server `execution_time_ms`.

> Authoritative merged result. Raw DataFusion tool output: `engine-tpch-df.json`.
> DuckDB evidence: `engine-tpch-duckdb-oom.log` (the `--engines both` run). q5/q6/q10
> DataFusion numbers below are from direct single-query probes (the batch run's
> q6/q10 failures were collateral to q5's OOM; see notes).

| query | shape | DuckDB | DataFusion cold/warm ms | rows | parity |
|---|---|---|---|---|---|
| micro_scan_count | `count(*) AS n` lineitem | **OOM** | 101928 / 90506 | 1 | n/a |
| micro_scan_filter | count + WHERE shipdate | **OOM** | 10046 / 9775 | 1 | n/a |
| micro_groupby | groupby returnflag/linestatus | **OOM** | 17443 / 17850 | 4 | n/a |
| micro_join2 | orders⋈lineitem count | **OOM** | 18802 / 15002 | 1 | n/a |
| tpch_q1 | lineitem scan+agg | **OOM** | 43827 / 42800 | 4 | n/a |
| tpch_q3 | 3-way join | **OOM** | 47374 / 45304 | 10 | n/a |
| tpch_q5 | **6-way join** | **OOM** | **OOM (1Gi)** | — | n/a |
| tpch_q6 | single-table filter+agg | **OOM** | 28067 / — | 1 ⚠ | n/a |
| tpch_q10 | 4-way join | **OOM** | 45219 / — | 20 | n/a |

## Headline findings

- **C0-F1 — DuckDB OOMs the api pod on every lineitem query (9/9).** The Python `/query/sql`
  path double-materializes referenced tables (`core/query.py:799,803-807`: `scan.to_arrow` +
  `CREATE TABLE AS SELECT *`); 60M lineitem blows the 6Gi limit (exit 137). Repeated OOMs drove
  the shared api pod into CrashLoopBackOff (cluster-wide outage; recovered via pod delete).
  **DuckDB is unusable on this table size as currently wired.**

- **C0-F2 — DataFusion `count(*)` on lineitem is pathologically slow (~102s cold, ~90s warm).**
  Full table scan, no Iceberg metadata-count fast-path, serialized by the per-query
  `executor.write().await` lock (rust-flight `server.rs:304` / `http/mod.rs:578`, concurrency=1,
  parked CAT-85). A metadata count should be milliseconds. Filter/groupby/small-join shapes are
  10-47s — slow but functional.

- **C0-F3 (NEW) — DataFusion OOMs on the heavy join (q5, 6-way) at the 1Gi flight-rust limit.**
  `flight-rust` lastState = OOMKilled (exit 137) mid-q5 (registered all 6 tables then died). No
  memory-pool/spill config → in-memory hash joins over 60M lineitem exceed 1Gi. Cascade: while
  flight restarts, subsequent queries 502 (q6/q10 above were collateral, not intrinsic failures).
  Fix lever = raise flight-rust memory + configure DataFusion spill (parked CAT-87). 4-way (q10)
  and 3-way (q3) joins fit in 1Gi; 6-way does not.

- **⚠ q6 correctness concern — DataFusion returns `revenue = NULL` (zero rows matched).**
  TPC-H SF10 q6 should match ~11M rows and return ~1.2e8. Predicate is
  `l_shipdate ∈ 1994 AND l_discount BETWEEN 0.05 AND 0.07 AND l_quantity < 24`. l_shipdate date
  comparisons work in q1/q3, so suspect the decimal→double normalization interacts with the
  `l_discount BETWEEN` range. **Unverifiable via cross-engine diff (DuckDB OOMs).** File for Cycle 1.

- **Correctness parity: NOT ESTABLISHABLE on the large table** — DuckDB cannot execute any lineitem
  query (OOM), so the spec's cross-engine row-diff is impossible here. Parity must be checked on a
  smaller table (e.g. a scaled-down or non-lineitem fixture) in a later cycle.

## Verdict
Both engines fail the large-table workload in different ways: **DuckDB can't run it at all**
(control-plane OOM), **DataFusion runs most shapes but slowly and OOMs the 6-way join** (data-plane,
1Gi). Neither is production-ready for SF10 lineitem as currently resourced/wired. Top Cycle-1 levers:
DuckDB double-copy (CAT-92), DataFusion metadata count + flight memory/spill (CAT-87), executor
write-lock (CAT-85). q6 correctness must be triaged.
