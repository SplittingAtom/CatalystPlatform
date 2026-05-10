# Workspaces (Compute) Module

On-demand Kubernetes-backed developer workspaces for Catalyst users —
JupyterLab, VS Code (code-server), Marimo, Langflow, Claude Code CLI, or
custom runtimes built from Dockerfiles.

Ported from [CribPOC](https://github.com/cpv0310/CribPOC) and integrated
with Catalyst's GBAC, audit, and feature-flag systems.

## Two surfaces

The module exposes **two distinct UIs** that map to two permission modules:

| Surface | Location | Module | Audience |
|---|---|---|---|
| **Workspaces tab** | Main nav, next to Functions | `workspaces` | End users: launch and open their own notebooks |
| **Compute admin page** | User dropdown → *Compute* | `compute`  | Admins: manage the runtime catalog, package bundles, git repos, templates, and cluster capacity |

## Prerequisites

### Feature flags

Both flags default to `false`. The tab and routes are hidden until enabled.

| Flag | Gates |
|---|---|
| `workspaces_enabled` | `/workspaces/*` routes, the Workspaces tab, the background reconciler |
| `compute_admin_enabled` | `/compute/*` admin routes, the Compute page |

Enable via the UI (*Configurations → Feature Flags*), the API (`POST /config/v2/flags/<key>/toggle`), or directly in SQL:

```sql
UPDATE feature_flags SET enabled = true
WHERE flag_key IN ('workspaces_enabled', 'compute_admin_enabled');
```

### Kubernetes infrastructure

The module runs only against a live cluster. Apply once, per cluster:

```bash
kubectl apply -f k8s/system/compute-controller-rbac.yaml
```

This creates:
- `ServiceAccount catalyst-compute-controller` in `catalyst` (the API pod runs as this SA)
- `ClusterRole` + `ClusterRoleBinding` granting namespace/deployment/service/ingress/pvc/secret/configmap/pod-exec CRUD plus read access to `metrics.k8s.io`
- `Namespace catalyst-compute-builds` where Kaniko jobs run

The API Deployment must reference the SA: `spec.template.spec.serviceAccountName: catalyst-compute-controller` (already wired in `k8s/system/api.yaml`).

### Wildcard TLS certificate

Each workspace runs at `https://ws-<slug>.<COMPUTE_INGRESS_DOMAIN>/`. The provisioner copies an existing wildcard TLS Secret into each workspace namespace so the per-workspace Ingress can reference it.

Default source: `wildcard-atom-tls` in `catalyst`. Customize via:
- `COMPUTE_TLS_SECRET_NAME` — secret name
- `COMPUTE_SYSTEM_NAMESPACE` — source namespace
- `COMPUTE_INGRESS_DOMAIN` — DNS suffix

### Runtime images

The 5 built-in runtimes are built from `docker/compute-runtimes/` and pushed to the in-cluster registry (`localhost:30500`). Rebuild when their Dockerfiles change:

```bash
for r in jupyterlab code-server marimo langflow claude-code; do
  docker build -t localhost:30500/workspace-$r:latest \
    docker/compute-runtimes/$r
  docker push localhost:30500/workspace-$r:latest
done
```

Custom runtimes (import or Dockerfile build) are handled at runtime via Kaniko — no manual build step.

## Architecture

```
┌──────────────────────────────────────────────────────────────┐
│  User browser                                                │
└────────────────────┬─────────────────────────────────────────┘
                     │ HTTPS (wildcard-atom-tls)
                     ▼
              Traefik Ingress
              (websecure entrypoint)
                     │
        ┌────────────┴─────────────┐
        ▼                          ▼
 catalyst.atom.splittingatom.io  ws-<slug>.atom.splittingatom.io
 catalyst-api.atom...              │
        │                          │ one Ingress per workspace
        │                          ▼
        │              ┌─────────────────────────────┐
        │              │  catalyst-ws-<slug>         │
        │              │    Deployment (1 replica)   │
        │              │    Service (ClusterIP:80)   │
        │              │    Service (NodePort:22)    │  ← SSH
        │              │    PVC (Longhorn, Ngi)      │
        │              │    Secret (token)           │
        │              │    Secret (TLS, copied)     │
        │              └─────────────────────────────┘
        │
        ▼
 api pod (catalyst-compute-controller SA)
    │
    │ k8s API
    ▼
 Cluster control plane
    │
    └─► Kaniko builds → catalyst-compute-builds namespace
```

One namespace per workspace (`catalyst-ws-<slug>`). Deleting a workspace is a single `kubectl delete namespace`.

**Slug** — a 10-hex-char random string (`secrets.token_hex(5)`, 40 bits of entropy). Appears in the namespace name, Deployment name, Ingress host, and workspace URL.

## Data model

All tables live in the Supabase App DB (port 5433). Schema in `docker/supabase/init/18-compute-schema.sql`.

| Table | Purpose |
|---|---|
| `compute_workspaces` | One row per workspace. Tracks lifecycle (`pending` → `provisioning` → `ready` → `stopping`/`stopped`/`terminating`/`terminated`/`error`), resources, ingress host, SSH NodePort, encrypted access token, ownership. |
| `compute_runtimes` | Runtime catalog (image, port, source type). 5 builtins seeded by the migration. |
| `compute_packages` | Named Python package bundles installed into workspaces via init container. |
| `compute_git_repos` | Git repos cloned into workspaces at startup. |
| `compute_templates` | Preset configurations (runtime + resources + optional package/repo). |
| `compute_builds` | Kaniko build history per runtime, with captured logs. |
| `compute_workspace_access` | Per-workspace group access grants (reader/editor/admin). |
| `compute_audit_log` | Action audit trail (create/start/stop/delete/build). |

The SQL function `resolve_workspace_access(user_id, workspace_id)` returns the caller's effective access level using this order: owner → super_admin → per-workspace group grants.

## User workflow

### Launch

1. Workspaces tab → **Launch workspace**.
2. Fill the form:
   - **Name**, optional **Description**
   - **Runtime** (from `/workspaces/runtimes`)
   - **Version** — defaults to "Active (default)", drop down to pin any past build (see [Runtime versions](#runtime-versions))
   - **Package** (optional) — a saved bundle from `/workspaces/packages`; libraries are pre-installed with `uv` via an init container
   - **Git repo** (optional) — contents are cloned **into the home directory directly** (no wrapping subfolder)
   - **CPUs**, **Memory (MiB)**, **Storage (GiB)**
3. `POST /workspaces` → status starts at `pending`, flips to `provisioning`, then `ready` when the init containers finish and the app container is up.

The UI polls every 5s. Typical ready time: 30–90s for an empty workspace; +30s–few minutes with a Package (depends on library count and wheel sizes).

#### Init container order

When a workspace launches with both a Package and a Git repo attached, two init containers run before the workspace container starts:

1. **`install-packages`** — `python:3.12-slim` base image, mounts the PVC at `/home/workspace` and the requirements ConfigMap at `/tmp/pkg`. Runs `pip install uv && uv pip install --system --target /home/workspace/.packages -r /tmp/pkg/requirements.txt`. The workspace container gets `PYTHONPATH=/home/workspace/.packages` so the libraries are importable without polluting the runtime's system site-packages.
2. **`clone-repo`** — `alpine/git` image. Tries `git clone --branch <branch> <url> /tmp/repo` (falls back to default branch on failure), then `cp -a /tmp/repo/. /home/workspace/`. The trailing `/.` copies the **contents** of the repo, so files land at `~/README.md`, not `~/<repo-name>/README.md`. Finally `chown -R 1000:1000 /home/workspace/` so the `workspace` user owns everything.

Both init containers are skipped if their corresponding field is empty at launch.

### Open

Click **Open**. The UI:
1. Calls `GET /workspaces/{id}/open-url`
2. Backend decrypts the workspace's access token and builds a runtime-specific URL
3. Opens it in a new tab

Behavior per runtime:
- **JupyterLab** — URL includes `?token=<token>`; Jupyter logs in automatically.
- **Others** — runtime auth disabled; protection comes from the random slug and Catalyst-UI access control.

### Terminal

Editor-level access required. Opens a full PTY inside the workspace pod over WebSocket.

UI: Card → **Terminal** → xterm.js dialog. WS protocol:
- Client → server: binary stdin bytes, or JSON `{"resize":{"cols":N,"rows":M}}`
- Server → client: binary stdout/stderr
- Auth: first frame is JSON `{"token":"<jwt>"}`

Backend: `WebSocket /workspaces/{id}/ws/terminal`. The handler mirrors `api/routes/terminal.py`'s first-message JWT flow and proxies the k8s `pod/exec` subresource.

### Files

Read-only. Uses the k8s pod `exec` API with POSIX-compatible `stat`/`ls` scripts that work on both busybox and GNU coreutils.

- `GET /workspaces/{id}/files?path=/home/workspace` — list
- `GET /workspaces/{id}/files/read?path=…` — read (≤1 MB)

UI: Card → **Files** → two-pane dialog (tree + preview).

### Stop / Start / Delete

- **Stop** — deletes Deployment/Services/Ingress, retains the PVC. Workspace status `stopped`.
- **Start** — recreates workload from DB config using the same PVC.
- **Delete** — deletes the entire namespace (cascades to all child objects including the PVC). Status `terminated`. Audit row retained.

Locked workspaces (`locked=true`) refuse stop and delete until unlocked.

## Admin workflow

The Compute admin page has five tabs:

### Runtimes

- **List** — all catalog entries with status badge, currently-active version (`active vN`), and total version count.
- **Import image** — wraps an existing public image via Kaniko (`FROM <source>`). Useful for pulling e.g. a vendor-provided notebook image into the in-cluster registry.
- **Build from Dockerfile** — full Dockerfile build via Kaniko. Jobs run in `catalyst-compute-builds`.
- **Manage** — opens the per-runtime detail dialog described below.
- **Logs** — last ~200 lines of the most recent Kaniko build. Auto-refreshes while building.

Builtin runtimes can be disabled (status flip) but not deleted. Custom runtimes can be deleted; the DB enforces FK constraints so you can't delete a runtime while a workspace or template still references it (error surfaces as HTTP 409).

#### Manage dialog

Three tabs:

- **Overview** — name, description, current image, active version, version count, last update.
- **Dockerfile** — full-width editor. Options:
  - **Save only** — persists the edit to `compute_runtimes.dockerfile` without triggering a build. The next explicit rebuild picks it up.
  - **Save & Build new version** — persists and submits a Kaniko Job. Opens a live **build progress dialog** that polls `/compute/runtimes/{id}/logs` every 2s, showing a scrolling green-on-black terminal. The Close button stays disabled until the build terminates. On success the runtime auto-promotes to the new version and `compute_runtimes.image` is retagged.
  - **Revert** — re-fetches from the DB and discards unsaved edits.
- **Versions** — list of every build (newest first) with:
  - `vN · tag · status` badges; the active version is marked with a green checkmark and `active` badge.
  - Optional build note (set when Saving & Building with a note).
  - **Set Active** — marks that version as the runtime's default for new workspaces. Running workspaces are unaffected.
  - **Rebuild** — starts a new build from that version's stored Dockerfile (the `dockerfile` column on `compute_builds` is captured at build time for exactly this). A new `vN+1` is created; the source version remains untouched.

#### Runtime versions

Every successful build is first-class. The schema (see [`docker/supabase/migrations/add_runtime_versions.sql`](../docker/supabase/migrations/add_runtime_versions.sql)) adds:

- `compute_builds.version_number` — monotonic per-runtime counter.
- `compute_builds.image_tag` — the unique image tag used (`vN`); Kaniko pushes both `vN` and `:latest`.
- `compute_builds.dockerfile` — snapshot of the Dockerfile as it was when the build started, so rebuilds are reproducible.
- `compute_builds.note` — optional human-readable label.
- `compute_runtimes.active_version_id` — FK to the build the runtime launches by default.
- `compute_workspaces.runtime_version_id` — optional FK pinning a workspace to a specific build.

When a workspace launches without a `runtime_version_id` it uses `runtime.image` (which is kept in sync with `active_version_id`). When it launches with an explicit pin, the provisioner rewrites the image's tag to that version's `image_tag` so the workspace pod pulls exactly that build — even if you later promote a different version or delete the Deployment.

> **Builtin seed gotcha.** The original migration only seeded a Dockerfile for `jupyterlab`; the other four builtins (`code-server`, `marimo`, `langflow`, `claude-code`) have `dockerfile IS NULL`. They still launch fine from their pre-built `:latest` images but **cannot be rebuilt from the UI** until you paste the source Dockerfile into the Manage → Dockerfile tab. Make sure the Dockerfile is self-contained — Kaniko builds from a ConfigMap with no file context, so `COPY entrypoint.sh …` doesn't work. Inline the entrypoint via a `RUN printf … > /entrypoint.sh && chmod +x /entrypoint.sh` pattern.

### Packages

Named bundles of Python requirements installed into workspaces via an init container (`uv pip install --target /home/workspace/.packages`).

The Packages tab shows a **tile per saved bundle** with an expand chevron (shows every library + pinned version inline), plus Edit / Duplicate / Delete buttons. Above the grid is an always-visible **Create package** card that doubles as the edit form when you click Edit on a tile.

**Creating a package:**

- Type a package name; the UI debounces ~400 ms and calls `/compute/pypi/{name}` to populate a **Version** dropdown. The latest version is auto-selected if you haven't chosen one yourself. Pick "Any (no pin)" to leave the version unset.
- Press Enter or click **+ Add** to add it to the list.
- Hit **Create package** (or **Save changes** when editing).

**Editing a package:**

- Clicking **Edit** on a tile loads the form and kicks off parallel PyPI lookups for every existing library so the per-row version dropdowns populate in the background.
- Each existing row has a Select with: "Any (no pin)" + the currently-pinned version (always preserved even if PyPI no longer lists it) + all available PyPI versions with the latest flagged.
- Version dropdowns also lazy-lookup on open if their cache entry is missing.

**Dragging a `requirements.txt`:**

Drop a plain-text requirements file anywhere on the Packages tab. A dashed overlay appears during drag; on drop the file is parsed (`==`, `>=`, `<=`, `~=`, `!=`, `<`, `>` operators; comments, `-e`/`-r` directives, URL installs, and environment markers are skipped) and pre-fills the Create form with the file's base name as the package name. Review and click **Create package**.

### Git repos

A url + branch + optional credential secret ref. When attached to a workspace, the `clone-repo` init container clones the repo's **contents** directly into `/home/workspace` (no wrapping subfolder — see [Init container order](#init-container-order)).

For private repos, create a Kubernetes Secret with `username` and `token` keys in a namespace the controller can read, and reference its name in `credentials_secret_ref`.

### Templates

Bundles a runtime + optional package + optional git repo + resources. End users launching a workspace can select a template to skip re-entering those values.

### Cluster

Near-real-time view of node readiness, CPU/memory capacity vs. usage, total pods, and workspace pod count. Pulled from `metrics.k8s.io`. Refreshes every 10s.

## REST API

Abbreviated; see `api/routes/workspaces.py` and `api/routes/compute_admin.py` for full signatures.

### User-facing (`workspaces` module)

| Method | Path | Purpose |
|---|---|---|
| GET | `/workspaces/health` | DB + feature flag state |
| GET | `/workspaces/runtimes` | Runtime catalog (for the Launch dialog) |
| GET | `/workspaces/packages` | Package bundles available to attach to a workspace |
| GET | `/workspaces/git-repos` | Saved git repos available to attach to a workspace |
| GET | `/workspaces` | List workspaces visible to caller |
| POST | `/workspaces` | Create workspace |
| GET | `/workspaces/{id}` | Get single workspace (also refreshes runtime status opportunistically) |
| PATCH | `/workspaces/{id}` | Update name/description/locked (admin-on-workspace) |
| GET | `/workspaces/{id}/open-url` | URL to open in new tab (token injected for Jupyter) |
| POST | `/workspaces/{id}/start` | Start stopped workspace |
| POST | `/workspaces/{id}/stop` | Stop ready workspace (keeps PVC) |
| DELETE | `/workspaces/{id}` | Delete namespace + row |
| GET | `/workspaces/{id}/files?path=` | Directory listing inside pod |
| GET | `/workspaces/{id}/files/read?path=` | Read file (≤1 MB) |
| GET | `/workspaces/{id}/access` | List per-workspace group grants |
| PUT | `/workspaces/{id}/access` | Replace group grants atomically |
| POST | `/workspaces/_reconcile` | Force a reconciliation pass (admin) |
| WS | `/workspaces/{id}/ws/terminal` | Interactive shell |

Visibility: a workspace is returned when the caller is its owner, has a per-workspace group grant, or is super_admin. Module-level `workspaces` permission (reader / contributor) gates the surface overall.

### Admin (`compute` module)

| Method | Path | Purpose |
|---|---|---|
| GET | `/compute/runtimes` | Full catalog |
| POST | `/compute/runtimes/import` | Import + build existing image |
| POST | `/compute/runtimes/build` | Build from Dockerfile |
| PATCH | `/compute/runtimes/{id}` | Update metadata / status |
| DELETE | `/compute/runtimes/{id}` | Delete (non-builtin only) |
| GET | `/compute/runtimes/{id}/builds` | Build history |
| GET | `/compute/runtimes/{id}/builds/latest` | Most recent build (refreshed from cluster) |
| GET | `/compute/runtimes/{id}/logs` | Persisted or live Kaniko logs |
| GET | `/compute/runtimes/{id}/dockerfile` | Current saved Dockerfile text |
| PUT | `/compute/runtimes/{id}/dockerfile` | Save Dockerfile; optional `{"rebuild": true, "note": "..."}` starts a build |
| GET | `/compute/runtimes/{id}/versions` | All builds enriched with `version_number`, `image_tag`, `is_active` |
| POST | `/compute/runtimes/{id}/versions/{build_id}/activate` | Promote a past version to active |
| POST | `/compute/runtimes/{id}/versions/{build_id}/rebuild` | Clone that version's Dockerfile into a new build |
| `*` | `/compute/packages` | Full CRUD + `/duplicate` |
| `*` | `/compute/git-repos` | Full CRUD |
| `*` | `/compute/templates` | Full CRUD |
| GET | `/compute/cluster` | Cluster metrics |
| GET | `/compute/pypi/{name}` | PyPI version lookup (proxy) |

## Configuration

All settings live in `core/compute/config.py`. Override via environment variables on the API pod (wired in `k8s/system/api.yaml`).

| Env var | Default | Purpose |
|---|---|---|
| `COMPUTE_INGRESS_DOMAIN` | `atom.splittingatom.io` | DNS suffix for workspace hosts |
| `COMPUTE_TLS_SECRET_NAME` | `wildcard-atom-tls` | Name of the wildcard TLS Secret the provisioner copies into each namespace |
| `COMPUTE_SYSTEM_NAMESPACE` | `catalyst` | Source namespace for the TLS secret |
| `COMPUTE_IMAGE_REGISTRY` | `localhost:30500` | Registry for workspace runtime images (must be reachable from node CRI via `registries.yaml`) |
| `COMPUTE_BUILD_REGISTRY` | `registry.catalyst.svc.cluster.local:5000` | Kaniko push target (uses cluster DNS since `localhost` from a pod means the pod itself) |
| `COMPUTE_WORKSPACE_NS_PREFIX` | `catalyst-ws-` | Prefix for per-workspace namespaces |
| `COMPUTE_BUILD_NAMESPACE` | `catalyst-compute-builds` | Namespace for Kaniko Jobs |
| `COMPUTE_TRAEFIK_ENTRYPOINT` | `websecure` | Traefik entrypoint for workspace Ingress |
| `COMPUTE_STORAGE_CLASS` | `longhorn` | PVC StorageClass |
| `COMPUTE_DEFAULT_CPUS` | `1.0` | Default CPU request |
| `COMPUTE_DEFAULT_MEMORY_MB` | `1024` | Default memory (MiB) |
| `COMPUTE_DEFAULT_STORAGE_GB` | `5` | Default PVC size |
| `COMPUTE_MAX_WORKSPACES_PER_USER` | `5` | Per-user concurrent quota (0 = unlimited) |
| `COMPUTE_TOKEN_ENCRYPTION_KEY` | *(empty)* | Fernet key for at-rest token encryption. If empty, tokens are stored base64'd with a warning |
| `COMPUTE_RECONCILE_INTERVAL_SECONDS` | `60` | Background reconciler tick interval (0 disables) |
| `COMPUTE_DRY_RUN` | `false` | Skip all k8s calls (for tests) |

Generate a Fernet key:

```bash
python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Add it to the `catalyst-secrets` Secret as `COMPUTE_TOKEN_ENCRYPTION_KEY`.

## Security model

**Module-level permissions (`workspaces`, `compute`)** — gate the routes and UI visibility. Granted via Catalyst's normal role/group permission system. Reader can list and open workspaces; contributor can launch/stop/delete.

**Per-workspace access** — `compute_workspace_access` table. Grants a group reader/editor/admin on a specific workspace, on top of ownership:
- **reader** — can see, open, use the file browser
- **editor** — reader + start/stop, in-pod terminal
- **admin** — editor + rename, lock, delete, manage grants

Resolution: ownership grants admin; super_admin grants admin; otherwise `resolve_workspace_access()` returns the highest group grant.

**Workspace URL auth** — only JupyterLab enforces token auth via URL. Other runtimes run with auth disabled and rely on:
1. The 40-bit random subdomain slug
2. Catalyst UI only reveals workspace URLs to authorized users
3. TLS on the wildcard cert

The `/open-url` endpoint is the only path by which the token is exposed to the client — the UI uses it to build the new-tab URL and never stores the token itself.

**SSH** — each workspace exposes port 22 via a NodePort Service. Password auth is enabled only when the workspace's runtime Secret (`ws-token-<slug>`) provides `WORKSPACE_SSH_PASSWORD`. The current provisioner does not set this; SSH is effectively disabled until you either inject a password at pod creation or mount an authorized_keys file.

**Data on disk** — each workspace's PVC is private to its namespace. Other namespaces can't mount it. Longhorn-level replication is 3x by default.

## Operations

### Background reconciler

A single asyncio task in the API process (`core/compute/reconciler.py`) runs every `COMPUTE_RECONCILE_INTERVAL_SECONDS` (default 60s). It:

1. Refreshes status for every non-terminated workspace — flips `provisioning` → `ready` when the Deployment reports ready replicas.
2. Marks workspaces whose namespace disappeared externally as `terminated`.
3. Deletes orphan namespaces (label `app.kubernetes.io/managed-by=catalyst-compute`) whose DB row is missing or already terminated.
4. Refreshes the Prometheus gauges listed below.

Started automatically on app startup when `workspaces_enabled=true`. Stopped on shutdown. Also reachable on demand via `POST /workspaces/_reconcile` (contributor access required).

### Prometheus metrics

Exposed at `/metrics`. Prefix: `catalyst_compute_*`.

| Metric | Type | Labels |
|---|---|---|
| `catalyst_compute_workspaces` | Gauge | `status` |
| `catalyst_compute_workspace_provisioning_seconds` | Histogram | — |
| `catalyst_compute_workspace_actions_total` | Counter | `action`, `outcome` |
| `catalyst_compute_builds_total` | Counter | `outcome` |
| `catalyst_compute_build_duration_seconds` | Histogram | — |
| `catalyst_compute_quota_rejections_total` | Counter | — |
| `catalyst_compute_workspace_pods` | Gauge | — |

### Audit log

Every mutating operation writes to `compute_audit_log`: create, start, stop, delete, runtime.build, workspaces.reconcile, workspace.access.update. Rows are retained indefinitely.

## Troubleshooting

### Workspace stuck `provisioning`

```bash
sudo kubectl get events -n catalyst-ws-<slug> --sort-by=.lastTimestamp | tail -10
sudo kubectl describe pod -n catalyst-ws-<slug>
sudo kubectl logs deployment/ws-<slug> -n catalyst-ws-<slug> --tail=50
sudo kubectl logs deployment/ws-<slug> -n catalyst-ws-<slug> -c install-packages
sudo kubectl logs deployment/ws-<slug> -n catalyst-ws-<slug> -c clone-repo
```

Common causes:
- **Image pull failure** — runtime image missing from registry or `registries.yaml` not configured on the scheduled node.
- **PVC unbound** — StorageClass name in `COMPUTE_STORAGE_CLASS` doesn't exist (`kubectl get sc`).
- **`install-packages` CrashLoopBackOff with "No solution found when resolving dependencies"** — the attached Package's pins are incompatible. `uv` prints the conflict (e.g. `pandas==2.2.0 depends on numpy<2 and you require numpy==2.1`). Fix by editing the Package: loosen the pin, or upgrade one side (e.g. `pandas==2.2.3` supports numpy 2). Delete the stuck workspace and re-launch after saving.
- **`clone-repo` fails "Remote branch <X> not found"** — branch doesn't exist on the remote. The init container falls back to the default branch automatically, but if the private-repo credentials secret is wrong it'll fail outright. Check the Git repo's `credentials_secret_ref`.
- **Workspace container exits `Completed` exit 0 right after init** — the runtime image has no `CMD` / `ENTRYPOINT`. If you rebuilt a runtime from the Manage → Dockerfile tab, verify the Dockerfile includes a `CMD`. Kaniko builds from a ConfigMap (no file context) so `COPY entrypoint.sh …` silently does nothing — inline the script via `RUN printf … > /entrypoint.sh && chmod +x /entrypoint.sh` and end with `CMD ["/entrypoint.sh"]`.
- **Status stuck at `provisioning` but pod is actually `Running 1/1`** — the status reconciler is lazy. Hit `GET /workspaces/{id}` (or open the workspace detail in the UI) to force a refresh; otherwise the background reconciler picks it up within `COMPUTE_RECONCILE_INTERVAL_SECONDS`.

### Workspace URL returns 404 / 503

```bash
sudo kubectl get ingress -n catalyst-ws-<slug>
```

- 404 from Traefik — IngressClass mismatch; confirm `ingressClassName: traefik`.
- 503 — the target Service has no ready endpoints; the pod crashed or isn't yet listening on the runtime port.

### TLS cert errors

The wildcard Secret must be present in the workspace namespace. On create:

```bash
sudo kubectl get secret wildcard-atom-tls -n catalyst-ws-<slug>
```

If missing, the provisioner's `copy_secret` failed. Check API logs for `copy_secret failed for <slug>`. Most common cause: source secret renamed or moved namespace.

### Jupyter still prompts for a token

The token is injected via `?token=` on the `/open-url` response. If you navigate directly to the workspace URL (bypassing the UI Open button), you'll see the prompt. Either always use the UI button, or copy the URL from `/workspaces/{id}/open-url`.

### Admin can't see runtimes

Confirm `compute_admin_enabled=true` and the caller has `compute` reader permission. The seed migration enables the feature flags off by default — both must be flipped.

### PVC permission errors in pod logs

Pods run as uid 1000 (`workspace`). The pod spec sets `fsGroup: 1000` with `fsGroupChangePolicy: OnRootMismatch` so the PVC mount is writable. If you still see `PermissionError: [Errno 13]`, the volume predates the fsGroup change — delete and recreate the workspace.

### Runtime build stuck `building`

Kaniko runs in `catalyst-compute-builds`. Check the Job directly:

```bash
sudo kubectl get jobs -n catalyst-compute-builds
sudo kubectl logs job/build-<slug> -n catalyst-compute-builds
```

Build state is reconciled lazily on `GET /compute/runtimes/{id}/builds/latest`. Hitting that endpoint (or refreshing the admin UI's Runtimes tab) pulls the latest status from the cluster into the DB.

## Related files

| Path | Purpose |
|---|---|
| `docker/supabase/init/18-compute-schema.sql` | DB schema + enums + seed runtimes + feature flags |
| `models/compute.py` | Pydantic request/response models |
| `core/compute/k8s_client.py` | kubernetes-asyncio wrapper (namespace/deployment/PVC/exec/stream) |
| `core/compute/repository.py` | Workspace CRUD + access + audit + read accessors |
| `core/compute/admin_repository.py` | Admin CRUD (runtimes, packages, git repos, templates, builds) |
| `core/compute/provisioner.py` | Orchestrator: compose PodSpec, create/start/stop/delete, token management |
| `core/compute/kaniko_builder.py` | Image build submission + status reconciliation |
| `core/compute/reconciler.py` | Background status + orphan cleanup loop |
| `core/compute/metrics.py` | Prometheus metrics definitions |
| `api/routes/workspaces.py` | User-facing HTTP endpoints |
| `api/routes/compute_admin.py` | Admin HTTP endpoints |
| `api/routes/compute_ws.py` | WebSocket terminal |
| `ui/src/components/workspaces/*` | Workspaces tab UI |
| `ui/src/components/compute/*` | Compute admin UI |
| `ui/src/app/compute/page.tsx` | Admin page shell |
| `k8s/system/compute-controller-rbac.yaml` | ServiceAccount + ClusterRole + builds namespace |
| `docker/compute-runtimes/*/Dockerfile` | Built-in runtime images |
| `scripts/deploy-compute-module.sh` | One-shot cluster-side deploy script |
| `scripts/enable-compute-feature.sh` | Post-deploy feature-flag toggler |
