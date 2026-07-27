# Foundry Runtime Provisioning — Round 0 Baseline Report

Date: 2026-07-25 · Branch: `fix/runtime-provisioning` · Cluster: 4-node k3s
(compute1–4, 8 CPU / 16 GB each), Longhorn RWO default StorageClass, images in
Forgejo `git.atom.splittingatom.io/catalyst-containers` (authenticated pulls).

Scope: the four Development runtimes — **JupyterLab, Claude Code CLI,
VS Code Server (code-server), Opencode (tui/web)**.

---

## Workstream A — Provisioning path map

### Request → object

`POST /runtimes` (`services/compute/runtimes.py:208`) → real handler
`api/routes/workspaces.py:447` (`create_workspace`). Provisioning is **fully
synchronous inside the HTTP request** — no queue, no background task; the
reconciler only observes afterward. Initial status `pending` is set by the SQL
INSERT (`core/compute/repository.py:120`), flipped to `provisioning`
immediately (`core/compute/provisioner.py:952`).

Object creation order (`core/compute/provisioner.py:874-1160`,
`core/compute/k8s_client.py:902-908`):

```
Namespace → ResourceQuota/LimitRange/NetworkPolicy (fail-soft!) →
TLS secret copy (fail-soft) → registry pull-secret copy (FAIL-SOFT — a miss
guarantees ImagePullBackOff later) → token Secret → PVC → packages ConfigMap →
lake key mint (fail-soft) → model virtual key mint (fail-soft, 15s) →
env ConfigMap/Secret → Deployment + Service + SSH NodePort + Ingress
```

On any hard failure: status → `error`, whole namespace deleted, 500.

### Readiness contract

A runtime becomes `ready` when **`Deployment.status.readyReplicas > 0`**
(`provisioner.py:1655-1662`), which k8s derives from a **TCP-only readiness
probe on the Container's `app_port`** (`k8s_client.py:716-720`; startup probe
3s×60 ≈ 180s budget, `:711-715`). Identical for every runtime type. No HTTP
check, no ingress/TLS verification, no per-runtime contract.

Who observes readiness:
- background reconciler, **every 60s** (`reconciler.py:55`, in-process asyncio
  task, leader-elected);
- opportunistic refresh on `GET /runtimes/{id}` only
  (`api/routes/workspaces.py:637`). The UI grid polls the **list** endpoint,
  which never reconciles (`runtimes.py:50-83`) → users watch a stale grid until
  the next reconciler tick.

### Status machine

`pending → provisioning → ready → (stopping → stopped | error) →
starting → provisioning → …` plus `terminating → terminated`
(`models/compute.py:21-30`). `starting` is a phantom: `start_workspace` sets it
then overwrites with `provisioning` milliseconds later (`provisioner.py:1251`,
`:1374`).

### Timeouts — there is no provisioning deadline

Confirmed exhaustively: nothing sweeps `pending`/`provisioning`/`starting` by
age. A runtime that never passes its probe stays `provisioning` **forever**
with `status_message="Workload created; pulling image"`. The only deadlines
anywhere: startup probe (180s, k8s restarts the container and loops), agent Job
`activeDeadlineSeconds`, 15s model-key mint, 30s `TimeoutMiddleware` on the API
(cuts the client while the create keeps running server-side).

### Error surfacing — pod events are never read

No `list_namespaced_event` call exists. Mapping today:

| Condition | Surfaced? |
|---|---|
| ImagePullBackOff / ErrImagePull | **No** — internal phase `"pulling"`, same as healthy pull (`provisioner.py:1861`), and `provision_phase` is never exposed via API/UI |
| First-boot CrashLoopBackOff | **No** — crash detection gated on `status ∈ (READY, STARTING)` (`provisioner.py:1633-1638`); `STARTING` lives ms |
| PVC Pending / Longhorn mount failure | **No** |
| FailedScheduling / quota | **No** — phase `"scheduling"` forever |
| CreateContainerConfigError | **No** — catch-all `"pulling"` |
| OOMKilled / CrashLoop after ready | Yes → `"Workspace container crashed: …"` |

### Known silent stall points (22 found; full list in the path-map appendix)

Highest-impact: (1) no provisioning deadline; (2) invisible ImagePullBackOff;
(3) first-boot crash-loop undetected; (4) `refresh_workspace_runtime_status`
flips a slow-creating runtime to `stopped` on a transient Deployment-read miss
(`provisioner.py:1616-1624`) — permanent wedge; (5) fail-soft pull-secret copy;
(6) `RollingUpdate` strategy over an RWO PVC wedges every rollout (live
specimens: `results/round-0/live-specimens.md`); (7) init containers
(`install-packages`, `clone-repo` → github/Forgejo) have no timeout;
(8) fail-soft model/lake key mint boots runtimes without credentials silently.

---

## Workstream B — Construction scorecard (the four targets)

| Runtime | Image | Entrypoint | Readiness contract | Injection | Verdict |
|---|---|---|---|---|---|
| **JupyterLab** | `python:3.12-slim` + jupyterlab; assets outside PVC — clean | `set -e`, sshd, `exec gosu … jupyter lab --port 8888 --ServerApp.token=$WORKSPACE_ACCESS_TOKEN` | TCP :8888 — acceptable (HTTP `/api` would be stricter) | Only runtime that gets `WORKSPACE_ACCESS_TOKEN` (`provisioner.py:79`); token missing → **unauthenticated** silently | **Keep, minor**: HTTP probe path `/api`; pin version |
| **Claude Code CLI** | `debian:bookworm-slim` + Node22 + ttyd 1.7.7; CLI copied to `/opt/claude-code` (PVC-safe) | sshd, then `exec … ttyd --port 7681 --writable bash -lc "claude"` | TCP :7681 — **lies**: ttyd binds instantly and keeps serving even when the inner `claude` died | **BROKEN PATH**: `bash -l` re-assigns PATH from `/etc/profile` (drops `/opt/claude-code`); the compensating `.bashrc` append is on the PVC-shadowed home and never sourced by `bash -lc` → `claude: command not found` inside the terminal. `.bashrc` also grows every restart | **Change**: absolute path or `/etc/profile.d/`; readiness = ttyd-up is acceptable *if* inner cmd verified at start |
| **VS Code Server** | `python:3.12-slim` + unpinned `code-server.dev/install.sh`; no `catalyst_lake.py` | sshd, then `exec … code-server --bind-addr 0.0.0.0:8080`; `--auth=none` in practice (token never injected — dead branch) | TCP :8080 — acceptable (`/healthz` exists, unused) | `WORKSPACE_ACCESS_TOKEN` never injected (by design today) | **Keep, minor**: pin version; probe `/healthz`; add lake client |
| **Opencode (tui/web)** | one image, base `python3.12-ds` + Node22 + ttyd + `opencode-ai@latest`; all assets under `/opt` (PVC-safe, deliberate) | mode from slug suffix; tui: ttyd:7681 → `opencode`; web: `opencode serve :4096`; honors `CATALYST_EDITOR_PORT` | tui: TCP :7681 — same ttyd lie as claude-code. web: TCP :4096 ok | `opencode.json` uses `{env:OPENAI_API_KEY}` etc; fail-soft key mint → every model call fails at use-time with no startup signal | **Change (tui)**: verify inner cmd; **keep (web)** |

Cross-cutting construction facts:
- `imagePullPolicy: Always` + `:latest` tags (jupyterlab `v2`): every cold node
  pays a full authenticated pull from Forgejo; registry outage blocks starts
  even with cached images.
- `scripts/deploy-compute-module.sh:32` still pushes the four legacy images to
  the retired `localhost:30500` registry — rebuilds via that script never reach
  pods.
- Workspace Deployments use `RollingUpdate` over an RWO Longhorn PVC — every
  rollout/update surges a second pod that can never mount; wedges forever.

---

## Workstream C — Harness & baseline measurement

Harness: `scripts/bench/provision-reliability/harness.py` (runs on compute1;
JWT login → `compute:8000`; per attempt: create → poll detail endpoint (which
opportunistically reconciles, same as the UI detail view) → strict Ready check
(status `ready` **and** HTTPS response served by the runtime through the
ingress) → k8s diagnostics on non-ready → delete + wait namespace gone).

Results: `docs/reliability/results/round-0/` (per-attempt JSONL + summary.json).

### Round-0 create pass (N=20/runtime, concurrency 1, deadline 300s) — measured 2026-07-25

| Runtime | Ready/N | Hang | Fail | ttr p50 | ttr p95 | ttr max |
|---|---|---|---|---|---|---|
| jupyterlab | 20/20 | 0 | 0 | 20.2s | 22.9s | 23.0s |
| claude-code | 20/20 | 0 | 0 | 19.1s | 20.9s | 21.9s |
| code-server | 20/20 | 0 | 0 | 19.0s | 20.7s | 20.9s |
| opencode-tui | 20/20 | 0 | 0 | 20.4s | 21.0s | 21.0s |
| opencode-web | 20/20 | 0 | 0 | 20.2s | 20.9s | 21.0s |

**Interpretation.** On a quiet cluster, with warm node image caches and a
healthy registry, the create path at concurrency 1 is reliable and fast. This
is itself a finding: the reported "never starts / hangs in provisioning"
symptoms are NOT a steady-state create-path defect — they are produced by
(a) the resume/rollout path (RWO volume handover; live wedge specimens), and
(b) environmental conditions (cold pulls, registry outage, DiskPressure,
stale Longhorn mounts) combined with (c) the absence of any provisioning
deadline or error surfacing, which converts every such incident into a
permanent silent wedge. The lifecycle pass below measures (a); (c) is fixed
in Round 1 and verified by fault injection.

Two attempts in the first claude-code segment failed with `create-rejected
(Invalid or expired token)` — a harness defect (JWT expiry at ~65 min), fixed
in commit 2800f8e; that segment was re-run clean and the raw records of the
aborted segment are not part of the baseline.

*claude-code caveat*: "Ready" here means ttyd serves the terminal page. The
construction review (Workstream B) shows the `claude` CLI inside is
unreachable via PATH in the ttyd login shell — a defect the readiness
contract cannot see, ticketed separately and verified in Round 2.

### Round-0 lifecycle pass (create → stop → start → ready, N=10/runtime)

| Runtime | Ready/N | Hang | Fail | resume p50 | resume p95 | resume max |
|---|---|---|---|---|---|---|
| jupyterlab | 10/10 | 0 | 0 | 13.2s | 17.9s | 17.9s |
| claude-code | 10/10 | 0 | 0 | 11.2s | 16.0s | 16.0s |
| code-server | 10/10 | 0 | 0 | 6.5s | 15.8s | 15.8s |
| opencode-tui | 10/10 | 0 | 0 | 8.9s | 13.7s | 13.7s |
| opencode-web | 10/10 | 0 | 0 | 4.3s | 4.6s | 4.6s |

### Round-0 verdict

Steady-state create and resume at concurrency 1 on a quiet cluster meet the
exit bar already (100 % / 0 hangs / p95 ≪ 120s). The reported symptoms are
therefore **fault-path defects, not steady-state ones**, proven by:
- fault injection (`results/round-0/fault-injection-baseline.md`): unpullable
  image ⇒ `provisioning` forever, ImagePullBackOff never surfaced;
- live specimens (`results/round-0/live-specimens.md`): RollingUpdate-over-RWO
  rollout wedge (3d16h), stale Longhorn mount (59m+), both silent.

**Round-1 acceptance therefore is:** (a) the frozen harness stays at 100 %
(no regression), and (b) the fault specimen and injected failures become
terminal `error` states with actionable causes within the deadline, and
(c) new Deployments carry strategy Recreate (rollout wedge class eliminated).

---

## Frozen reliability contract

- Runtimes: `jupyterlab`, `claude-code`, `code-server`, `opencode-tui`,
  `opencode-web` (opencode counts as one target with two modes).
- N = 20 attempts per runtime, concurrency 1 (plus one exploratory
  concurrency-4 pass, reported separately, not part of the exit bar).
- Resources per attempt: 1 CPU / 2048 MB / 5 GB (defaults in harness).
- Ready deadline (hang threshold): 300 s from create.
- **Ready** = compute API `status == ready` **and** `https://<ingress_host>/`
  answers with an HTTP response from the runtime (Traefik 404/502/503 = not
  ready; auth 401/403/redirect = ready). 30 s grace after status-ready.
- Metrics: success rate, hang rate, failure rate, time-to-ready p50/p95/max,
  failure taxonomy.
- **Exit bar per runtime: ≥ 95 % success (≥19/20), 0 hangs, p95 time-to-ready
  ≤ 120 s** (cold-pull attempts excluded from the p95 budget only if the pull
  itself is measured and reported), residual failures documented as
  environmental with evidence.

Fixture: disposable runtimes named `bench-*` owned by `claude@splittingatom.com`
(AI test account), default project-less development create, deleted after every
attempt. Cluster preconditions recorded per run in the results directory.
