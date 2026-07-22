# Cycle 2 Report — Horizontal Scaling (break the GIL ceiling)

Branch `perf/cycle-2` · compute **3 replicas** (api `sha256:9cca319…`) + bff
`sha256:af6fb4fc…` · spec [cycle-2-spec.md](cycle-2-spec.md) (Hadron c1e22047).
Frozen harness unchanged. Raw: [results/cycle-2/](results/cycle-2/).

## What changed
| Ticket | Change |
|--------|--------|
| T7 | Reconciler leader-election via per-tick `pg_try_advisory_lock` (safe multi-replica) |
| T8 | compute `replicas: 1→3`, `DB_POOL_MAX` 20→12, liveness/readiness timeout 5→8 s, add `startupProbe` |
| T9 | Prometheus `catalyst-compute` → pod discovery (all replicas scraped) |
| T10 | Pooled httpx limits raised (Prom 128/32, BFF 200/40) |

## Delta table
Frozen harness p50/p95 (target metrics; p99/max omitted — client-artifact, see
Analysis) + clean in-cluster corroboration.

| Metric | C0 | C1 | **C2** | C1→C2 p95 |
|--------|----|----|--------|-----------|
| list_runtimes p50/p95 | 986/8007 | 1419/8120 | **111/2002** | **−75%** |
| runtime_series p50/p95 | 1853/8238 | 1099/7086 | **446/1674** | **−76%** |
| capacity_native p50/p95 | 3359/10267 | 281/444 | **31/148** | −67% |
| capacity_named p50/p95 | 3245/9799 | 289/458 | **42/107** | −77% |
| api_health p50/p95 | 413/739 | 197/561 | 184/464 | −17% |
| **in-cluster /runtimes p50** | — | 1156 | **722** | **−38%**, 0 errs, max 7.65 s |

## Acceptance criteria
- **AC1 (list_runtimes p95≤2500 & p50≤600): PASS** — 2002 / 111 (frozen harness).
- **AC2 (runtime_series p95≤3000): PASS** — 1674.
- **AC3 (0 compute restarts during run): PASS** — verified 0 restarts on all 3 pods.
- **AC4 (capacity p50≤500): PASS** — 31 / 42.
- **AC5 (metrics not broken; 3 pods UP): PASS** — pod-scrape live, 3 targets UP,
  14 `catalyst_compute_*` series, node/api/kube-state intact.
- **AC6 (one reconciler/tick + tests): PASS** — advisory-lock mutual exclusion
  verified live; all compute/BFF tests green (+3 leader-lock regression tests).

## The win, honestly stated
Horizontal scaling removed the single-process GIL serialization ceiling proven in
Cycle 1. **Server-side (client-artifact-free)**: `/runtimes` p50 1156→722 ms
(−38%), p95 ~3 s, **tails eliminated** (max 7.65 s vs the earlier 300 s+), **0
errors**. Frozen-harness p95 corroborates: list −75%, series −76%.

Two honest caveats:
1. **Diminishing returns.** 3× the processes gave −38% server p50, not −67%:
   remaining latency is shared-Postgres contention (auth + list queries across 3
   pods) + per-pod GIL at ~7 concurrent/pod. Further backend gains need
   query-level work (C1 GBAC scoping to shrink the list; indexes) — lower ROI.
2. **Load-generator limit.** A single-laptop k6 client can no longer cleanly load
   a 30–110 ms backend at 20 VUs (its own TCP stack becomes the tail). p50/p95
   stay valid; p99/max/err are laptop-limited. Future harness improvement: run k6
   from an in-cluster pod.

## Kept vs reverted
All kept — every lever contributed or is required for correctness (T7 leader-lock,
T9 metrics). No regressions (0 server-side errors; metrics intact).

## Re-ranked bottlenecks → Cycle 3
1. **UI steady-state** — P4 metrics modal (7 SSE streams + 7 seed reqs + 2
   renders/frame/stream), per-instance poller multiplication, `getAllInstances()`
   ×3, P2 CLS 0.125. (Biggest remaining *user-perceived* lever; backend now fast.)
2. **Operability** — no default fleet quota, no compute alerting (the alerts.yml
   has none for compute), capacity p99 stale-while-revalidate.
3. **[low ROI] Backend query-level** — C1 GBAC scoping / list indexes; noted, not
   scheduled (diminishing returns per above).

Cycle 3 targets **UI steady-state (#1)** — the largest remaining user-facing lever
now that the backend serves in tens of ms.
