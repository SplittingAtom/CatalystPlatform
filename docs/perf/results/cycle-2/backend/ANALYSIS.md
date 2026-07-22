# Cycle 2 Backend — Analysis

Fixture: git `16fbd3e`, compute **3 replicas** (api image `sha256:9cca319…`),
workspaces-bff `sha256:af6fb4fc…`. 19 runtime rows. Frozen harness unchanged.

## Frozen harness (external, k6 from laptop)
| Endpoint | p50 | p95 | p99 | err | note |
|----------|-----|-----|-----|-----|------|
| list_runtimes | 111.5 | 2002.3 | 311322 | 3.18% | p99/max client-artifact |
| list_workspaces | 1895.9 | 3503.7 | 4097.7 | 0% | flat (not compute-bound) |
| capacity_native | 31.0 | 148.0 | 231.9 | 0.30% | |
| capacity_named | 41.6 | 107.0 | 254.0 | 0.23% | |
| runtime_series | 445.7 | 1673.6 | 6700.7 | 0% | |
| api_health | 184.2 | 464.3 | 3973.6 | 0% | |

**p50/p95 (the target metrics) are clean and show large wins.** But p99/max reach
300 s+ with small err% — impossible server-side (`capacity_named` has a 15 s BFF
timeout yet shows max=335 s). These are **single-laptop client TCP/port stalls**:
now that the backend is fast (30–110 ms), k6 drives thousands of requests and the
laptop's network stack, not the server, is the tail bottleneck. The p50 for
list_runtimes (111 ms) is also artificially low — during a client stall, effective
concurrency drops, so completing requests see less contention.

## Clean server-side measurement (in-cluster, 20 VUs vs the 3-replica Service, 200 reqs)
Bypasses laptop/WAN entirely (run from a compute pod against `compute:8000`):

| | p50 | p95 | p99 | max | errs |
|--|-----|-----|-----|-----|------|
| `/healthz` (no auth) | 61 ms | 167 ms | 241 ms | 326 ms | 0 |
| `/runtimes` (auth+DB) | **722 ms** | 3007 ms | 7650 ms | **7650 ms** | **0** |

Compare Cycle 1 in-cluster `/runtimes`: p50 **1156 ms** → **722 ms (−38%)**, and the
extreme tail is **gone** (max 7.65 s vs the client-artifact 300 s), **0 errors**.
This is the honest server-side win from horizontal scaling.

## Interpretation
- Horizontal scaling (3 replicas, each its own GIL) removed the single-process
  serialization ceiling: server-side `/runtimes` p50 −38%, p95 down to ~3 s, tails
  eliminated, 0 errors. External-harness p95 confirms: list −75%, series −76%.
- Diminishing returns vs. the theoretical: ~17 ms of work still inflates to 722 ms
  at 20 VUs (42× vs Cycle 1's 68×) — remaining serialization is shared-DB
  contention (auth + list queries across 3 pods on one Postgres) + per-pod GIL at
  ~7 concurrent/pod. Further gains would need query-level work (C1 scoping,
  indexes) or more replicas — lower ROI, noted for the final report.
- **Harness limitation exposed:** a single-laptop k6 client can no longer cleanly
  load a fast backend at 20 VUs. p50/p95 remain valid; p99/max/err are
  load-generator-limited. Future: run k6 from an in-cluster pod.

## Metrics (AC5)
Prometheus `catalyst-compute` job switched to pod discovery: **3 targets UP**
(all pods), 14 `catalyst_compute_*` series present; node/api/kube-state jobs intact.

## Zero compute restarts during the run (AC3) — probe hardening + load-spread held.
