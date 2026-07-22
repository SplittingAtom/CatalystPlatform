# Operator Runbook — Performance & Scaling

Capabilities and tunables added by the perf work (Cycles 0–3). See
[../perf/final-report.md](../perf/final-report.md) for the measured outcomes.

## Compute is horizontally scalable
`k8s/system/compute.yaml` runs **3 replicas**. Requests load-balance across them
(each process has its own Python GIL → real parallelism). Scale further with:

```bash
sudo kubectl scale deployment/compute -n catalyst --replicas=<N>
```

**Reconciler safety:** the background reconciler runs on **only one replica per
tick**, gated by a Postgres advisory lock (`pg_try_advisory_lock`,
`core/compute/reconciler.py`). No duplicate stop/delete/hibernate actions when
scaled. Verify only one pod sweeps:

```bash
for p in $(sudo kubectl get pods -n catalyst -o name | grep compute); do
  echo "$p: $(sudo kubectl logs $p -n catalyst --since=90s | grep -c 'compute reconcile') sweeps"
done
```

**Connection budget:** each replica opens up to `DB_POOL_MAX` (default **12**) app-DB
connections. Keep `replicas × DB_POOL_MAX + other services < Postgres
max_connections` (100). Current: 3×12 + ~25 others ≈ 61.

## Metrics with multiple replicas
Prometheus scrapes each compute **pod** (job `catalyst-compute`, `role: pod`
discovery on `app.kubernetes.io/name=compute`) — not the Service — so all replicas'
`catalyst_compute_*` gauges are collected. After scaling, confirm targets:

```bash
sudo kubectl exec deploy/compute -n catalyst -- python3 -c \
 "import urllib.request,json; d=json.load(urllib.request.urlopen('http://prometheus:9090/api/v1/targets')); \
  print([a['health'] for a in d['data']['activeTargets'] if a['labels'].get('job')=='catalyst-compute'])"
```
Expect one `up` per replica. Reconciler gauges appear on the current leader; use
`sum()` in dashboard queries across pods.

## Probe hardening
Compute has a `startupProbe` (up to 150 s) and liveness/readiness `timeoutSeconds: 8`.
Under heavy load a single replica's `/healthz` can still stall — the fix is to keep
≥3 replicas so per-pod load stays low. If pods restart under load, check:

```bash
sudo kubectl get events -n catalyst | grep -iE "compute.*Unhealthy|probe"
```

## Performance tunables (env on the compute Deployment)
| Var | Default | Effect |
|-----|---------|--------|
| `DB_POOL_MAX` | 12 | app-DB pool size per replica |
| `AUTH_USER_CACHE_TTL` | 30 | seconds the resolved user is cached in AuthMiddleware (0 disables); permission changes lag by this |
| `CAPACITY_CACHE_TTL` | 5 | seconds the cluster-capacity result is cached (landing tiles / SSE) |
| `RECONCILER_ADVISORY_LOCK_KEY` | 728041 | advisory-lock key for reconciler leader election |
| `COMPUTE_RECONCILE_INTERVAL_SECONDS` | 60 | reconcile cadence (0 disables) |

## UI polling
The Foundry app polls with a visibility-aware hook (`apps/workspaces/src/lib/
use-polling.ts`): **background tabs make zero requests**, and polls refresh
immediately when a tab returns to focus. Intervals: cluster tiles & sparklines
10 s, runtimes list 8 s, git badges 60 s.

## Re-running the benchmark (regression check)
```bash
cp scripts/bench/.env.example scripts/bench/.env   # set BENCH_EMAIL / BENCH_PASSWORD
BENCH_STAMP="$(date -u +%FT%TZ)" scripts/bench/run-all.sh <cycle>   # backend (k6)
node scripts/bench/ui-cwv.mjs <cycle>      # Core Web Vitals (Playwright)
node scripts/bench/ui-steady.mjs <cycle>   # steady-state request rate
```
Results land in `docs/perf/results/cycle-<N>/`. The contract is frozen
(`scripts/bench/config.sh`); the harness records git SHA + fixture + tool versions.

> **Known harness limit:** once the backend is fast, a single-laptop k6 client
> saturates its own TCP stack at high throughput — p50/p95 stay valid, p99/max/err
> become client artifacts. For high-throughput runs, execute k6 from an in-cluster
> pod.

## Still-open operability gaps (next work)
- **No default fleet quota** for dev runtimes (`core/compute/config.py` caps default
  `0`=unlimited) — a burst can exhaust the cluster with no rejection.
- **No compute alerting** — `deploy/catalyst/observability/alerts.yml` has no rules
  for reconciler stalls, provisioning failures, quota rejections, or crash-loops.
