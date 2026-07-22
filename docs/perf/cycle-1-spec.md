# Cycle 1 Spec — Backend Concurrency

**Author:** Catalyst Foundry Perf Agent · **Status:** review (implemented against
review per the perf-exercise mandate) · **Branch:** `perf/cycle-1`

## Problem (measured baseline, Cycle 0 @ `4767ef1`)
The compute + BFF request paths collapse under mild concurrency while the node
sits at ~10 % CPU:

| Endpoint | p50 | p95 |
|----------|-----|-----|
| list_runtimes (20 VUs) | 985.8 ms | 8006.7 ms |
| runtime_series (20 VUs) | 1852.7 ms | 8238.2 ms |
| capacity_native (10 VUs) | 3359.0 ms | 10266.9 ms |
| capacity_named (10 VUs) | 3245.3 ms | 9799.0 ms |
| list_workspaces (20 VUs) | 1890.8 ms | 3394.4 ms |

Root cause (see `results/cycle-0/backend/ANALYSIS.md`):
1. **Blocking sync psycopg DB on the async event loop.** `_list_runtimes`,
   `_runtime_metrics` (services/compute/runtimes.py) and the metrics-proxy
   authz helpers call the sync `ComputeRepository` directly from `async def`
   handlers → the single-worker event loop serializes every DB-touching request.
2. **New `httpx.AsyncClient` per request** (metrics_proxy `_prom`; BFF routes) —
   no keepalive pooling.
3. **8-way sequential Prometheus fan-out** in `cluster_capacity`, and no cache.

## Proposed changes (one lever per ticket, separate commits)
- **T1 — Offload blocking DB to the threadpool.** Wrap sync repository calls in
  the compute hot-read paths with `fastapi.concurrency.run_in_threadpool`, and
  raise the compute pod's `DB_POOL_MAX` (10→20) so offloaded queries aren't
  re-serialized at the pool. Repository already uses a thread-safe
  `ThreadedConnectionPool`.
- **T2 — Shared pooled `httpx.AsyncClient` in metrics_proxy.** Lazy module-level
  client with connection limits + keepalive, replacing per-call clients in
  `_prom`.
- **T3 — Parallelize + cache `cluster_capacity`.** `asyncio.gather` the 8
  independent scalar queries (and `workspace_rollup`), and add a short TTL
  (5 s) cache so landing tiles + SSE ticks don't re-hammer Prometheus.
- **T4 — Shared pooled `httpx.AsyncClient` in the BFF.** One client for
  compute-proxy routes (clusters, instances_global, metrics), replacing
  per-request clients.

## Expected metric deltas
- T1: list_runtimes & runtime_series **p95 8 s → < 1 s** (event loop no longer
  serializes); list_workspaces similar.
- T2+T4: −50–200 ms p50 on all proxied endpoints (no per-call TCP/TLS setup).
- T3: capacity_native/capacity_named **p50 ~3.3 s → < 0.6 s**, p95 ≪ 10 s.

## Acceptance criteria (objective gates, re-measured on the frozen harness)
- **AC1** list_runtimes p95 ≤ 1500 ms (from 8006.7).
- **AC2** runtime_series p95 ≤ 1500 ms (from 8238.2).
- **AC3** capacity_native p50 ≤ 800 ms AND p95 ≤ 3000 ms (from 3359 / 10267).
- **AC4** capacity_named p50 ≤ 800 ms (from 3245).
- **AC5** No endpoint regresses on p50 or error-rate vs. baseline; err% stays 0.
- **AC6** All existing compute/BFF tests pass; a new regression test covers the
  threadpool-offload path (concurrent list under load returns correct rows).

## Risks
- Threadpool + pool sizing: if `DB_POOL_MAX` < offloaded concurrency, queries
  queue on the pool (bounded wait, not failure). Mitigated by the bump to 20 and
  Postgres `max_connections` headroom.
- `run_in_threadpool` requires the repo call be thread-safe — verified (shared
  `ThreadedConnectionPool`, no per-call shared mutable state).
- Capacity cache staleness ≤ 5 s — acceptable (tiles already SSE-tick at 7 s).

## Out of scope (later cycles / follow-ups)
- C1 `?all=true` GBAC escape (security; not measurable with the admin bench token
  since super_admin sees all rows either way) — tracked as a security follow-up.
- UI SSE/poller work (Cycle 2), operability/reconciler (Cycle 3).
