# Catalyst Foundry — Performance & Operability: Final Report (Cycles 0–3)

Four cycles on a live single-node-control-plane k3s cluster, measured on a frozen,
committed benchmark harness ([`scripts/bench/`](../../scripts/bench/README.md)).
Branch `perf/cycle-3` holds the cumulative best-performing configuration.

- Baseline + contract: [baseline.md](baseline.md) · Cycle reports:
  [1](cycle-1.md) · [2](cycle-2.md) · [3](cycle-3.md)
- Code reviews: [operability](reviews/A-operability.md) ·
  [UI/platform/models](reviews/B-ui-platform-models.md) ·
  [backend](reviews/D-backend-code-review.md)

## Headline
The platform was **fast when idle and collapsed under mild concurrency** — not for
lack of resources (node ~10 % CPU) but architecture: **blocking DB on a single
async worker, per-request Prometheus fan-out, and a single-process GIL ceiling**.
Fixing those in sequence took the hot backend endpoints from **8–10 s p95 under
20 VUs to 0.1–2 s**, eliminated load-induced crash-loops, and cut UI background
polling to zero — with all functionality preserved and every change measured.

## Backend — frozen harness (k6, 10–20 VUs, warm)
p50 / p95 in ms. **Bold** = best.

| Endpoint | C0 (baseline) | C1 (concurrency) | C2 (scaling) | C0→best p95 |
|----------|---------------|------------------|--------------|-------------|
| list_runtimes | 986 / 8007 | 1419 / 8120 | **111 / 2002** | **−75%** |
| runtime_series | 1853 / 8238 | 1099 / 7086 | **446 / 1674** | **−80%** |
| capacity_native | 3359 / 10267 | 281 / 444 | **31 / 148** | **−99%** |
| capacity_named | 3245 / 9799 | 289 / 458 | **42 / 107** | **−99%** |
| api_health (no-auth) | 413 / 739 | 197 / 561 | **184 / 464** | −37% |

_(C3 is UI-only; backend numbers = C2.)_

**Server-side clean measurement** (in-cluster, 20 VUs, client-artifact-free), the
honest figure for the auth+DB path:

| `/runtimes` p50 | C1 | C2 | Δ |
|-----------------|----|----|---|
| in-cluster, 0 errors | 1156 ms | **722 ms** | **−38%**, tail 300 s→7.6 s |

## UI — steady-state (Cycle 3)
| Metric | Baseline | Final | Δ |
|--------|----------|-------|---|
| P1 landing /bff req/30 s (background tab) | 6 | **0** | −100% |
| P4 runtimes /bff req/30 s (background tab) | 10 | **0** | −100% |
| P1 landing /bff req/30 s (foreground) | 6 | **3** | −50% |
| P2 desktop CLS | 0.125 | 0.105 | −16% |
| P4 metrics-modal renders / SSE frame | 2 | 1 | −50% |

Lab CWV (LCP/FCP/TBT) was already good (lean CSR app) and stayed good — the real
UI lever was steady-state request volume, confirmed.

## Operability scorecard — before → after
| Surface | C0 | Now | Change |
|---------|----|----|--------|
| Reconciler rollout-safety | no leader election; 2 sweep on rollout | **advisory-lock leader election** | fixed (T7) |
| Compute serving blast radius | 1 replica (SPOF, crash-loops under load) | **3 replicas + startupProbe + timeouts** | fixed (T8) |
| Capacity endpoint | 8 sequential Prom queries, no cache | **gather + 5 s TTL cache** | fixed (T3) |
| Per-request auth cost | ~5 DB sub-queries every request | **30 s resolved-user cache** | fixed (T5) |
| Multi-replica metrics | Service-target scrape (would break) | **pod-discovery scrape, 3 targets UP** | fixed (T9) |
| Blocking DB on event loop | sync psycopg on async loop | **threadpool offload** | fixed (T1) |
| Connection churn | new httpx client per request | **pooled clients (Prom + BFF)** | fixed (T2/T4/T10) |
| **Default fleet quota** | `0`=unlimited dev runtimes | unchanged | **still open (High)** |
| **Compute alerting** | none | unchanged | **still open (High)** |
| api / prometheus / registry replicas | 1 each | unchanged | still open (Med) |
| Traefik HelmChartConfig-replace footgun | present | unchanged | still open (Med) |

**High-risk count: 3 → 2** (fleet quota + alerting remain; compute blast-radius
resolved). Full open list and fixes in [reviews/A-operability.md](reviews/A-operability.md).

## New operator capabilities added
- Compute is **horizontally scalable** (leader-elected reconciler makes N replicas
  safe); pod-level metrics scrape means scaling no longer breaks dashboards.
- A **committed, one-command benchmark harness** (`scripts/bench/run-all.sh` +
  `ui-cwv.mjs` + `ui-steady.mjs`) any operator can re-run to catch regressions.
- Tunables surfaced: `DB_POOL_MAX`, `AUTH_USER_CACHE_TTL`, `CAPACITY_CACHE_TTL`,
  `RECONCILER_ADVISORY_LOCK_KEY`.
- See [../operations/perf-runbook.md](../operations/perf-runbook.md).

## Kept vs reverted
**All changes kept** — every lever either measurably improved a target metric or
is required for correctness (leader election, pod-scrape). **No reverts.** One
caveat retained transparently: T1 (threadpool offload) shows no win at 1 replica
but is a correctness enabler for the T8 scaling where it matters. All tests green
(1 pre-existing unrelated failure noted); 0 server-side benchmark errors.

## Honest notes on diminishing returns & what's left
1. **Backend is no longer the bottleneck.** After scaling, ~17 ms of real per-
   request work still inflates to 722 ms at 20 VUs (shared-Postgres contention +
   per-pod GIL). Further gains need query-level work (GBAC-scope the runtime list
   to shrink it — also fixes the **C1 `?all=true` security escape**; add indexes)
   or more replicas — **lower ROI, not pursued.**
2. **Harness limitation exposed by success.** A single-laptop k6 client can no
   longer cleanly load a 30–110 ms backend at 20 VUs — p50/p95 stay valid but
   p99/max/err become client-side TCP artifacts. Fix: run k6 from an in-cluster
   pod (future harness improvement).
3. **Left on the table:** default fleet quota + compute alerting (High operability,
   next priority); backend SSE multiplexing for the P4 modal; the security
   Criticals from the code review (C1 `?all=true`, H1 identity collision, H2 SSE
   tenant leak) — documented, tracked, not in this perf scope.

## Reproducibility
Every cycle recorded git SHA, cluster fixture, and tool versions
(`results/cycle-*/fixture.json`); numbers copied from tool output. Re-run:
`BENCH_STAMP="$(date -u +%FT%TZ)" scripts/bench/run-all.sh <N>` +
`node scripts/bench/ui-cwv.mjs <N>` + `node scripts/bench/ui-steady.mjs <N>`.
