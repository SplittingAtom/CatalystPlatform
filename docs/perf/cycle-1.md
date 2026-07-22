# Cycle 1 Report — Backend Concurrency

Branch `perf/cycle-1` · deployed api image `sha256:76bf8a03…` (compute) +
workspaces-bff `sha256:d225b25…` · spec [cycle-1-spec.md](cycle-1-spec.md)
(Hadron 8fad8dc6). Frozen harness unchanged. Raw: [results/cycle-1/](results/cycle-1/).

## What changed (levers)
| Ticket | Change | Files |
|--------|--------|-------|
| T1 | Offload blocking sync DB to `run_in_threadpool` in compute hot reads + `DB_POOL_MAX` 10→20 | `services/compute/runtimes.py`, `metrics_proxy.py`, `k8s/system/compute.yaml` |
| T2 | Shared pooled `httpx.AsyncClient` for Prometheus (`_prom`) | `services/compute/metrics_proxy.py` |
| T3 | `asyncio.gather` + 5 s TTL cache in `cluster_capacity` (+`workspace_rollup`) | `services/compute/metrics_proxy.py` |
| T4 | Shared pooled `httpx.AsyncClient` for BFF compute-proxy routes | `services/workspaces/app/http_client.py` + 5 routers |
| T5 | Cache resolved user in `AuthMiddleware` (30 s TTL) | `api/middleware/auth.py` |

## Delta table (frozen harness, 20/10 VUs, clean run @ compute 0 restarts)
| Metric | Baseline (C0) | Cycle 1 | Δ p50 | Δ p95 | Verdict |
|--------|---------------|---------|-------|-------|---------|
| capacity_native p50/p95 | 3359 / 10267 | **281 / 444** | −92% | −96% | **KEEP** (AC3 ✅) |
| capacity_named p50/p95 | 3245 / 9799 | **289 / 458** | −91% | −95% | **KEEP** (AC4 ✅) |
| runtime_series p50/p95 | 1853 / 8238 | 1099 / 7086 | −41% | −14% | KEEP (AC2 ✗) |
| api_health p50/p95 | 413 / 739 | 197 / 561 | −52% | −24% | KEEP |
| list_workspaces p50/p95 | 1891 / 3394 | 1911 / 3405 | +1% | 0% | flat |
| list_runtimes p50/p95 | 986 / 8007 | 1419 / 8120 | +44% | +1% | KEEP w/ caveat (AC1 ✗) |

All endpoints err=0%. (An earlier T1–T5 run showed catastrophic tails — traced
to the single compute worker **crash-looping** under sustained load: the
liveness/readiness probe (`/health`, 5 s timeout ×3) times out when the GIL-bound
worker saturates → pod restart → hung requests. Re-run on a fresh pod is the
clean result above. **This fragility is a Cycle-2 target.**)

## Acceptance criteria
- **AC3 (capacity_native p50≤800 & p95≤3000): PASS** — 281 / 444.
- **AC4 (capacity_named p50≤800): PASS** — 289.
- **AC1 (list_runtimes p95≤1500): FAIL** — 8120.
- **AC2 (runtime_series p95≤1500): FAIL** — 7086.
- **AC5 (no p50/error regression): PARTIAL** — err stayed 0%; list_runtimes p50 regressed +44%.
- **AC6 (tests + regression coverage): PASS** — all compute/BFF tests green; 4 new
  regression tests (`test_perf_cycle1_offload.py`, `test_auth_user_cache.py`).
  (One pre-existing unrelated failure: `test_agent_type_not_yet_available`, stale
  since v1.4 Agent went live — fails on baseline too.)

## Root-cause finding (the pivot of this cycle)
The baseline assumed the collapse was event-loop blocking by the sync repo call.
**In-cluster attribution disproved that:**
- compute `/healthz` (no auth/DB) @ 20 VUs: p50 **78 ms**.
- compute `/runtimes` (auth+DB) @ 20 VUs: p50 **1489 ms** → **1156 ms** after T5.
- Component timings (single-thread): validate_token 0.2 ms, get_user 5.4 ms,
  feature_flag 3.3 ms, list_query 7.8 ms — **~17 ms of real work** that becomes
  1156 ms under 20 concurrency.

Nothing is CPU-saturated (compute ~0.47 cores, DB ~0.38, BFF idle). The 68×
inflation is **GIL serialization in a single worker process**: DB/network I/O
parallelizes (threads release the GIL) but all Python object-building /
serialization runs on one interpreter. **A single uvicorn worker cannot use the
idle cores.** T1's offload can't fix this at 1 replica (and increases concurrent
DB pressure → the list_runtimes p50 regression). T3 escaped it only because the
cache makes the work ~zero.

## Kept vs reverted
- **Kept:** T3 (decisive), T5 (series/health win + fewer per-request DB queries),
  T2/T4 (pooled clients; minor pool-contention risk under extreme rps noted),
  T1 (no win at 1 replica but architecturally required once scaled — retained as
  a Cycle-2 enabler, flagged for re-evaluation after scaling).
- **Reverted:** none. (T1 retained under caveat per above.)

## Re-ranked bottlenecks → Cycle 2
1. **[NEW #1] Single-process GIL ceiling + single-worker crash-loop under load**
   — the direct cause of list_runtimes/series collapse. Fix: horizontal scaling
   (multiple compute replicas / workers) **with** (a) reconciler leader-election
   (advisory lock — already drafted, stashed for C2), (b) pod-level Prometheus
   scrape for `catalyst-compute` (Service-target scrape breaks multi-replica
   metrics), (c) liveness/readiness probe hardening (startupProbe + tolerance).
2. capacity p99 tail (occasional 6–7 s) — cache-miss coincidence under load;
   consider stale-while-revalidate.
3. UI SSE/poller fan-out (deferred from original plan; now Cycle 3).

Cycle 2 targets bottleneck #1 (the biggest remaining lever by far).
