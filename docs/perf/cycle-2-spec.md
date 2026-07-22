# Cycle 2 Spec — Horizontal Scaling (break the GIL ceiling)

**Author:** Catalyst Foundry Perf Agent · **Status:** review · **Branch:** `perf/cycle-2`

## Problem (Cycle 1 finding)
`list_runtimes`/`runtime_series` stay collapsed (p95 ~7–8 s @ 20 VUs) while the
node is ~10 % CPU. In-cluster attribution proved the cause: **a single compute
worker process serializes on one GIL** — ~17 ms of real per-request work inflates
to ~1156 ms under 20 concurrency (compute `/healthz` 78 ms vs `/runtimes`
1156 ms). The single worker also **crash-loops under sustained load** (even the
trivial `/healthz` can't get CPU within the 5 s probe timeout → liveness kill).

## Proposed changes
- **T7 — Reconciler leader-election.** Per-tick Postgres advisory lock
  (`pg_try_advisory_lock`); only the lock-holding replica sweeps. Makes >1
  compute replica safe (no duplicate stop/delete/hibernate) and fixes the
  rollout double-reconciler footgun.
- **T8 — Scale compute to 3 replicas** (own GIL each → true parallelism across
  the idle cores), with `DB_POOL_MAX` 20→12 (3×12=36 conns, well under Postgres
  `max_connections=100`, currently 25 used), liveness `timeoutSeconds` 5→8, and a
  `startupProbe` so a cold/loaded start isn't liveness-killed.
- **T9 — Pod-level Prometheus scrape** for `catalyst-compute` (replace the
  `compute:8000` Service target — which load-balances scrapes across pods and
  breaks multi-replica metrics — with `role: pod` discovery keyed on
  `app.kubernetes.io/name=compute`).
- **T10 — Raise pooled httpx client limits** (Prom + BFF) to remove the
  pool-contention tail seen under extreme rps in Cycle 1.

## Expected deltas
- list_runtimes p95 8120 → **< 2500 ms**; p50 1419 → **< 600 ms**.
- runtime_series p95 7086 → **< 3000 ms**; p50 1099 → **< 500 ms**.
- Zero load-induced compute restarts during the run.
- capacity stays fast (already cached); no metric regressions.

## Acceptance criteria
- **AC1** list_runtimes p95 ≤ 2500 ms AND p50 ≤ 600 ms (from 8120 / 1419).
- **AC2** runtime_series p95 ≤ 3000 ms (from 7086).
- **AC3** compute pod restarts during the benchmark = 0.
- **AC4** capacity_native/named p50 ≤ 500 ms (no regression from Cycle 1).
- **AC5** `catalyst_compute_*` metrics present in Prometheus with all 3 compute
  pods as UP targets (multi-replica metrics not broken).
- **AC6** exactly one reconciler sweeps per tick (leader-election); all tests green.

## Risks & rollback
- Prometheus ConfigMap change: verify targets UP + metrics present immediately;
  keep a copy of the original ConfigMap and restore on failure.
- Multi-replica reconciler: guarded by the advisory lock (T7); a lock bug would
  either double-sweep (old behaviour) or skip — reconcile is idempotent-ish.
- DB connections: 36 max ≪ 100; monitored.

## Out of scope
UI SSE/poller (Cycle 3), operability alerting/quota (Cycle 3).
