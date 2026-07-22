# Operability & K8s-Administration Review (Workstream A)

_Cycle 0 baseline. Read-only review of `services/compute/*`, `core/compute/*`, `deploy/catalyst/*`, and the raw manifests the chart does not yet own (`k8s/system/{api,compute}.yaml`)._

## How the control loop actually runs (grounding)

- The reconciler is an `asyncio` task **inside the `catalyst-compute` pod** (started at `services/compute/main.py:104`, gated on `workspaces_enabled`), **not** the API pod. Default cadence 60 s, disable with `COMPUTE_RECONCILE_INTERVAL_SECONDS=0` (`core/compute/reconciler.py:55,58,388`).
- `catalyst-compute` is `replicas: 1` (`k8s/system/compute.yaml:35`) with **no `strategy: Recreate`** → default RollingUpdate `maxSurge 1`, so during any rollout **two compute pods (two reconcilers) run concurrently** for a few seconds. No leader election.
- Per loop, for **every** non-terminated workspace, work is **sequential** (`reconciler.py:110` `for ws in workspaces:` — no `asyncio.gather`). Each iteration issues ~3–5 serial k8s round-trips (`namespace_exists` → `refresh_workspace_runtime_status` → `read_workspace_deployment`, conditionally `read_ssh_nodeport`, `_detect_pod_crash`, `_derive_provision_phase`; if READY `runtime_health` → `read_workspace_pod`; if idle-eligible `workspace_pod_metrics` → `metrics.k8s.io`). Wall-clock scales O(N); a busy fleet can push a sweep past the 60 s interval.
- **No retries, no backoff, no jitter anywhere.** `k8s_client` is explicitly "No hidden retries" (`core/compute/k8s_client.py:12`). Every k8s call is wrapped in try/except that increments `stats["errors"]` and continues (`reconciler.py:113,142,228`) — resilient, but failures are only counted + debug-logged, never surfaced or alerted.
- Orphan cleanup runs every loop: one labelled `list_namespace` (`reconciler.py:339`) plus a full-table `SELECT slug,status FROM compute_workspaces` via `repository._get_cursor()` (private) (`reconciler.py:325-328`). Keys off `app.kubernetes.io/managed-by=catalyst-compute` + `catalyst.io/workspace-slug` — tolerates a namespace-**prefix** change but a **label**-scheme change silently leaks namespaces (no prefix fallback).
- **Drift is observed, not self-healed** for "should be running": a missing Deployment flips the row to STOPPED (`provisioner.py:1357`) rather than recreating the workload.
- `create_workspace` is **fully synchronous in the request path** (`workspaces.py:570`), running ~15 sequential k8s calls (`provisioner.py:900-1030`). No `BackgroundTasks`, no idempotency key; a gateway timeout mid-flow leaves a `provisioning`/`error` row.

## Operability Scorecard

| Surface | Works? | Gaps | Risk |
|---|---|---|---|
| Reconcile loop correctness | Yes | Serial O(N) k8s calls/loop; READY dev runtimes fetch pod state twice (`reconciler.py:151`+`:304`); no per-loop budget/duration metric | Med |
| Retry / backoff / herd control | Partial | Zero retry/backoff/jitter; RollingUpdate briefly runs 2 reconcilers, no leader lock → possible double stop/delete/hibernate during rollouts | Med |
| Drift & self-heal | Partial | Missing Deployment → STOPPED, never recreated; orphan cleanup single-keyed on labels | Med |
| Label-migration tolerance | Yes | Prefix-agnostic; a label-scheme change silently leaks namespaces | Low |
| Lifecycle (create/start/stop/hibernate/delete) | Yes | Create blocks the HTTP request through full k8s sequence; no idempotency key | Med |
| Quota / Design-Decision-5 | Partial | Caps count RUNNING only (`workspaces.py:466-536`); **`max_running_per_user`/`max_workspaces_per_user` default `0`=unlimited** (`config.py:215`) → dev fleet has **no per-user total cap by default**; no cluster-wide cap; no per-user override | High |
| NS guardrail application | Partial | ResourceQuota/LimitRange/NetworkPolicy applied best-effort — a quota-apply failure is swallowed and provisioning continues (`provisioner.py:906-923`) | Med |
| Admin fleet visibility | Partial | `list_runtimes(all=true)` is a flat list, no health/node/metrics; no admin runtime-detail stitching; no bulk force-stop; lifecycle events on Valkey with no queryable history | High |
| Capacity / landing tiles | Yes | `/capacity` = 8 **sequential, uncached** Prom `_scalar` queries (`metrics_proxy.py:242-252`); SSE re-runs all 8 every 7 s (`:370`); on Prom outage returns **zeros, not "unavailable"** (`_scalar`→0.0, `:199`) → tiles look healthy-empty | Med |
| Named-query metrics proxy | Yes | Fixed vocabulary, server-side GBAC label injection, no raw PromQL (`metrics_proxy.py:47-107`) — strong. `_prom` returns `{}` on failure (`:166`) so "no data" and "Prom down" are indistinguishable | Low |
| Per-runtime diagnosis (portal) | Yes | Good end-to-end for the **owner** (`runtimes.py:516`); non-owner operator needs `super_admin`; no admin-side aggregated detail view | Med |
| Alerting | Partial | **No compute/Foundry alerts at all** in `deploy/catalyst/observability/alerts.yml` | High |
| Helm umbrella — coverage | Partial | Only models + observability + apps-cert + compute-secrets Helm-managed; api/ui/compute-Deployment/postgres/supabase remain raw `k8s/` → operator runs two systems | Med |
| Helm — upgrade/rollback safety | Partial | Prometheus StatefulSet PVC has **no `helm.sh/resource-policy: keep`** (`prometheus.yaml:70-142`) → `helm uninstall` risks TSDB loss; no migration Jobs/hooks; no PDBs/HPA | Med |
| Helm — secrets | Yes | Never in tracked values; override/existingSecret pattern | Low |
| Smoke / helm test | Partial | `smoke/` is Model-Gateway-only; not wired as a `helm test` hook | Low |
| Node-pressure blast radius | Partial | compute1 control-plane SPOF; api+compute+prometheus+registry all single-replica; DiskPressure→eviction→wedge documented; no anti-affinity/PDB | High |
| Registry / Forgejo outage | Partial | Registry one Deployment, `imagePullPolicy: Always`; Forgejo down fails create/commit/deploy; neither alerted | Med |
| Traefik misconfig | Partial | `observability.traefik.valuesContent` HelmChartConfig **REPLACES** all Traefik values (`values.yaml:236-247`) — omitting `providers.kubernetescrd` breaks every cross-namespace IngressRoute | High |

## Prioritized admin / K8s-management improvements

1. **Default per-user + cluster-wide running cap for dev Runtimes** — S. Defaults `0`=unlimited (`config.py:215`); set non-zero + a fleet-total ceiling in `workspaces.py:466`.
2. **Add Foundry/compute alerting rules** — M. `alerts.yml` has zero compute coverage (reconciler error-rate/stall, quota rejections, provisioning failures, crash/`unstable`, metrics-server/kube-state-metrics down, Longhorn degraded, node NotReady, PVC exhaustion).
3. **Make reconciler rollout-safe** — S. `strategy: Recreate` on `k8s/system/compute.yaml:35` or a Postgres advisory lock.
4. **Guarantee ResourceQuota applied (fail-closed)** — S. `provisioner.py:906-923` swallows quota/netpol failures.
5. **Cache `/capacity` + distinguish "Prom down" from zero** — S. `metrics_proxy.py:236-263`, `_scalar` returns 0.0 on failure (`:199`).
6. **Admin fleet/runtime-ops view** — M. Stitch status+health+node+events across owners; admin bulk stop/reassign.
7. **Protect Prometheus TSDB PVC on Helm ops** — S. add `helm.sh/resource-policy: keep` (`prometheus.yaml:70-142`).
8. **Move create off the request path (async provision + idempotency key)** — M. `workspaces.py:570`, `provisioner.py:900-1030`.
9. **Concurrency-bound the reconcile sweep + duration/last-success gauge** — M. `reconciler.py:110`.
10. **Harden the Traefik HelmChartConfig footgun** — S. CI/`helm test` assertion that rendered config keeps `allowCrossNamespace: true` + metrics.

**Three High-risk clusters:** (a) no default fleet quota for dev runtimes, (b) no compute alerting, (c) single-node/single-replica control-plane blast radius + Traefik/TLS footguns.
