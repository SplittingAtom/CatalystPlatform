# Cycle 1 — Part 2 Spec: Data & Engines

**Branch:** perf/lake-cycle-0 · **Baseline:** results/cycle-0/engine-tpch.md (frozen) · **Author:** Catalyst Perf Agent · **Date:** 2026-07-23
**Frozen suite:** `scripts/bench-lake/suites/tpch.json` (9 queries) over `bench.bench_tpch.*` via `engine_suite.py`. Both engines, same tables.

## Problem (measured at Cycle 0)

| id | finding | baseline number |
|---|---|---|
| C0-F1 | DuckDB OOMs the 6Gi api pod on every lineitem query (double-materialization) | 9/9 exit 137, CrashLoop (cluster DoS) |
| C0-F2 | DataFusion `count(*)` on lineitem full-scans; per-query global write lock serializes to concurrency=1 | 101928ms cold / 90506ms warm |
| C0-F3 | DataFusion OOMs the 1Gi flight-rust pod on the 6-way join (q5); no memory pool/spill | q5 OOM(1Gi) |
| q6-bug | DataFusion q6 returns NULL/zero rows | should be ~1.2e8 over ~11M rows |

## Levers (each a ticket)

### P2-A — flight-rust memory + DataFusion spill (C0-F3, ≈CAT-87)
- **Change:** `k8s/data/flight-rust.yaml` limit 1Gi→4Gi (req 256Mi→1Gi). Build a `RuntimeEnv` with a spill-capable memory pool (`GreedyMemoryPool`/`FairSpillPool` sized to the limit) + `DiskManager` spill; construct the `SessionContext` via `new_with_config_rt` (`executor.rs:56-60` + reset sites 505-509, 520-523).
- **Expected:** q5 (6-way join) completes instead of OOM; heavy joins spill to disk rather than kill the pod.
- **AC:** q5 returns rows (parity with DuckDB on a scaled table where possible); no OOMKilled on the full suite; flight-rust restartCount stable.

### P2-B — rust-flight per-request read-lock execute (C0-F2 write lock, ≈CAT-85)
- **Change:** split table registration (mutation of `self.ctx`/`registered_tables`, `executor.rs:196-203`) from execution (`ctx.sql().collect()`, 206-209). Register-if-absent under a short write lock, then execute under a **read** lock (`do_get` server.rs:304, `/query` http/mod.rs:578). SessionContext execution is `&self`-safe.
- **Expected:** concurrent queries no longer serialize globally; N-concurrent throughput rises.
- **AC:** 4 concurrent DataFusion queries show >1.5× aggregate throughput vs serialized baseline; no data race (registration still correct); no regression on single-query latency.

### P2-C — DataFusion count(*) metadata fast-path (C0-F2)
- **Change:** intercept metadata-only `SELECT count(*) FROM <t>` (no WHERE/GROUP BY/JOIN) and answer from the Iceberg current-snapshot data-file `record_count` sum instead of `ctx.sql().collect()` (`executor.rs:206`).
- **Expected:** `micro_scan_count` 102s → milliseconds.
- **AC:** `count(*)` on lineitem returns 59,986,052 in <1s; falls back to full scan for filtered/grouped counts; correctness parity.

### P2-D — DuckDB double-materialization fix (C0-F1, ≈CAT-92)
- **Change:** `core/query.py:863-872` — drop the `CREATE TABLE AS SELECT *` (copy #2); query the registered zero-copy Arrow view directly. Fusion-merge path (876-892) uses a view/UNION-ALL instead of a base TABLE.
- **Expected:** peak memory ≈halved; DuckDB usable on medium tables; large-table headroom improved. (Note: `scan.to_arrow()` still materializes once — full lineitem may still need streaming/pushdown, tracked as follow-up.)
- **AC:** DuckDB executes a medium-table (e.g. orders/customer) aggregate live without OOM; unit tests prove the CTAS copy is gone; **NEVER run the DuckDB lineitem suite live** (C0-F1 cluster-DoS) — validate on a table that fits + reason about peak memory.

### P2-E — q6 DataFusion NULL correctness triage (correctness gate)
- **Change:** triage the `l_discount BETWEEN 0.05 AND 0.07` decimal→double coercion; fix in the SQL-transform path if it's a cast issue, else document as an engine bug ticket.
- **AC:** q6 returns non-null revenue matching DuckDB on a scaled table, OR a root-caused bug ticket with a minimal repro.

## Guardrails
One lever attributable per metric; re-measure on the FROZEN suite; keep-best/revert; correctness-parity diff on a table small enough for DuckDB to run. Rust levers A/B/C batch into one rebuild but land as separate commits. NEVER run DuckDB lineitem live. Recover api/flight CrashLoop via `kubectl delete pod`.

## Out of scope
Query routing DuckDB↔DataFusion; Shield fail-open (P2 admin, later cycle); ingestion throughput; new datasets.
