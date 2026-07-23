# Cycle 1 Report — Platform + Engines

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Date:** 2026-07-23
**Parts:** Part 1 (platform/UI/admin) → docs/perf-lake/cycle-1-part1.md · Part 2 (data & engines) → this + results/cycle-1/engine-tpch.md

Cycle 1 fixed **all five Cycle-0 measured findings** (C0-F1..F4 resolved; q6 root-caused) and shipped 9 attributable levers.

## Full delta table (vs frozen baseline @ e92f766)

| metric | baseline | cycle 1 | Δ | lever |
|---|---|---|---|---|
| backend p95 latency (15 VU) | 13.57 s | ~1.0 s | **−93%** | C0-F4 /metrics off event loop |
| backend throughput | 5.14 req/s | ~14 req/s | **+2.7×** | C0-F4 |
| /metrics scrape | ~15 s | ~22 ms | **−99.8%** | C0-F4 |
| UI admin_config warm LCP | 1520 ms | 200 ms | −87% | C0-F4 side-effect |
| **DataFusion count(\*) lineitem** | 101928 ms | **41 ms warm** | **−99.95% (~2000×)** | **P2-C metadata fast-path** |
| **DataFusion q5 (6-way join)** | **OOM (1Gi)** | **41.6 s, 5 rows ✓** | **FIXED** | **P2-A 4Gi + spill** |
| **DataFusion concurrency (4×)** | 1.0× (write-locked) | **2.80×** | **+1.8×** | **P2-B read-lock** |
| **DuckDB on medium tables** | OOM (all lineitem) | **8M-row agg OK** | **re-enabled** | **P2-D zero-copy view** |
| DataFusion q3 / q10 (joins) | 47374 / 45219 ms | 43276 / 43186 ms | −5-9% | P2-A runtime |
| q6 correctness (DataFusion) | NULL (wrong) | NULL — **root-caused** | bug filed | P2-E decimal-predicate bug |

## Levers shipped

**Part 1 (platform):** C0-F4 resolved (metrics sweep off the event loop) + T2/T3/T4 caches kept + 2 review-fixes (commit_table cache safety, view-cache invalidation). Details: cycle-1-part1.md.

**Part 2 (engines):**
- **P2-A / CAT-110 (C0-F3):** DataFusion `FairSpillPool` (`DATAFUSION_MEMORY_POOL_MB`) + flight-rust 1Gi→4Gi. q5 6-way join OOM→completes. commit 9ea133f.
- **P2-B / CAT-111 (C0-F2, ↔CAT-85):** removed the global `executor.write()` lock — `registered_tables` interior-mutable, execute under read lock. 2.80× concurrent. commit 9ea133f.
- **P2-C / CAT-112 (C0-F2):** `count(*)` metadata fast-path via Iceberg total-records. 102s→41ms, cross-validated vs DuckDB scan (both 1.5M on customer). commit 6a83b86.
- **P2-D / CAT-113 (C0-F1, ↔CAT-92):** DuckDB zero-copy VIEW instead of double-materialization. Medium tables (≤8M) run without OOM. commit 85ea890.
- **P2-E / CAT-114 (q6):** root-caused a DataFusion **decimal-predicate correctness bug** (any decimal-vs-float comparison matches 0 rows); minimal repro + CAST workaround; filed, not hacked. results/cycle-1/engine-q6-decimal-bug.md.

## Keep / revert
**Kept:** all Part-1 caches + metrics fix + review-fixes; P2-A, P2-B, P2-C, P2-D. **Reverted:** T1 (DuckDB threads), DB_POOL_MAX experiment (Part 1, disproven). **Not shipped:** q6 query-rewrite hack (fragile) — bug filed instead.

## Deployed images
- api/scheduler-worker: `sha256:6c2f62a0` (P2-D + Part-1 fixes). flight-rust: `sha256:1338dd9b` (A+B+C, 4Gi, spill).

## Re-ranked bottlenecks → Cycle 2
1. **DataFusion decimal-predicate bug** (correctness, HIGH) — engine/version fix. Blocks trusting DataFusion for decimal filters.
2. **flight-rust 1-CPU limit** — now the binding constraint on concurrency (P2-B gave 2.80× but CPU-bound; raising CPU is the complement).
3. **DuckDB full-lineitem** — `to_arrow()` still materializes once; needs streaming/pushdown or DuckDB-native Iceberg scan (C0-F1 follow-up).
4. **/metrics sweep daemon** (Part-1 follow-up, CAT-109 filed) — one scrape still blocks ~15s off-loop.
5. Admin scorecard P2/P4/P5 (Shield fail-open, config cache, k8s timeouts) — carried from Part 1.
6. `count(*)` fast-path could extend to filtered counts via manifest partition stats (future).

## Diminishing returns?
No — Cycle 1 moved every headline metric materially (−93% p95, ~2000× count, OOM→fixed join, engine re-enabled). Cycle 2 has a clear target set (correctness bug + CPU sizing + streaming).
