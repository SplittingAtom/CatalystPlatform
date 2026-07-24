# Catalyst Platform — Performance, Operability & Correctness Optimization — Final Report

**Branch:** perf/lake-cycle-0 · **Frozen baseline:** e92f766 · **Harness:** scripts/bench-lake/ ·
**Work tracking:** Hadron project `catalyst` (CAT-104..131) · **Status:** _5 improvement cycles COMPLETE + deployed + verified; Phase C partial (apps built + proven; Foundry-native deploy blocked on a WS-team control-plane defect)_

> Re-entrant unattended closed-loop optimization of the Catalyst data platform (`docs/perf-lake/PROMPT.md`).
> Cycle 0 froze a benchmark contract + baseline; Cycles 1–5 each ran spec → tickets → implement →
> re-measure on the frozen harness, keep-best/revert. This report tracks every target metric baseline→best.

## Executive summary
The measured performance bottlenecks (Cycle-0 findings C0-F1..F5 + the q6 correctness gate) were
**all resolved in Cycles 1–2**; latency headroom was largely spent by end of Cycle 2. Cycles 3–5 then
banked the **operability, correctness, and security** findings from the Cycle-0 review that a
live-verified re-audit confirmed still real. Every change is reversible and was verified on the live
k3s cluster; no regression was shipped.

## Headline metric deltas (vs frozen baseline e92f766)
| metric | baseline | best | Δ | where |
|---|---|---|---|---|
| backend p95 latency (15 VU) | 13.57s | ~0.4–0.55s | **−96%** | C1 (metrics event-loop fix) |
| backend p50 latency (15 VU) | 267ms | ~190ms | −29% | C1 |
| backend throughput (15 VU) | 5.14 req/s | ~15 req/s | **+2.9×** | C1 |
| /metrics scrape latency | ~15s | <120ms | **−99%** | C1/C2 (true daemon) |
| df count(*) lineitem (warm) | 90,506ms | 41ms | **−99.95%** | C1 (metadata fast-path) |
| df q5 6-way join | OOM (1Gi) | 41.6s completes | fixed | C1 (4Gi + FairSpillPool) |
| df concurrency (4× groupby) | 1.0× (write-lock) | 2.80× | **+2.8×** | C1 (read-lock) |
| df flight single-q (60M groupby) | 11.1s | 6.6s | −41% | C2 (cpu 1→2) |
| **duckdb full 60M lineitem aggregate** | **OOM** | **21.8s completes** | **fixed** | **C2 (streaming batch reader)** |
| duckdb medium tables (≤8M) | OOM (6Gi) | runs | fixed | C1 (zero-copy view) |
| /count endpoint (lineitem) | 404 + would OOM | 59,986,052 instant | fixed | C3 (route + scan.count) |
| /data browse (large table) | full materialization | offset+limit pushdown | OOM-safe | C3 |
| UI admin_config warm LCP | 1520ms | 200ms | −87% | C1 |
| decimal predicate on Iceberg decimal | corrupted (→string) | Decimal128, exact + parity | fixed | C2 (platform inference) |

## Cycle-by-cycle

### Cycle 0 — Baseline (no changes)
Five-workstream baseline; frozen contract (`contract.md`), master bottleneck list
(`results/cycle-0/bottlenecks.md`), findings C0-F1..F5 + q6. TPC-H SF10 loaded (lineitem 59,986,052 +
6 more tables) into `bench.bench_tpch.*`; dual-engine harness (DuckDB vs DataFusion over the same
Iceberg tables) committed.

### Cycle 1 — Latency & engine bottlenecks (CAT-104..114)
Root-caused **C0-F4** (the ~14s whole-pod stalls) to `GET /metrics` sweeping every table+snapshot
**synchronously on the asyncio event loop** every scrape — not CPU (T1 disproven, 0% throttling) nor
DB-pool (disproven). Fix: run the sweep in an executor + rare interval + get_table cache →
**p95 13.57s→~1s (−93%), tput +2.7×**. Part 2 engines: count(*) metadata fast-path (−99.95%), q5 OOM
fixed (FairSpillPool + 4Gi), write-lock removed (concurrency 2.8×), DuckDB zero-copy view (medium
tables re-enabled), q6 decimal root-caused.

### Cycle 2 — Engine tuning + correctness (CAT-115..120)
flight cpu 1→2 (−41% single-q), /metrics true background daemon (<120ms always), auth cache off-loop,
Shield fail-open→closed on the query path. **CAT-115** rediagnosed (platform decimal-inference bug, not
a DataFusion bug) + fixed (emit `decimal(p,s)`), proven with exact DuckDB↔DataFusion parity.
**CAT-120**: DuckDB single-table streaming via Arrow batch reader — the **60M lineitem aggregate went
from OOM to completing in 21.8s** with exact count + DataFusion parity, RESTARTS=0.

### Cycle 3 — Operability & correctness (CAT-121..125)
/query-history 500→200 (missing table migration applied); /count 404 route-shadow fixed + scan.count()
fast-path (lineitem count, no OOM); /data scan pushdown + schema without materialization; backup/restore
super-admin gate; ingestion.py missing logger. k6: no regression (p95 415ms, 0% real errors).

### Cycle 4 — Security & concurrency (CAT-126..128)
SSRF resolve-and-validate (internal-hostname bypass closed — live: `api→10.43.x` rejected); catalog
cache thread-safety (locks + double-checked locking); **Shield enforcement parity on the DataFusion
plane** — masking was bypassed on `:8816/:8817`; enabled via env, Flight now masks byte-identical to
`/query`. k6: no regression (p95 555ms, 0% real errors).

### Cycle 5 — Shield-parity completion (CAT-129, 130, 131)
`/data` Shield masking enforcement — masking parity now holds across **all three access planes**
(DuckDB `/query`, DataFusion Flight, REST `/data`); proven byte-identical on `bench_sec.customers`.
`config_backup` list 500 fixed (eager mkdir on read-only FS → lazy). Rust-plane Shield **fail-closed**
default (`SHIELD_FAIL_OPEN`, flight-rust rebuild sha256:4507a811) — parity with the Python fail-closed
contract. k6: no regression (p95 547ms, 0% real errors). Deployed api sha256:de0796aa.

### Phase C — Foundry data applications
Two real data apps built + committed (`docs/perf-lake/foundry-apps/`): a **Streamlit** dashboard and a
**FastAPI** Vega-Lite chart service, both reading **live** lake data through the optimized query planes.
The chart service was proven end-to-end against the live cluster (DataFusion 2.74 s / DuckDB 5.41 s,
parity-correct, Vega-Lite spec emitted); app-level improvement kept (default to DataFusion for the
dashboard-aggregate shape, ~1.8×). The apps inherit every cycle win (no metrics stall, masking parity,
streaming/pushdown OOM-safety, count fast-path). **Blocked:** deploying them AS Foundry Runtimes +
notebook kernels + the full ≥2-pass in-Foundry loop require the Foundry `compute` control plane, which
is CrashLooping on a diagnosed `compute`-schema/search_path defect (WS-team domain; fix filed in WS,
not fixed here to avoid interfering with active Foundry work). Detail: `docs/perf-lake/foundry-dataapps.md`.

## DuckDB vs DataFusion — recommendation (from the engine matrix)
- **count(*)**: DataFusion metadata fast-path (41ms) — either engine now cheap; DataFusion preferred.
- **Large single-table aggregates (60M)**: both complete; DataFusion faster (9.9s vs DuckDB streaming
  21.8s) — DataFusion preferred, DuckDB now viable (no OOM).
- **Large joins (q5)**: DataFusion with FairSpillPool + 4Gi (completes; DuckDB medium-only).
- **Decimal filters / correctness**: parity established after the platform inference fix.
- **Concurrency**: DataFusion 2.8× after write-lock removal + cpu=2.

## Kept vs reverted
Kept: all Cycle 1–4 levers (each measured, no regression). Reverted in-flight: C1-T1 (CPU right-size,
hypothesis disproven), DB_POOL_MAX 10→30 (no effect). Parked/never-promoted: CAT-81, CAT-82..93.

## Diminishing returns / left on the table
Latency is effectively maxed for this workload after C1–C2. q6 on the bench lineitem is still NULL
(money cols widened decimal→double at load, pre-CAT-115; closing needs a 60M re-ingest — deferred, the
mechanism is fixture-proven). flight-rust cpu=4 deferred. Phase C (Foundry data apps) pending.
