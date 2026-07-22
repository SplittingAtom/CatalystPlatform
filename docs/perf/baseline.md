# Catalyst Foundry — Performance & Operability Baseline (Cycle 0)

**No changes made in Cycle 0.** This report measures the platform as it exists at
git `4767ef1` (branch `perf/cycle-0`), freezes the benchmark contract, and ranks
the bottlenecks that Cycles 1–3 will attack. Every number is copied from tool
output; cold-start artifacts are explicitly excluded.

- Benchmark contract + harness: [`scripts/bench/README.md`](../../scripts/bench/README.md) (one-command `run-all.sh`)
- Raw results: [`results/cycle-0/`](results/cycle-0/)
- Full reviews: [operability](reviews/A-operability.md) · [UI/platform/models](reviews/B-ui-platform-models.md) · [backend code review](reviews/D-backend-code-review.md)

## Fixture (recorded `results/cycle-0/fixture.json`)
git `4767ef1` · 19 runtime rows (4 ready / 15 stopped) · 19 Foundry namespaces ·
4 nodes · 27 catalyst pods · k6 v2.1.0. Node CPU at run time ≈ 10 % (ample headroom).

---

## Executive summary

**The platform is fast when idle and collapses under mild concurrency — and the
cause is architectural, not resource-bound.** Endpoints that single-shot in
~70–420 ms degrade 10–20× under just 10–20 virtual users (list_runtimes p50
986 ms / **p95 8.0 s**; capacity p50 3.3 s / **p95 10.3 s**), while the node sits
at ~10 % CPU. The root cause is **blocking (synchronous psycopg) DB I/O executed
on a single-worker asyncio event loop**, compounded by **per-request httpx client
creation** and **sequential Prometheus fan-out**. The UI itself is lean (good lab
CWV), so the dominant user-perceived cost is this backend latency plus
steady-state polling/SSE fan-out — not first paint. Operability has three
High-risk gaps: no default fleet quota, no compute alerting, and single-node /
single-replica blast radius with Traefik/TLS footguns.

---

## Workstream A — Operability & K8s administration
Full scorecard: [reviews/A-operability.md](reviews/A-operability.md).
**High-risk:** (a) dev-runtime per-user/cluster caps default to `0`=unlimited
(`config.py:215`); (b) **zero** compute/Foundry alerting (`alerts.yml`);
(c) single-node control-plane SPOF (compute/api/prometheus/registry all
`replicas:1`) + Traefik HelmChartConfig-replace footgun. Reconciler is a serial
O(N) sweep, no retry/backoff/jitter, rollout runs 2 reconcilers with no leader
lock. Scorecard counts: **3 High · 12 Med · 5 Low.**

## Workstream B — UI performance
Static review + measured CWV: [reviews/B](reviews/B-ui-platform-models.md) ·
[results/cycle-0/ui/SUMMARY.md](results/cycle-0/ui/SUMMARY.md).
Lab CWV is **good** (LCP 88–300 ms, TBT 0–18 ms — lean CSR + skeletons) with one
defect: **P2 desktop CLS 0.125** (async-filled rows). The real cost is
steady-state: **P4 metrics modal opens 7 SSE streams + 7 seed requests, 2
renders/frame/stream**; per-instance pollers multiply (~20+ intervals on a busy
workspace, no `visibilitychange` pause); `getAllInstances()` fetched 3×; P2 N+1
`getProjects`/row. Everything is `"use client"` + `force-dynamic`, no code-split.

## Workstream C — Backend performance
Measured + root-caused: [results/cycle-0/backend/ANALYSIS.md](results/cycle-0/backend/ANALYSIS.md).

| Endpoint | VUs | rps | p50 | p95 | p99 |
|----------|-----|-----|-----|-----|-----|
| list_runtimes | 20 | 11.4 | 985.8 | **8006.7** | 8065.1 |
| list_workspaces | 20 | 10.2 | 1890.8 | 3394.4 | 4048.9 |
| capacity_native | 10 | 1.9 | 3359.0 | **10266.9** | 10268.7 |
| capacity_named | 10 | 2.0 | 3245.3 | 9799.0 | 9800.2 |
| runtime_series | 20 | 7.0 | 1852.7 | 8238.2 | 8254.8 |
| api_health (no-auth) | 20 | 47.0 | 413.0 | 738.9 | 939.7 |

Root cause: **blocking sync DB on the async loop** (`repository.py:182`
`list_workspaces_for_user` is sync, called from async handlers) + **single
uvicorn worker / 1 replica** (compute cmd has no `--workers`) + **new
`httpx.AsyncClient` per request** + **8-way sequential Prom fan-out** in capacity.

## Workstream D — Code & platform review
Full findings: [reviews/D-backend-code-review.md](reviews/D-backend-code-review.md)
(backend) + [reviews/B](reviews/B-ui-platform-models.md) (models + platform).
**Critical/High:** C1 `?all=true` GBAC escape (any user reads every tenant's
Runtimes — also the #2 perf hotspot); H1 identity-collision impersonation; H2 SSE
tenant event leak; H3 missing project-membership authz; Models: blocking
`urllib` on the gateway hot path. Platform: Traefik replace footgun, models
adapter `:latest`, no PDBs/securityContext on models workloads.

---

## Master ranked bottleneck list (impact × effort)

| # | Bottleneck | Area | Impact | Effort | Cycle |
|---|-----------|------|--------|--------|-------|
| **1** | Blocking sync DB on async loop + single uvicorn worker/replica → concurrency collapse | backend | **Very High** | Low–Med | **1** |
| **2** | Per-request `httpx.AsyncClient` (no pooling) BFF→compute & →Prom | backend | High | Low | **1** |
| **3** | Sequential 8-way Prom fan-out in capacity (`cluster_capacity`) | backend | High | Low | **1** |
| **4** | `?all=true` GBAC escape + unfiltered list query (C1) — perf + security | backend/sec | High | Med | **1** |
| 5 | P4 metrics modal: 7 SSE streams + 7 seed reqs + 2 renders/frame/stream | ui | High (steady-state) | Med | 2 |
| 6 | Per-instance poller multiplication (no shared timer / no `visibilitychange`) | ui | Med–High | Med | 2 |
| 7 | `getAllInstances()` ×3 + P2 N+1 `getProjects` + P2 CLS 0.125 | ui | Med | Low–Med | 2 |
| 8 | No default fleet quota; no compute alerting; reconciler not rollout-safe | operability | High (reliability) | Low–Med | 3 |
| 9 | Reconciler serial O(N) sweep + double pod-metrics fetch; capacity not cached | backend/ops | Med (at scale) | Med | 3 |
| 10 | Models gateway blocking `urllib` callback on hot path | models | Med | Low | 3 (if time) |

### Cycle plan
- **Cycle 1 — backend concurrency (#1–4):** offload/parallelize the request path
  so p95 stops collapsing under load. Target metrics: every backend-endpoint
  p50/p95/p99 + rps; expect the largest wins on list_runtimes, capacity_*, series.
- **Cycle 2 — UI steady-state (#5–7):** multiplex SSE, shared paused pollers,
  dedupe fetches, fix P2 CLS. Target: SSE stream count, requests/page, P2 CLS.
- **Cycle 3 — operability & reconciler (#8–9):** default caps, compute alerts,
  rollout-safe + concurrency-bounded reconciler, cached capacity. Target:
  operability scorecard High count, reconciler k8s-calls/sweep, capacity p95.

Each cycle: spec → tickets → implement (one lever at a time, regression-tested) →
re-run the frozen harness → keep only measured wins, revert the rest.
