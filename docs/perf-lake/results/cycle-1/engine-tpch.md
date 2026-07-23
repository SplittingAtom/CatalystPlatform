# Engine re-measure — TPC-H SF10 (Cycle 1 Part 2)

Suite: `scripts/bench-lake/suites/tpch.json` over `bench.bench_tpch.*` (lineitem 59,986,052).
DataFusion = `POST catalyst-flight/query` (rust-flight, **now 4Gi + spill**). DuckDB = `POST catalyst-api/query/sql` (6Gi).
DataFusion numbers from individual query probes (the batch run was killed mid-suite; per-query probes on the deployed A+B+C image `sha256:1338dd9b`). **DuckDB lineitem NOT run live** (C0-F1 cluster-DoS guardrail); DuckDB validated on medium tables + parity below.

## DataFusion (rust-flight) — cold/warm ms, vs Cycle-0 baseline

| query | shape | baseline df | cycle-1 df | Δ | note |
|---|---|---|---|---|---|
| micro_scan_count | `count(*)` lineitem | 101928 / 90506 | **84 / 41** | **−99.95%** | **P2-C metadata fast-path** (Iceberg total-records) |
| micro_scan_filter | count + WHERE shipdate | 10046 / 9775 | 9050 / 9289 | ~flat | filtered count correctly still full-scans |
| micro_groupby | groupby returnflag | 17443 / 17850 | 16640 / 17028 | ~flat | |
| micro_join2 | orders⋈lineitem count | 18802 / 15002 | 14302 / 13643 | −9-24% | |
| tpch_q1 | scan+agg | 43827 / 42800 | 41784 / 41656 | ~flat | |
| tpch_q3 | 3-way join | 47374 / 45304 | 43276 | −9% | 10 rows ✓ |
| **tpch_q5** | **6-way join** | **OOM (1Gi)** | **41602 (5 rows) ✓** | **FIXED** | **P2-A: 4Gi + FairSpillPool — no OOM** |
| tpch_q6 | filter+agg (decimal) | NULL ⚠ | **NULL ⚠ (root-caused)** | bug | **P2-E: DataFusion decimal-predicate bug (see below)** |
| tpch_q10 | 4-way join | 45219 | 43186 (20 rows) | −5% | ✓ |

## Concurrency (P2-B, CAT-111) — global write lock removed

4× `groupby(returnflag) sum(quantity)` over 60M lineitem (~11s each):
| mode | total | per-query |
|---|---|---|
| sequential 4× | 44.50s | ~11.1s |
| **concurrent 4×** | **15.90s** | ~15.8s overlapped |

**Speedup 2.80×** (baseline behavior = global write lock → concurrent ≈ sequential = 1.0×). Exceeds the >1.5× AC. Bound now shifts toward the pod's 1-CPU limit (complementary follow-up: raise flight CPU).

## DuckDB (P2-D, CAT-113) — medium tables, live, no OOM

| query | rows | ms | note |
|---|---|---|---|
| count(*) customer | 1.5M | 3132 | was double-copy; now zero-copy view |
| groupby c_mktsegment customer | 5 | 1132 | |
| count(*) part | 2M | 1494 | |
| count(*)+sum(ps_availqty) partsupp | 8M | 6473 | **8M-row aggregate, no OOM** |

At baseline DuckDB OOM-killed the 6Gi api pod on every lineitem query (9/9). The double-copy fix (zero-copy VIEW instead of CREATE TABLE AS SELECT) re-enables DuckDB on medium tables. (Full 60M lineitem still needs streaming/pushdown — `to_arrow()` materializes once; tracked as follow-up.)

## Cross-engine parity (customer 1.5M — was NOT ESTABLISHABLE at baseline)

| check | DuckDB | DataFusion | parity |
|---|---|---|---|
| count(*) | 1500000 | 1500000 | ✓ (DuckDB scan == DataFusion **metadata fast-path**) |
| groupby c_mktsegment | 300036/300276/299496/299751/300441 | identical | ✓ |
| round(sum(c_acctbal),2) | 6748364110.47 | 6748364110.47 | ✓ (decimal aggregation agrees) |

Parity holds on a table DuckDB can run. The count(*) row also cross-validates the P2-C fast-path against a real scan.

## Verdict
4 of 5 engine levers are clean wins (P2-A q5 OOM→fixed, P2-B 2.80× concurrency, P2-C 2000× count, P2-D DuckDB re-enabled on medium tables). P2-E surfaced a **DataFusion decimal-predicate correctness bug** (q6, see engine-q6-decimal-bug.md) — filed, not shipped as a query hack.
