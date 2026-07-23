# Demos & Soak — Frozen Baseline (Cycle 0)

**SHA `cf4003d`** · captured 2026-07-22 · contract `docs/demos/contract.md` v1.0.0
Raw output: `docs/demos/results/baseline-idle/` (backend-summary.{txt,csv},
event-metrics.env). System under test: `feat/agent-runtime-headless` code
deployed live (event-driven platform: Reactions dispatcher + headless agents).

This is the **idle / current-load** baseline — no demo generators running yet
(2 leftover Reactions from manual testing are **disarmed**; 0 agents in flight).
Every demo's delta is measured against these numbers.

## Cluster (idle)

| | value |
|---|---|
| node CPU busy | **10.4 %** |
| node mem used | **23.0 %** |
| workspace pods | 2 · runtimes: ready=1, stopped=18 |
| SSE connections | 0 · active gateway keys | instance=1 (no agent keys idle) |

Plenty of headroom — the platform is idle-quiet. The demos test how event-driven
agent load consumes it.

## Event-driven path (idle) — `event-metrics.env`

| metric | idle value |
|--------|-----------|
| `events_all_xlen` | 720 |
| stream lengths | events:models=169, events:system=139, events:auth=66, events:query=30, agents:results=3, events:catalog=2, rest 0 |
| `events_published_per_s` | ~0.12 (ambient) |
| `drain_group_lag` (events:all → durable log) | **0** (durable log fully caught up) |
| `agent_active_runs` / `agents_in_flight` | 0 / 0 |
| `spawn_provision_p95_s` | 0 (no recent provisions) |
| `quota_rejections` | 0 |
| `events_publish_errors` | 0 (`na`) |
| `reactions_by_status` | disarmed=2 |

`na` for `models_events_per_min`, `agent_run_p95_s`, `agent_active_runs` = no
active series in the idle window (idle-zero, not missing).

## Backend (k6, frozen 6-endpoint contract, 20/10 VUs × 30s)

| endpoint | rps | err | p50 | **p95** | p99 | max |
|----------|-----|-----|-----|---------|-----|-----|
| list_runtimes | 16.1 | 0% | 510 | **6108** | 7379 | 8159 |
| list_workspaces | 10.6 | 0% | 1848 | **3454** | 3987 | 4907 |
| capacity_native | 84.2 | 0% | 57 | **170** | 313 | 6403 |
| capacity_named | 76.6 | 0% | 65 | **158** | 407 | 6835 |
| runtime_series | 27.2 | 0% | 324 | **2694** | 6853 | 7992 |
| api_health | 47.7 | 0% | 394 | **713** | 891 | 988 |

(ms unless noted. Raw k6 JSON per endpoint in `results/baseline-idle/…` via the
perf tree `docs/perf/results/cycle-demos-baseline/backend/`.)

### ⚠️ Baseline observation (candidate Cycle-1 review item)

The compute-proxied list path (`list_runtimes` p95 **6108ms**, `list_workspaces`
**3454ms**, `runtime_series` **2694ms**) and even `api_health` (**713ms**) are
**materially higher than the perf/cycle-3 finals** (list_runtimes ~2002, runtime_
series ~1674). The Prometheus-fan-out `capacity_*` endpoints are unchanged (~160ms
p95, good). Between perf/cycle-3 and now, compute gained the **Reaction dispatcher
+ agent-runtime reconciliation** background loops (per-replica, every 1s) and the
headless-agent code paths. **Hypothesis:** the dispatcher/reconciler DB polling
(3 replicas × 1s) and/or added per-request work regressed the list path; or it's
single-laptop k6 client-side tail (perf notes: p99/max become client TCP
artifacts). **Action:** confirm in Demo-1 review with in-cluster attribution
(healthz vs list under load) before attributing to the event-driven additions.
Frozen here so the demos measure deltas honestly against it — **not** silently
corrected.

> **RESOLVED (Demo 1 step 4, SHA `c403dc5`):** in-cluster attribution shows
> `compute:8000/runtimes` serves in **~40 ms** (`healthz` ~8 ms) vs 6.1–6.8 s on
> the laptop→Traefik→BFF path at 20 VUs — a ~150× gap that is the **single-laptop
> k6 client/edge artifact**, not the backend or the event-driven additions (the
> perf/cycle-3 note predicted exactly this). The dispatcher leader-gate (WS
> f11d7171) was landed as a genuine efficiency fix regardless. See
> `docs/demos/demo1.md` §Step 4 + `results/demo1-leadergate/in-cluster-attribution.txt`.
> The frozen numbers above stay as-is (they measure the full client→edge→backend
> path); a future cycle could add an in-cluster k6 lane for true backend p95.

---
Baseline is FROZEN. Do not re-capture on a changed contract; deltas reference this.
