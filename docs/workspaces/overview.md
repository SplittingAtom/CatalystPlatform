# Workspaces — Technical Overview

Architecture and operations reference for the standalone Catalyst Workspaces
product. For the user tour see [getting-started.md](getting-started.md); for
lake access from containers see [developer-guide.md](developer-guide.md).

## Services

```
Browser ── workspaces.atom.splittingatom.io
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

## Instance model

- Instances are named `<projectTag>--<label>` where
  `projectTag = re.sub("[^a-z0-9]+", "-", f"{owner}--{repo}")` — the portal
  attributes instances to projects by this prefix (no project FK yet).
- Each instance gets its own namespace (`catalyst-ws-*`) with
  ResourceQuota/LimitRange/NetworkPolicy (kube-router enforces; kube-system
  ingress is allowed so Traefik can reach the app port).
- Provision-time inputs: runtime (container), cpus, memory_mb, storage_gb,
  optional package bundle. A pre-provision quota check rejects over-asks.
- Init containers: optional package install (`uv pip install --target
  /home/workspace/.packages`, exposed via `PYTHONPATH`) and repo clone
  (token embedded in the remote, so in-container `git push` works; guarded
  so resume never re-clones over work).
- Injected env: `CATALYST_API_URL`, `CATALYST_API_KEY` (user-bound lake
  key minted per instance), `CATALYST_ICEBERG_URI`.
- Shared visibility: `/instances?all=true` returns every user's instances
  with `owner_name`/`mine`; lifecycle mutations stay owner-only server-side.

## Runtime images

Built from `docker/compute-runtimes/*`, pushed to the Forgejo OCI registry
(`git.atom.splittingatom.io/catalyst-containers/workspace-<slug>`).
Contract: app on its port (jupyterlab 8888, code-server 8080, marimo 2718,
langflow 7860, n8n 5678, claude-code 7681), sshd on 22, uid-1000 user with
`/home/workspace` as the PVC-mounted home, config via env. Python images
preinstall `catalyst_lake`. The n8n image enables `$env` access, imports a
"Catalyst API" credential, and auto-imports `workflows/*.json` from the repo
at start. Admins can add runtimes from the **Containers** page: import an
image reference or build an inline Dockerfile (Kaniko → Forgejo registry).

## Embedded instance view & git integration

Connect opens `/instances/{id}/open` in its own tab: the runtime UI in an
iframe under a git-status bar. A shared Traefik Middleware
(`catalyst/ws-embed-headers`, applied to every workspace Ingress by the
provisioner) replaces the runtimes' frame-blocking headers with
`frame-ancestors 'self' https://workspaces.atom.splittingatom.io` — only the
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

## Reclamation (admin reaper)

The compute reconciler (60s sweep) enforces admin-tunable rules stored in
`compute_reaper_config`: hibernate instances idle beyond N hours (idle =
sustained low CPU via metrics-server; fail-safe when metrics are missing),
optionally delete instances hibernated beyond M days (off by default).
Reaped instances are stamped `Auto-hibernated (idle)`. Admin UI on the
**Instances** page: rules editor, dry-run preview, bulk actions.

## Deploy

Sync source to compute1 (`~/catalyst-src`), then:

| Component | Build | Rollout |
|---|---|---|
| Portal | `docker build -f apps/workspaces/Dockerfile .` (repo-root context) → `localhost:30500/catalyst/workspaces-app:latest` | `kubectl rollout restart deployment/workspaces-app` |
| BFF | `docker build ./services/workspaces` → `.../workspaces-bff:latest` | `kubectl rollout restart deployment/workspaces-bff` |
| compute | in the `api` image: `docker build -f Dockerfile .` | **digest-pinned**: `kubectl set image deployment/compute compute=...@sha256:<digest>` |
| Runtimes | `docker build docker/compute-runtimes/<slug>` | push to the Forgejo registry (new provisions pull it) |

Docs served in-product: guides live in `apps/workspaces/src/lib/howto.ts`
and are exposed at `/docs` (HTML) and `/docs/raw[/{slug}]` (markdown for
agents).
