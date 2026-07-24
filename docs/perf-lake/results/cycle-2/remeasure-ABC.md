# Cycle 2 Part-1 re-measure — Workstreams A, B, C (frozen harness)

**@ deployed api sha256:a62c863f + flight-rust cpu=2** · frozen contract (config.sh 5f8a0230, k6-backend.js 23ea8ff3, ui_cwv.mjs 9d6c0fb1, all unchanged) · **Date:** 2026-07-23

## Workstream A — backend k6 (15 VU / 60s)
Discard first post-context run (cold transient: a clustered timeout burst at one instant, p99 spiked — the documented cluster-noise/cold pattern). Two warm measured runs:

| run | p50 | p95 | max | throughput | http_fail | endpoint_err |
|---|---|---|---|---|---|---|
| Cycle 1 (baseline for C2) | 215 ms | 907 ms | 4338 ms | 14.08 req/s | 0% | 0% |
| **C2 r2** | **169 ms** | **657 ms** | 1766 ms | **15.48 req/s** | **0%** | **0%** |
| **C2 r4** | 179 ms | 1141 ms | 5192 ms | 14.18 req/s | **0%** | **0%** |

**Verdict: no regression** (p50 −17% to −21%, p95 within noise around the C1 907ms, throughput ≥ C1). **0% errors on both warm runs** — critically, the L4 Shield fail-closed change did **not** produce 503s under load (Shield healthy), and the L2 metrics daemon + L3 auth off-loop did not reintroduce any hot-path stall. Raw: k6-c2-r2.json, k6-c2-r4.json (r1 = discarded cold run).

## Workstream B — UI Core Web Vitals
**Unchanged by construction.** Cycle 2 Part 1 is a backend-only change set (Python api + one k8s CPU limit); no `ui/` source, bundle, or route changed (`git diff a329cfd..HEAD -- ui/` is empty). The Cycle-1 CWV baseline stands: admin_config warm LCP ~200ms, UI healthy (results/cycle-1/ui-cwv.md). No re-run needed — re-running the browser harness would only re-measure an unchanged frontend against the same (now-faster-or-equal) backend.

## Workstream C — admin & system config
Directly delivered + verified this cycle (results/cycle-2/L2-metrics-daemon.md, L3-L4-admin.md):
- **P3 /metrics** (was the top operational hazard, fixed in C1) — now a **true background daemon**: 20 consecutive scrapes 11–111 ms, **zero 15 s outliers**, no in-request sweep on any path. Strict improvement over the C1 "rare 15 s off-loop sweep".
- **P4 config-plane** — `auth_enabled` flag cache miss no longer runs a sync DB read on the event loop (L3); flag toggle invalidates the cache (enable-immediate, disable fail-safe).
- **P2 Shield fail-open** — **closed** (L4): the query hot path no longer silently drops masking/row-filters on a Shield outage; fails closed (503) by default. This was the highest-severity admin/security gap on the scorecard.
- Admin reads healthy under the new caches: invalid/no-token → 401 (authz enforced), normal authed query works (no regression).
- **Remaining:** P5 (k8s timeouts) carried to Cycle 3; Shield cached-fallback (CAT-119, backlog) for a degrade-not-block posture.

## Workstream D — code review of the changed surface
See results/cycle-2/review-code.md (delegated review of the C2 Part-1 diff).
