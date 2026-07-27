# Appendix — Provisioning path map (full detail, Round 0)

Companion to `baseline.md`. All references at branch-point of
`fix/runtime-provisioning`, 2026-07-25.

## Create path (synchronous, inside the HTTP request)

| # | Action | Location | Failure behavior |
|---|---|---|---|
| 0 | Mint bootstrap token + encrypt | `provisioner.py:905-906` | — |
| 1 | DB INSERT, status `pending` | `repository.py:108-156` | 500, no row |
| 2 | Audit log | `provisioner.py:937-948` | — |
| 3 | status → `provisioning` | `provisioner.py:952-955` | — |
| 4 | `ensure_namespace` | `provisioner.py:966` | hard fail → error + namespace cleanup |
| 5 | Quota/LimitRange/NetworkPolicy | `provisioner.py:972-989` | **swallowed** |
| 6 | TLS secret copies | `provisioner.py:994-1016` | **swallowed** |
| 7 | Registry pull-secret copy | `provisioner.py:1020-1027` | **swallowed** → guaranteed ImagePullBackOff |
| 8 | Token Secret | `provisioner.py:1034-1039` | hard fail |
| 9 | PVC | `provisioner.py:1040-1045` | hard fail |
| 10 | Packages ConfigMap | `provisioner.py:1048-1058` | hard fail |
| 11 | Lake credential mint | `provisioner.py:1063-1065` | fail-soft (`:398-400`) |
| 12 | Model virtual key mint (HTTP, 15s) | `provisioner.py:1072-1077` | fail-soft (`:460-462`) |
| 13 | Env-var injection CM+Secret | `provisioner.py:1088-1090` | `EnvVarError` hard; others fail-soft (`:323-330`) |
| 14 | Deployment+Service+SSH+Ingress | `provisioner.py:1135-1140`, `k8s_client.py:648-908` | hard fail |
| 15 | status stays `provisioning`, msg "Workload created; pulling image" | `provisioner.py:1142-1147` | — |

Pod spec: image from Container row (tag rewritten if pinned build), pull policy
`Always`, pull secret `forgejo-registry`, requests==limits (Guaranteed), PVC →
`/home/workspace`, `fsGroup: 1000`. Probes identical for all runtimes:
startup TCP `app_port` 3s×60; readiness TCP 5s×3; liveness only when
`app_health_path` set (apps only). Init containers: `install-packages`
(python:3.12-slim, uv pip → `/home/workspace/.packages`) and `clone-repo`
(alpine/git → PVC), both without timeouts.

## Status transitions

```
pending ──(create, ms later)──► provisioning ──(readyReplicas>0; reconciler 60s
   │                                │            or GET /runtimes/{id})──► ready
   │ (orphan if process dies)       │                                       │
   ▼                                │ (no deadline — can sit forever)       │
 [stuck]                            ▼                                       ▼
                          error ◄──(hard create failure)          stopping → stopped
                            ▲                                               │
                            └──(crash detect; only from ready/starting)     │
 stopped/error ──/start──► starting ──(ms later)──► provisioning ──► ready  │
 terminating ──► terminated ◄──(reconciler: namespace missing)◄─────────────┘
```

## The 22 silent stall points

1. `pending` orphan (process dies between INSERT and `provisioning` update) — nothing sweeps `pending`.
2. **`provisioning` forever — no deadline of any kind.**
3. ImagePullBackOff → internal phase `"pulling"` (= healthy pull), phase not exposed (`provisioner.py:1861-1862`).
4. First-boot CrashLoopBackOff never detected (gate `status ∈ (READY, STARTING)`, `provisioner.py:1633-1638`).
5. PVC Pending / Longhorn mount failure never inspected.
6. FailedScheduling / insufficient capacity never read (no Events API use).
7. CreateContainerConfigError falls into catch-all `"pulling"` (`provisioner.py:1866`).
8. Hung `clone-repo` init container (no timeout; empty Forgejo PAT silently produces token-less URL — BFF `instances.py:110-111`).
9. Hung `install-packages` init container (no timeout/limits).
10. Model-key mint fail-soft → ready runtime with no model creds (`provisioner.py:460-462`).
11. Lake-key mint fail-soft → same (`:398-400`).
12. Env-var injection non-EnvVarError fail-soft → system env only (`:323-330`).
13. Swallowed Quota/NetworkPolicy/TLS/registry-secret failures (`:972-1027`).
14. `ready` without reachability (TCP probe only; ingress/TLS never verified).
15. List endpoint never reconciles; UI polls list every 5s → 60s perceived hang (`runtimes.py:50-83`, `provisioning-panel.tsx:317`).
16. Reconciler silently disabled (startup wrapped in try/except warning; interval=0 → off).
17. Reconciler starvation (serial sweep in API event loop, 60s cadence).
18. Per-workspace reconcile errors logged at `debug` (`reconciler.py:155`).
19. 30s TimeoutMiddleware cuts create response while server continues (`api/middleware/timeout.py:25`).
20. No `ready` event ever published (SSE consumers can't learn readiness).
21. Batch agent marked `ready` at submission before Job runs (`provisioner.py:1130-1133`).
22. **Transient Deployment-read miss flips `provisioning` → `stopped`** ("Workload not found in cluster", `provisioner.py:1616-1624`) — permanent wedge; `stopped` is skipped by reconciler.

## Resume vs create asymmetries (from `start_workspace`, `provisioner.py:1200-1385`)

- Image pinning (`runtime_version_id`) silently lost on resume (`:1227`).
- Agent runtimes resume onto `instance` model-key tier (`:1336-1338`).
- Batch-agent branch absent → resume builds a Deployment, not a Job.
- Failure leaves namespace + PVC in place, status `error` (`:1366-1372`).
- **Deployment uses default RollingUpdate + RWO PVC** → every image change /
  spec update / re-provision surges a pod that can never mount (live wedge
  specimens in `results/round-0/live-specimens.md`).

## BFF / UI path

- BFF proxies with 60s timeout (`services/workspaces/app/routes/instances.py:37`).
- "Resume" is a BFF alias for `/start` (`instances.py:144-150`).
- Forgejo `ensure_user`/`mint_managed_pat` failures silently yield empty git
  token → token-less clone URL (`instances.py:106-111`).
- Agent wake polls DB 2s×90s but only the 60s reconciler writes `ready` →
  spurious 503 "agent did not wake in time" (`services/compute/agents.py:34,164`).
