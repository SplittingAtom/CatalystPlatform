# Runbook — Diagnosing a stuck or failed Foundry Runtime

Audience: operators. Covers the provisioning behavior shipped by the
runtime-reliability effort (branch `fix/runtime-provisioning`, 2026-07-25/26).
Background: `docs/reliability/baseline.md` (path map), `round-1.md` (fixes).

## How provisioning works (30-second version)

`POST /runtimes` provisions **synchronously inside the request**: namespace →
quota/netpol → secrets (TLS, registry pull, token) → PVC → lake + model key
mint → env inject → Deployment/Service/Ingress. Status: `pending` →
`provisioning` → `ready` when `Deployment.readyReplicas > 0` (TCP probe on the
Container's `app_port`; startup budget ~180s). Readiness is observed by the
in-process reconciler (60s tick, leader-elected) and opportunistically on
`GET /runtimes/{id}`. The UI grid polls the list endpoint, which does NOT
reconcile — a runtime can be ready up to ~60s before the grid shows it.

## The provisioning deadline (new)

`COMPUTE_PROVISIONING_DEADLINE_SECONDS` (default **600**, `0` disables). A
runtime still `pending`/`provisioning`/`starting` past the deadline flips to
`error` with the best-known cause. The clock starts at `last_started_at`
(resume) or `created_at` (create). The deadline is **paused while
`installing_packages`** runs (user requirements are legitimately unbounded).
`error` is recoverable: if the pod later becomes ready, the next reconcile
flips it back to `ready` and clears the message.

## status_message → cause → fix

| status_message contains | Meaning | Fix |
|---|---|---|
| `Image pull failing (ImagePullBackOff/ErrImagePull)` | Node cannot pull the runtime image from Forgejo | Check Forgejo up (`git.atom.splittingatom.io/v2/` should 401 anonymously, not refuse); check `forgejo-registry` secret exists in the workspace namespace; check the Container row's image tag exists. Rebuilds MUST push to `catalyst-containers` (deploy-compute-module.sh defaults there now) |
| `Container cannot start (CreateContainerConfigError…)` | Referenced Secret/ConfigMap missing (env injection objects) | `kubectl get cm,secret -n catalyst-ws-<slug>`; re-run start to recreate |
| `Pod is unschedulable — waiting for cluster capacity` | No node fits the cpu/mem request | Free capacity or lower the instance size; check node pressure/taints |
| `FailedMount` / `FailedAttachVolume` | Longhorn volume can't attach/mount. `already mounted or mount point busy` = stale globalmount on the node | Usually self-heals after detach lag (30–60s). If stuck: `kubectl get volumeattachment \| grep <pvc>`, delete the stale pod; worst case restart k3s on the holding node. See troubleshooting: compute1 DiskPressure history |
| `Workspace container crashed: … (exit N) after M restarts` | Entrypoint crash-looping (now detected on FIRST boot too) | `GET /runtimes/{id}/logs` or `kubectl logs -n catalyst-ws-<slug> deploy/ws-<slug>`. ttyd runtimes fail fast if their inner CLI is unresolvable (claude/opencode) |
| `Runtime did not become ready within Ns` (no cause suffix) | Probe never passed and nothing obviously failed | Check pod events + logs; likely the server never bound `app_port` — wrong `app_port` on the Container row is the classic |
| `Workload not found in cluster after Ns of provisioning` | Deployment vanished mid-provision (crashed create, external delete) | Re-run start; if repeated, check compute-service logs during create |

## Pod-event cheat sheet (kubectl side)

```
kubectl get pods -n catalyst-ws-<slug>                 # phase at a glance
kubectl describe pod <pod> -n catalyst-ws-<slug>       # events at the bottom
kubectl get events -n catalyst-ws-<slug> --sort-by=.lastTimestamp | tail
```
- `Init:0/1` + old pod still Running → pre-fix RollingUpdate wedge; new
  Deployments use `Recreate` (verify: `kubectl get deploy -n … -o
  jsonpath='{.items[0].spec.strategy.type}'`). Pre-existing runtimes converge
  on their next stop/start.
- `ContainerCreating` >2 min → almost always volume attach/mount; see events.

## Readiness contract per runtime type

| Runtime | Ready means | Caveat |
|---|---|---|
| jupyterlab (8888) | TCP :8888 (jupyter serving) | token auth; Open URL appends `?token=` |
| code-server (8080) | TCP :8080 | `--auth=none` by design; protection = slug obscurity + platform access control |
| claude-code (7681) | TCP :7681 = ttyd up | Entrypoint verifies `claude` resolves BEFORE starting ttyd (fail-fast → CrashLoop → surfaced). A green status = working terminal since the 2026-07-26 image |
| opencode-tui (7681) / opencode-web (4096) | TCP on the mode's port | Same fail-fast guard for `opencode` |

## Known environmental failure modes (documented, not code-fixable here)

- **Stale Longhorn globalmount** (`mount point busy` with no other pod) —
  node-level; now *visible* via FailedMount surfacing + deadline error instead
  of an infinite silent wedge. Remediate per the FailedMount row above.
- **compute1 DiskPressure** from Docker build cache — stalls pulls cluster-wide
  (see memory/troubleshooting); `docker system prune` + restart k3s.

## Bench harness (reproduce any of this)

`scripts/bench/provision-reliability/harness.py` — run on compute1:
```
CATALYST_EMAIL=… CATALYST_PASSWORD=… python3 harness.py \
  --runtimes jupyterlab,claude-code,code-server,opencode-tui,opencode-web \
  --attempts 20 --deadline 300 --out /tmp/bench          # create pass
… --attempts 10 --mode lifecycle --out /tmp/bench-lc     # + stop/start/ready
```
Self-cleaning (deletes runtimes AND purges retained volumes). Strict Ready =
API `ready` + the ingress endpoint answering from the runtime itself.
