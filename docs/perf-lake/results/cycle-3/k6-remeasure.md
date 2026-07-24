# Cycle 3 — k6 backend re-measure (frozen harness)

**Harness:** `scripts/bench-lake/k6-backend.js` (frozen, sha unchanged) · 15 VU / 60s ·
**Deployed:** api sha256:c606a447 (Cycle 3 Part 1) · **Date:** 2026-07-24 · auth **enabled**.

Two runs; run 1 is the post-rollout cold transient (discard per runbook), run 2 is the warm measurement.

| run | p50 | p95 | max | endpoint_errors (real budget) | http_req_failed (incl. 429) | rps |
|-----|-----|-----|-----|-------------------------------|------------------------------|-----|
| 1 (cold) | 220ms | 1266ms | 3115ms | **0%** | 6.8% | 13 |
| 2 (warm) | 190ms | **415ms** | 1952ms | **0%** | 7.3% | 15 |

**Per-endpoint p95 (warm):** namespaces 89ms · table_get 431ms · data_get 517ms · query_sql 383ms · iceberg_load 63ms.

## Verdict — no regression
- **Real error budget `endpoint_errors` = 0%** both runs (matches C2's "0% errors"). The 7% `http_req_failed`
  is entirely expected 429 rate-limiting on `POST /query/sql` (20/min/user limit; ~10% of traffic vastly
  exceeds it in 60s) — the harness's custom check excludes 429 from the budget by design. All endpoints
  return 200 on direct probe; api logs show the k6 paths returning `200 OK`. The only ERROR lines in the
  api log during the run are `compute_workspaces does not exist` from the Foundry compute reconciler
  (unrelated CrashLooping compute-* pods), not the perf paths.
- **Warm p95 = 415ms** — within noise of / better than the C2 warm band (~0.66–1.14s). p50 190ms, rps 15.
- Cycle 3 Part 1 changes (route reorder, count fast-path, /data pushdown, backup authz, ingestion logger)
  are additive/route-level and do not regress the steady-state hot path.
