# Cycle 0 Backend Baseline — Analysis

Fixture: git `4767ef1`, 19 runtime rows (4 ready / 15 stopped), 4 nodes, 27 pods.
Tool: k6 v2.1.0, 30 s window, 12-req warm-up. Light=20 VUs, Heavy(capacity)=10 VUs.

## Measured (raw — `summary.txt`/`summary.csv`)

| Endpoint | VUs | rps | err | p50 | p95 | p99 | max |
|----------|-----|-----|-----|-----|-----|-----|-----|
| list_runtimes | 20 | 11.4 | 0% | 985.8 | 8006.7 | 8065.1 | 8083.7 |
| list_workspaces | 20 | 10.2 | 0% | 1890.8 | 3394.4 | 4048.9 | 4601.5 |
| capacity_native | 10 | 1.9 | 0% | 3359.0 | 10266.9 | 10268.7 | 10268.7 |
| capacity_named | 10 | 2.0 | 0% | 3245.3 | 9799.0 | 9800.2 | 9800.3 |
| runtime_series | 20 | 7.0 | 0% | 1852.7 | 8238.2 | 8254.8 | 8276.7 |
| api_health (no-auth) | 20 | 47.0 | 0% | 413.0 | 738.9 | 939.7 | 1114.8 |

Single-shot warm latencies for the same endpoints were ~70–420 ms. The 10–20×
degradation under only 10–20 VUs, with p50≪p95 (e.g. 986→8007 ms), is **request
queuing**, not per-request compute cost.

## Root cause (code + deploy evidence)

1. **Blocking DB I/O on the async event loop.** `core/compute/repository.py:182`
   `list_workspaces_for_user` is a sync `def` using `with self._get_cursor()`
   (blocking psycopg), called from `async def` handlers in
   `services/compute/runtimes.py`. Every DB-touching request blocks the single
   event loop, serializing concurrent requests. **Highest-impact lever.**
2. **Single uvicorn worker, single replica.** compute Deployment cmd is
   `python3 -m uvicorn services.compute.main:app --host 0.0.0.0 --port 8000` —
   no `--workers`; `replicas: 1`. workspaces-bff `replicas: 1`. One event loop
   per service, no cross-core parallelism. Node CPU ~10% → headroom unused.
3. **New `httpx.AsyncClient` per request.** BFF routes
   (`instances_global.py:24,63,142,217`, `clusters.py:25,39`) and
   `metrics_proxy._prom` (`:163`) open a fresh client (new TCP, no keepalive)
   every call → connection-setup overhead + churn under load.
4. **Sequential Prometheus fan-out.** `cluster_capacity` awaits 8 `_scalar`
   calls sequentially (`metrics_proxy.py:242-263`); `workspace_rollup` ~6. Each
   opens its own client. Explains capacity being the two worst endpoints.

## Cycle 1 candidate levers (attributable, mostly low-risk)
- **L1 — Multiply workers / offload blocking DB:** add `--workers N` to compute
  & bff (config only, no code) AND/OR wrap sync repo calls in
  `fastapi.concurrency.run_in_threadpool` (unblocks the loop even at 1 worker).
  Expected: collapse the p95 tail on every DB-touching endpoint.
- **L2 — Shared pooled `httpx.AsyncClient`** (module-level, with `limits`) in BFF
  + metrics_proxy. Expected: lower p50 on all proxied endpoints.
- **L3 — `asyncio.gather` the capacity scalars** + reuse one client. Expected:
  capacity p50 ~8×→~1×.
- **L4 — (from review C1) scope `?all=true`** so list_runtimes returns only
  visible rows (smaller payload + query) — perf + security.

Measure each lever independently where feasible so its contribution is attributable.
