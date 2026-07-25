# Catalyst Perf — Cycle 0 Baseline Report

Branch `perf/lake-cycle-0` @ `e92f766` · 2026-07-23 · **Cycle 0 changes nothing** — this is the
frozen reference all later cycles are measured against. Frozen contract: [`contract.md`](contract.md).
Master ranked bottlenecks: [`results/cycle-0/bottlenecks.md`](results/cycle-0/bottlenecks.md).

All numbers are copied from tool output; raw results under `results/cycle-0/`.

## Headline

Under this workload the platform has **four distinct, measured failure modes** — three of them
resource/architecture faults that make the two query engines unusable on a 60M-row table, plus a
tail-latency collapse on the API under light concurrent load. The **UI itself is healthy**; slow
user-perceived performance is entirely backend/engine, not frontend.

| # | finding | evidence |
|---|---|---|
| C0-F1 | **DuckDB OOMs the api pod on all 9 lineitem queries** (double-materialization, 6Gi) — repeated OOMs CrashLoopBackOff the shared pod | `results/cycle-0/engine-tpch.md`, `engine-tpch-duckdb-oom.log` |
| C0-F2 | **DataFusion `count(*)` on 60M lineitem ≈102s** (no metadata fast-path, executor-lock serialized) | `results/cycle-0/engine-tpch.md` |
| C0-F3 | **DataFusion OOMs on the 6-way join** at the 1Gi flight-rust limit (no spill) | `results/cycle-0/engine-tpch.md` |
| C0-F4 | **~14s whole-pod API stalls** under 15 VUs (p95 13.6s vs p50 0.27s), uniform across all endpoints | `results/cycle-0/k6-backend.md` |
| C0-F5 | **UI page-load CWV is healthy** — LCP<700ms, CLS~0, TBT 0ms | `results/cycle-0/ui-cwv.md` |
| q6-bug | DataFusion q6 returns NULL/zero-rows (possible correctness bug) | `results/cycle-0/engine-tpch.md` |

## Workstream A — Backend (`results/cycle-0/k6-backend.md` + `backend-recon.md`)

k6, 15 VUs, 60s, read-mix over `mlb.lahman.*`. Throughput **5.14 req/s**, 0% endpoint errors,
5.47% rate-limited 429 (single-user 20/min limiter). Latency **bimodal**: p50 267ms but
**p95 13.57s / p99 14.36s** — a uniform ~14s ceiling on *every* endpoint including trivially cheap
catalog reads → **C0-F4**, whole-pod periodic stalls (event-loop blocking + per-request DB re-work,
no caching; thread pool 4 + GIL). No OOM on small tables (0 restarts).

## Workstream B — UI Core Web Vitals (`results/cycle-0/ui-cwv.md`)

Playwright + system Chrome, 7 routes, cold+warm. LCP 48-676ms (admin_config warm 1520ms is the
outlier — heaviest at 252KB JS), CLS ~0 everywhere, TBT 0ms, FCP 44-384ms. **UI is not a page-load
bottleneck (C0-F5).** Gaps: query time-to-first-row skipped (SPA selector), JS-transfer-size
unreliable (resource-timing artifact) — see contract limitations.

## Workstream C — Admin & operability (`results/cycle-0/review-admin.md`)

12-item scorecard. Top risks: auth re-resolves CurrentUser per request (~5 DB queries/JWT, 30+ for
API keys, bcrypt per call) against a 10-conn pool (feeds C0-F4); Shield **fails open** on
error/timeout (data-exposure); `/metrics` is public and walks the whole catalog + all S3 snapshots
per scrape (unauth DoS, may itself contribute to the C0-F4 stalls).

## Workstream D — Code + platform review (`results/cycle-0/review-code-platform.md`)

5 Critical / ~20 High. Cross-cutting: per-request re-work with zero caching on the query hot path;
rust-flight `executor.write().await` global write lock (concurrency=1); full-table materialization
in `/data`, count, DuckDB double-copy, and ingestion; worker/memory/pool sizing mismatch in the
6Gi pod. Security: SSRF DNS-rebind, shared-singleton audit context, non-thread-safe catalog caches,
unauth ingestion/backup endpoints. Positives: no SQLi, no hardcoded secrets, non-root images,
Flight JWT enforced.

## Workstream E — Engines (`results/cycle-0/engine-tpch.md`)

Dual-engine TPC-H SF10 suite. **DuckDB: 9/9 OOM (C0-F1)** — unusable as wired. **DataFusion:** runs
most shapes but slowly — count 102s (C0-F2), filter 10s, groupby 17s, join2 19s, q1 44s, q3 47s,
q10 45s — and **OOMs the 6-way join q5 (C0-F3)** at 1Gi. q6 returns NULL (correctness flag).
**Cross-engine parity cannot be established on lineitem** (DuckDB OOMs) — needs a smaller fixture.

## Reproducing

One command per workstream (see `contract.md` for exact invocations):
`engine_suite.py` (E, DataFusion-only to avoid the DuckDB cluster-DoS), `k6-backend.js` (A),
`ui_cwv.mjs` (B). Datasets persist in MinIO (`bench.bench_tpch.*`); verify with
`SELECT count(*) FROM bench.bench_tpch.region` = 5.

## → Cycle 1

Targets (full ranking in `bottlenecks.md`): (1) cache Iceberg `get_table()` metadata, (2) cache
CurrentUser/API-key auth, (3) kill DuckDB double-materialization, (4) push down filter/limit/
projection, (5) per-request rust-flight SessionContext, (6) right-size api + raise flight mem/spill.
Levers 3/5/6 overlap parked CAT-85/87/92 — **link, do not promote**.
