# Foundry — Technical Overview

Architecture and operations reference for the standalone Catalyst Foundry
product. For the user tour see [getting-started.md](getting-started.md); for
lake access from containers see [developer-guide.md](developer-guide.md).

## Services

```
Browser ── foundry.atom.splittingatom.io
   │            │
   │      Next.js portal (apps/workspaces, deployment: workspaces-app)
   │            │  same-origin /bff
   ▼            ▼
        FastAPI BFF (services/workspaces, deployment: workspaces-bff)
          │                │                     │
          │ Sudo-as-user   │ JWT forwarded       │ JWT forwarded
          ▼                ▼                     ▼
   Forgejo (headless)   compute service      Catalyst API
   git.atom...          (services/compute,   (deployment: api)
   orgs/repos/files     deployment: compute) /auth/me, /tables, /query
                          k8s provisioning
```

- **Portal** (`apps/workspaces`): Next.js 15 standalone build; shared UI +
  design tokens from `packages/ui` / `packages/tokens` (three themes,
  glow-hover). All data calls go same-origin to `/bff`.
- **BFF** (`services/workspaces`): validates the GoTrue JWT (shared
  `catalyst_token` cookie on `.atom.splittingatom.io`), derives the shadow
  Forgejo username, and fans out: Forgejo admin-token + Sudo impersonation
  for git/org operations; plain JWT forwarding to the compute service and
  Catalyst API. Also serves lake browsing (`/lake/tables`, `/lake/schema`)
  and the identity endpoint (`/me`, role-aware via Catalyst `/auth/me`).
- **compute service** (`services/compute`, ships in the `api` image):
  provisioning, instances, packages, volumes, capacity, metrics, admin
  reaper. Runs the background reconciler (owned by `catalyst-compute`).
- **Forgejo**: headless git backing store. Workspace = org, Project = repo.
  `git.atom.splittingatom.io` is machine-only; the operator UI is
  `git-admin.atom.splittingatom.io` behind forward-auth.

## Identity

1. The Data Lake login writes the GoTrue JWT to the shared-domain cookie.
2. The portal sends it as a bearer to the BFF; no separate login.
3. The BFF maps email → shadow Forgejo user (auto-created on first touch)
   and performs git operations with admin-token + `Sudo:` headers.
4. The compute service and Catalyst API enforce their own GBAC on the same
   JWT. Admin surfaces check `is_super_admin` (portal asks `GET /bff/me`).
5. **Session refresh** — the shared cookie's JWT expires after 1 hour, but
   working in Foundry doesn't require reopening the Data Lake: on page load
   the portal trades the still-valid JWT for an httpOnly `foundry_session`
   cookie (`POST /bff/auth/session`), and thereafter mints fresh access
   tokens through `POST /bff/auth/refresh` (sliding 7-day session with a
   30-day absolute cap; tokens are signed with the shared Supabase secret,
   `iss: foundry-bff`, and a key-separated session audience — see
   `services/workspaces/app/session_tokens.py`). Refresh requires the
   `X-Foundry-Session` header (CSRF preflight barrier). Sign-out — from
   Foundry or the Data Lake — calls `POST /bff/auth/logout`, which revokes
   the session's `jti` in Valkey and clears both cookies. Only the *first*
   sign-in still happens in the Data Lake.

## Instance model

- Instances are named `<projectTag>--<label>` where
  `projectTag = re.sub("[^a-z0-9]+", "-", f"{owner}--{repo}")` — the portal
  attributes instances to projects by this prefix (no project FK yet).
- Each instance gets its own namespace (`catalyst-ws-*`) with
  ResourceQuota/LimitRange/NetworkPolicy (kube-router enforces; kube-system
  ingress is allowed so Traefik can reach the app port).
- Provision-time inputs: **type** (development/application/agent), runtime
  (container — the picker filters to Containers whose `supported_types` include
  the chosen type), cpus, memory_mb, storage_gb, optional package bundle. A
  pre-provision quota check rejects over-asks.
- Init containers: optional package install (`uv pip install --target
  /home/workspace/.packages`, exposed via `PYTHONPATH`) and repo clone
  (token embedded in the remote, so in-container `git push` works; guarded
  so resume never re-clones over work).
- Injected env: `CATALYST_API_URL`, `CATALYST_API_KEY` (user-bound lake
  key minted per instance), `CATALYST_ICEBERG_URI`. Applications instead get a key
  limited to the tables their `foundry.yaml` declares, or none
  ([details](developer-guide.md#lake-access-for-applications)).
- Shared visibility: `/instances?all=true` returns the instances of every
  member of the caller's Workspaces with `owner_name`/`mine`, except other
  people's private applications and the containers behind model deployments.
  Changes stay with the owner, apart from what a Workspace admin may do to a
  shared application ([below](#who-sees-and-manages-a-deployment)).

## Who sees and manages a deployment

One rule for applications and model deployments (CAT-399). *Shared* is an
application whose access tier is `workspace`, `authenticated` or `public`, or
a model deployment whose access is `workspace`. Everything else is private.

| | Shared | Private |
|---|---|---|
| Owner, super-admin | everything | everything |
| Workspace admin (an owner of the Forgejo organization) | see, stop, roll back, transfer, delete | does not exist (404) |
| Workspace member | see | does not exist (404) |
| Anyone else | does not exist (404; 403 on the project for a model) | does not exist (404) |

- **See** is the record, health, usage and deploy history. Logs, environment,
  files and the terminal of an application hold what it did with its owner's
  data permissions, so they stay with the owner, and so do deploying, starting,
  settings and sharing. An admin rolls back only to what was deployed before.
- For a model, everyone who can read the project counts as a member here.
- A model deployment has no separate stop: deleting it stops it.
- Group grants the owner gave (`PUT /workspaces/{id}/access`) keep working on
  a shared application and give nothing on a private one.
- A locked application refuses stop, transfer and delete to everyone until its
  owner or a super-admin unlocks it.
- A deactivated owner changes nothing here: an admin can still stop, transfer
  or delete what they shared. Private ones need a super-admin.

The rule is decided in one function per kind:
`services/compute/deployment_access.py` and
`services/serving/deployment_access.py`.

### Transferring to someone else

```
POST /runtimes/{id}/transfer        {"new_owner_email": "mo@example.com"}   # or new_owner_id
POST /workspaces/{ws}/projects/{project}/models/{slug}/deployment/transfer   # same body, Model Serving
```

The new owner must be an active member of the Workspace, and for a model also
have write access to the project.

**An application is stopped by the transfer and stays stopped.** It works with
its owner's data permissions, so: its container is removed; its lake key,
Model Gateway key and serving token are revoked; and only when all of that is
confirmed does the owner change. The new owner has to start it. That start is
their consent, and it makes new credentials that are theirs, including the
Git credential of the clone on the volume. The URL token is replaced and the
former owner's group grants are removed. When a step fails the former owner
stays the owner, nothing runs with a half-changed identity, and the transfer
can be repeated.

Waiting for the container to go can take minutes, so the transfer of an
application answers `202` with a `transfer_id` and goes on by itself:

```
GET /runtimes/{id}/transfers/{transfer_id}
  -> {"status": "running|succeeded|failed", "done": true, "reason": null, "next": "..."}
```

Whoever started it can follow it to its end, also when the application is
private and out of their sight afterwards. Until then the application is
`stopping` and refuses start, stop and delete. If the compute pod doing the
work goes away, another one finishes the transfer within about two minutes.
After a failure the application is `stopped`, or `error` when its container was
not seen gone (within 5 minutes); the status then follows what the cluster
reports. It is never put back to `ready`. The record of the latest transfer is
kept on the Runtime's row; each one is in the audit log, as `started`,
`accepted` and then `succeeded` or `failed`.

**A model keeps serving.** Its container is a frozen artifact without anyone's
credentials. Deployment keys stay valid, the former owner's too, because other
systems call the model with them; the answer counts them in
`former_owner_keys`, so rotate them if that person should lose access.

### The audit log

Each stop, rollback, transfer, delete, access change and deploy (for a model:
promote) of a deployment is written to `compute.compute_audit_log`, for both kinds:

```sql
SELECT created_at, action, details->>'outcome' AS outcome, details->>'actor_email' AS who,
       details->>'actor_role' AS role, details->>'kind' AS kind, details->>'name' AS name,
       details->>'workspace' AS workspace, details->>'owner_id' AS owner, details->>'reason' AS reason
FROM compute.compute_audit_log WHERE action LIKE 'deployment.%' ORDER BY id DESC;
```

`outcome` is `refused`, or `started` followed by `succeeded` or `failed`
(`accepted` in between for work that continues in the background). `started` is
written first, and when it cannot be written the action is not done (503).

### The Deployments page

**Deployments** in the top bar lists applications and model deployments
together (CAT-400): health, URL, who can use it, owner, resources, commit, the
models an application calls, and use. A row opens its deploys and the actions
the person may take. The rows come from `GET /deployments/applications`
(compute) and `GET /deployments` (serving), which apply the rule above and
return the caller's `actions` with each row; the BFF joins them as
`GET /deployments` and names a half that did not answer in `unavailable`.

- **Which application calls which model** is taken from real calls: the serving
  router sees the application's own instance token (`CATALYST_SERVING_TOKEN`). A call
  with a deployment key does not say which application made it and is not
  listed. A line is shown only to someone who may see both sides.
- **Use** of a private application is its owner opening its address; use of a
  model is an authenticated call to it. Background work and calls from inside
  the cluster are not seen. Uses of shared applications are not recorded.
- **Unused** means 30 days without a use *and* a complete record of those 30
  days. Otherwise it is **unknown**. The record starts when this version is
  rolled out, when an application becomes private, and again after the recorder
  (compute, or the router's report) was silent for more than an hour.
- **Private, unused for 30 days** is a filter. A person opens a deployment and
  deletes it after a confirmation that says what is lost. Nothing deletes a
  deployment on its own; see [Reclamation](#reclamation-admin-reaper).

## Runtime types

Every Runtime carries a `type` (immutable after provision); the Container it
runs must declare that type in its `supported_types`:

- **development** — interactive editor/notebook (JupyterLab, code-server,
  Marimo). Subject to the idle-hibernation reaper and the per-user
  running cap.
- **application** — a long-running service published at
  `<subdomain>.app.foundry.atom.splittingatom.io` behind a per-app **access
  tier** (`authenticated` / `workspace` / `private` / `public`, enforced by
  Traefik forward-auth → BFF `/auth/forward-app`). The owner can change the
  tier after creation with `PATCH /runtimes/{id}/access
  {"access_tier": "private"}` (through the portal's BFF:
  `PATCH /bff/runtimes/{id}/access`, same body, same refusals): between the first three the next request sees
  it, with no restart; a change to or from `public` restarts the application,
  because a public application has no forward-auth on its Ingress, and going
  public needs `apps.allow_public` and a Workspace admin. A `private`
  application opens for its owner only: the forward-auth compares the owner
  with the caller's Catalyst user id, which it asks the API for, and refuses
  when it cannot get one. Never idle-hibernated;
  supports git-ref deploy/rollback (in the background, with a status to
  poll: [application-deploys.md](application-deploys.md)), health, image
  upgrade, and Longhorn snapshot/revert. Cap: `max_application_runtimes`.
- **agent** — a **headless** service implementing the Foundry Agent Protocol
  (`POST /invoke`, `POST /chat`, `GET /runs`, `GET /healthz`). Agents get **no
  Ingress** and are reachable only through the invocation choke point (below).
  Idle agents hibernate and **wake on invoke** unless `always_on`. Cap:
  `max_agent_runtimes`.
- **model** — one MLServer pod per Model Deployment, serving a pinned model
  version (spec `fb278c86`). Also headless: no Ingress, no PVC (the artifact
  is pulled at startup), readiness gated on the engine's `/v2/health/ready`,
  and NetworkPolicy admits **only the serving router**. Always-on. Cap:
  `max_model_deployments` per workspace, counted over deployments so a surge
  promote never trips it. See [model-serving.md](model-serving.md).

`application`, `agent` and `model` Runtimes require a project (repo). All
types emit canonical `compute.runtime.*` events (plus deprecated
`workspace.*`).

### Agents & the invocation choke point

Agents are never exposed directly — every call is platform-mediated through the
compute service (`POST /agents/{id}/invoke`, `/chat`, `GET /runs`; see
`services/compute/agents.py`), which: GBAC-authorizes the caller (non-member →
403), wakes a hibernated agent (cold-start is acknowledged, not hidden),
proxies to the headless pod's in-cluster Service, records an `agent_runs` row
(caller, token usage, status) plus a MinIO transcript (30-day lifecycle), and
enforces run guards (30-min wall clock; one concurrent run + a small queue) and
the monthly **token** quota (a loud 429 + `agent.budget.exceeded` when
exceeded — cost is token-only, no dollar figures on any surface). Notebooks and
other Runtimes reach agents via `CATALYST_API_URL/agents/{id}/invoke` (the
Catalyst API proxies to compute). NetworkPolicy allows the `catalyst` namespace
as an ingress peer so the choke point can reach the agent. Observability:
`agent_invocations` / `agent_run_duration` / `agent_queue_depth` metrics and
the **Agents Ops** Grafana dashboard.

## Model Serving (spec fb278c86)

Deployed models are a fourth Runtime type fronted by their own data plane:

```
serve.foundry.<domain>  ─►  catalyst-serving-router (stateless, N replicas)
                              │  owns ALL auth, JSON⇄V2 translation, per-key
                              │  rate limits, request ids, inference logging
                              ▼
                            catalyst-mlserver pod (Runtime type `model`)
                              ▲  NetworkPolicy: router-only ingress
                              │  artifact pulled at startup, version-scoped token
                            services/serving (control plane, `serving` schema,
                            sole writer of the MinIO artifact store)
```

Key properties: an artifact without an input/output signature can never be
deployed (the control plane is the only writer, so the rule is enforceable);
promotion is a surge that auto-aborts rather than taking an endpoint down;
in-cluster callers authenticate with the instance-bound
`CATALYST_SERVING_TOKEN` injected into every Runtime; and every request is
recorded to Iceberg at `catalyst_serving.logs.inference_log`.

Host note: `serve.foundry.<domain>` is two labels deep, so it carries its own
cert-manager Certificate — the platform wildcard covers single-label hosts
only. Full reference: [model-serving.md](model-serving.md).

## App Launcher

`apps.foundry.<domain>` serves an Okta-style tile wall of every Application
the caller can reach (also **Apps** in the portal top bar). It is the same
`workspaces-app` deployment with `/` rewritten to the `/apps` route, so the
shared session cookie carries over; it has its own Certificate for the same
two-label reason.

`GET /bff/apps` returns the grid in one request with each app's favicon
inlined as a data URI. Icons are fetched **in-cluster** through the workspace
Service (`/favicon.ico`, then any declared `<link rel="icon">`) because the
public app hosts sit behind forward-auth and a browser could never load them;
fetches are capped (2s, 96 KB) and cached, with misses expiring quickly so a
freshly-deployed app picks up its icon. Apps without one get a deterministic
monogram; hibernated or errored apps render dimmed and unclickable.

## Runtime images

Built from `docker/compute-runtimes/*`, pushed to the Forgejo OCI registry
(`git.atom.splittingatom.io/catalyst-containers/workspace-<slug>`).
Contract: app on its port (jupyterlab 8888, code-server 8080, marimo 2718),
sshd on 22, uid-1000 user with
`/home/workspace` as the PVC-mounted home, config via env. sshd is exposed
per-Runtime on a NodePort (development type only; stable across
hibernate/resume) with pubkey-only auth — the provisioner writes the owner's
registered keys (Settings → SSH keys) into `~/.ssh/authorized_keys` via pod
exec on every READY transition and on key changes, so no image rebuild is
involved. `COMPUTE_SSH_HOST` is the advertised endpoint host. Python images
preinstall `catalyst_lake`. Langflow, n8n, opencode and the Claude Code workspace were
removed on 2026-12-30 (CAT-403): agents run in Kaiju, and a Runtime on one of
those Containers can no longer be created or started. Admins can add runtimes from the **Containers** page: import an
image reference or build an inline Dockerfile (Kaniko → Forgejo registry).
`docker/compute-runtimes/foundry-agent` is the reference **agent** adapter
(FastAPI on 8099 implementing the Foundry Agent Protocol; queries the lake via
`CATALYST_API_URL` and the model gateway) — a Container may run it directly or
ship any image that implements the protocol.

## Embedded instance view & git integration

Connect opens `/instances/{id}/open` in its own tab: the runtime UI in an
iframe under a git-status bar. A shared Traefik Middleware
(`catalyst/ws-embed-headers`, applied to every workspace Ingress by the
provisioner) replaces the runtimes' frame-blocking headers with
`frame-ancestors 'self' https://foundry.atom.splittingatom.io` — only the
portal may embed, clickjacking protection stays. Git data comes from compute
`GET /instances/{id}/git` (owner-gated pod exec: branch, dirty count, commits
ahead, last commit; `?files=true` adds the changed-file list) and commits go
through `POST /instances/{id}/commit` (in-pod `git add/commit/push` on the
token-embedded remote). Instance rows surface the same state as sync badges
(green synced / amber uncommitted / blue to-push, 60s poll).

The portal chrome matches the Catalyst Data Lake design (atom logo, underline
tabs with active glow, muted-pill utility cluster). The user badge mirrors
Catalyst's menu — My Gists, User Settings, and for admins a **Workspaces
Settings** page (`/settings`) hosting area shortcuts and the reaper rules.
The BFF `/me` normalizes the Catalyst role object to its name string.

## Live telemetry & log streaming (spec 18a40ef3)

The embedded view's top bar shows rolling **CPU/RAM sparklines** (percent of
the Runtime's own limits), and a **Logs** button opens a resizable drawer with
a live log viewer; the same viewer replaces the old poll-and-replace log
modals on the Runtimes page and project grids. Both are fed by SSE through
the BFF — the browser never talks to Prometheus or Kubernetes:

- **Telemetry**: `GET /runtimes/{id}/metrics/stream?query=runtime_cpu,runtime_memory`
  (the named-query Prometheus proxy's per-Runtime stream, 7s tick). The
  comma-form emits one keyed frame per tick carrying the Runtime's limits so
  the client normalizes to percent without a second call; single-query
  callers keep the legacy frame shape. Fixed query vocabulary, namespace
  selector injected server-side from GBAC scope — no raw PromQL, no
  additional pod execs (the git poll is the bar's only exec-based call).
- **Logs**: `GET /runtimes/{id}/logs/stream?tail=&timestamps=` — compute
  follows the pod's stdout (`read_namespaced_pod_log(follow=True)` behind
  `k8s_client.stream_workspace_logs`, chunk-split so oversized lines can't
  kill the stream) and emits SSE line batches with `: keepalive` comments
  every 15s and a terminal `event: end` (`stream_closed`/`no_pod`/`error`)
  when the follow closes — the viewer renders that as a container-restart
  divider and reconnects. A bounded server-side queue applies backpressure;
  read-level (READER) authorization, same as the snapshot `GET /logs`.
- **Client**: one shared SSE-over-fetch helper (`streamSse`) sends the JWT as
  an `Authorization` header (tokens never in URLs), reconnects with capped
  backoff, closes streams on hidden tabs, and runs a 35s **stall watchdog**
  (any connection silent past 2× the keepalive cadence is aborted and
  redialed). The viewer keeps a 5,000-line ring buffer with per-frame
  batched appends, so a log flood cannot freeze the tab.

## Reclamation (admin reaper)

The compute reconciler (60s sweep) enforces admin-tunable rules stored in
`compute_reaper_config`: hibernate instances idle beyond N hours (idle =
sustained low CPU via metrics-server; fail-safe when metrics are missing),
optionally delete instances hibernated beyond M days (off by default).
The delete rule leaves applications and model containers alone (CAT-400). The
volume of an application somebody deleted is removed after
`orphan_retention_hours`.
Reaped instances are stamped `Auto-hibernated (idle)`. Admin UI on the
**Instances** page: rules editor, dry-run preview, bulk actions.

A deleted instance keeps its volume for `orphan_retention_hours` (48 by
default) so that it can be recovered on the Storage page; pinning it there
keeps it longer. After that the reconciler purges the row, the namespace and
the volume. Only a deleted instance is purged, one whose deletion failed
half-way included (`terminated_at` is set when the deletion is requested). An
instance that is only in `error` keeps its volume until somebody deletes it
(CAT-416). Starting or stopping an instance after a failed deletion, or its
coming up again, voids that deletion.

The address of an application is free as soon as it is deleted (status
`terminated`), so one with the same name can be created while the old volume
can still be recovered (CAT-419). A name that another application has answers
`409`. A deletion that failed keeps the address until the workload is gone.
A deleted application whose address was given away meanwhile cannot be brought
back (`409`); its files can still be recovered on the Storage page.

## Deploy

Sync source to compute5, the build host (`~/catalyst-src`), build and push
there, then roll out with `kubectl` on compute1:

| Component | Build | Rollout |
|---|---|---|
| Portal | `docker build -f apps/workspaces/Dockerfile .` (repo-root context) → `localhost:30500/catalyst/workspaces-app:latest` | `kubectl rollout restart deployment/workspaces-app` |
| BFF | `docker build ./services/workspaces` → `.../workspaces-bff:latest` | `kubectl rollout restart deployment/workspaces-bff` |
| compute | in the `api` image: `docker build -f Dockerfile .` | **digest-pinned**: `kubectl set image deployment/compute compute=...@sha256:<digest>` |
| Runtimes | `docker build docker/compute-runtimes/<slug>` | push to the Forgejo registry (new provisions pull it) |

Docs served in-product: guides live in `apps/workspaces/src/lib/howto.ts`
and are exposed at `/docs` (HTML) and `/docs/raw[/{slug}]` (markdown for
agents).
