---
name: Foundry deploy
description: Deploy and manage workloads (Runtimes) on Catalyst Foundry through the Foundry MCP server — create a workspace and Project, commit code, provision an application or development Runtime, wait for it to become ready, get its URL, redeploy new commits, roll back, resize, stop, start or delete it, and diagnose a crashed one from its logs. Use whenever the user asks to deploy, ship, host, publish, run or launch an app, service, dashboard, Streamlit/FastAPI/Flask/Node app, notebook or dev environment on Foundry, mentions a Foundry workspace, Project, Runtime or workload, or asks why a Foundry app is down — even if they do not say "Foundry" but want something running "on the platform".
metadata:
  catalyst:
    default_enabled: false
---
# Foundry deploy

Foundry is Catalyst's workload platform. Everything is done with the tools of the
**Foundry MCP server** (`https://mcp.foundry.atom.splittingatom.io/mcp`,
authenticated with the caller's Catalyst key as `X-API-Key: pk_live_…` or a
`Bearer` JWT). The tools act **as the caller**: workspace membership, permissions
and quotas are theirs, so what you can see and change is exactly what they can.

The model has three levels:

| Level | What it is | Identifier |
|-------|------------|------------|
| **Workspace** | a team space (a Forgejo organization) | `workspace_ref`, a slug such as `acme` |
| **Project** | a Git repository inside a workspace | `project_ref`, the repo name such as `hello-app` |
| **Runtime** | a workload running a Project: an **application** (long-running service with a URL) or a **development** environment (JupyterLab, code-server, Marimo, Claude Code) | `runtime_id`, a UUID |

Only `development` and `application` Runtimes can be created with the Runtime
tools this skill describes. `agent` Runtimes belong to another surface; if asked
for one, say so.

**Models, and the usual path for an application, are a different set of tools.**
The Foundry MCP server also has task tools: `deploy_model`, `test_model`,
`deploy_app`, `get_deployment`, `rollback_deployment`, `share_deployment`,
`release_update` and `delete_deployment`. They need no Container id, port or
subdomain, create everything private, and return at once so that the caller
polls `get_deployment`. To deploy a model, or a model with an application that
calls it, use those; the "Deploy to Foundry" skill (`skills/deploy-to-foundry/`
in the platform repository) says how. Use the Runtime tools below for
development Runtimes and where you need their finer control.

## Before you change anything

1. `list_workspaces` — confirms the key works and shows the workspaces the caller
   belongs to. An empty list with a reason means a service-account key
   (`sk_live_`): those have no workspace identity. Ask for a personal key.
2. `list_projects` and `list_runtimes` for the target workspace — reuse an existing
   Project or Runtime when one matches what the user wants; never create a
   duplicate because you did not look.
3. `get_quota` — how many more application / development Runtimes the caller may
   start. If `remaining` is 0, stop and tell the user which Runtime to stop or
   delete; do not pick one yourself.
4. `list_containers` — the Container catalog. Pick one whose `status` is `ready`
   and whose `supported_types` includes the type you need. Pass its `id` (UUID),
   not its slug. Common choices:

| Container | Type | Default port | Use |
|-----------|------|--------------|-----|
| `python-app` | application | 8501 | any Python service: Streamlit, FastAPI, Flask, Django, plain script |
| `node-app` | application | 3000 | any Node.js service |
| `jupyterlab`, `code-server`, `marimo`, `claude-code` (and `-ai` variants) | development | — | interactive environments |

Mutations are limited to **2 in flight and 10 per minute per caller**. Make
mutating calls one at a time; a "retryable" error means wait about a minute.

## Deploy an application (the main flow)

### 1. Workspace and Project

- Existing workspace → skip. Otherwise `create_workspace` with `name` = slug
  (2–40 chars, lower-case letters, digits and `-`, starting with a letter). The
  caller becomes its owner.
- Existing Project → skip. Otherwise `create_project` with `workspace_ref`,
  `name` (letters, digits, `.`, `_`, `-`, ≤ 100), optional `description`
  (≤ 500); `private` defaults to true. A new repo is seeded with a `README.md`.

### 2. Write the code

`write_project_files` commits 1–100 files in one commit (`files: [{path,
content, encoding?, operation?}]`, `message`, `branch` default `main`). Paths
are relative, no `..`; the total is ≤ 4 MiB; use `encoding: base64` for binary.
It **overwrites and deletes without confirmation**: when editing an existing
Project, read what is there first (clone URL from `list_projects`, or ask) and
only send the files you mean to change.

Rules for the app itself:

- **Bind `0.0.0.0` on the port you will declare as `app_port`.** Do not rely on
  a `PORT` env var being set. Default to the Container's port (8501 Python,
  3000 Node) unless the user wants otherwise.
- **Declare dependencies**: `requirements.txt` (installed by `pip` into a venv on
  the Runtime's volume on first start) or `package.json` (`npm install`). Pin
  versions you know exist.
- **Have a cheap health endpoint** that returns 200 once the app is up; it
  becomes `app_health_path`. Streamlit already has `/_stcore/health`.
- Lake access is opt-in for an application. It gets `CATALYST_API_URL` and
  `CATALYST_API_KEY` only when the repo-root `foundry.yaml` lists the tables it
  reads under `app.lake_tables` (`catalog.namespace.table`); the key can then
  run a single `SELECT` on those tables through `POST /query/sql` and nothing
  else. With no list there is no key. Development Runtimes still get the
  owner's key. Never write keys into the repo.
- **Do not add `command`, `port` or `health_path` to a `foundry.yaml`** unless
  the user asks. A repo-root `foundry.yaml` (`app: {command, port,
  health_path}`) overrides them for **every** application Runtime created from
  that Project, and silently breaks projects that also run AutoML Studio. A
  `foundry.yaml` holding only `app.lake_tables` does not change how the
  application starts.

### 3. Create the Runtime

`create_runtime` with:

| Argument | Value |
|----------|-------|
| `workspace_ref`, `project_ref` | from steps above |
| `type` | `application` |
| `container_id` | UUID from `list_containers` |
| `name` | human name (≤ 200 chars) |
| `label` | short slug `^[a-z0-9][a-z0-9-]{0,30}$`; the Runtime is named `<workspace>-<project>--<label>` |
| `subdomain` | lower-case letters, digits, `-` (≤ 63); the app is served at `https://<subdomain>.<apps domain>`; pick something unique such as `<workspace>-<project>` |
| `app_command` | `foundry-app-run [--ensure pkg]... -- <command>` (see below) |
| `app_port` | the port the app binds |
| `app_health_path` | starts with `/` |
| `cpus`, `memory_mb`, `storage_gb` | optional; defaults are fine for small apps, use `memory_mb: 2048` or more for data-heavy ones |

`foundry-app-run` is the bootstrap inside the `python-app` / `node-app` images:
it creates or reuses a venv on the volume, installs `requirements.txt` /
`package.json`, installs any `--ensure` extras (Python only), then execs the
command. Typical commands:

```text
# Streamlit                      app_port 8501   app_health_path /_stcore/health
foundry-app-run --ensure streamlit -- streamlit run app.py --server.port 8501 --server.address 0.0.0.0 --server.headless true

# FastAPI                        app_port 8000   app_health_path /healthz (define it)
foundry-app-run --ensure fastapi uvicorn -- uvicorn main:app --host 0.0.0.0 --port 8000

# Flask / plain Python           app_port 8501   app_health_path /
foundry-app-run -- python app.py

# Node.js                        app_port 3000   app_health_path /
foundry-app-run -- node server.js        (or:  foundry-app-run -- npm start)
```

The result is the new Runtime with status `pending` or `provisioning`. Keep its
`id`.

### 4. Wait until it is ready

Poll `get_runtime` about every 10–15 seconds. Statuses go `pending` →
`provisioning` → `starting` → `ready` / `running`. A first start installs
dependencies and can take several minutes; allow up to 8 minutes before calling
it stuck. Stop polling on `error` or `failed`.

On failure, `get_runtime` carries the pod health (`crashed`, `degraded`) with
the crash reason and the previous container's last lines; `get_runtime_logs`
(`tail` ≤ 500) has the rest. Usual causes, in order: the app is listening on the
wrong port or `127.0.0.1`; a dependency failed to install (typo or missing
version); the health path returns non-200; out of memory (raise `memory_mb`
with `update_runtime`). Fix the code with `write_project_files` and then
`deploy_runtime` (next section); fix command, port, health path or sizing with
`update_runtime`.

### 5. Hand it over

`get_app_url` returns the URL, whether it was verified live (`verified`) and
the access tier: `private` (owner only), `workspace` (members, after signing in
to Catalyst), `authenticated` (any Catalyst login) or `public`. Report the URL
and the tier, and say that the app does not pick up new commits until it is
deployed.

## Update a running application

A running application keeps serving the commit it was started from. After
`write_project_files`:

1. `deploy_runtime` with `ref` = `main`, a tag or a commit sha. Compute
   installs the commit's dependencies, checks the ref out, records the deploy
   and restarts the pod. If the install fails the call fails with pip's last
   lines, nothing is deployed and the previous version keeps running: fix
   `requirements.txt`, commit and deploy again.
2. Wait for ready as above (every roll passes through `starting`).
3. Check `get_app_url` and, if the user asked for a behaviour change, verify it
   from the logs or by describing what to check.
4. If the new version is broken, `rollback_runtime` (no `sha` = the previous
   deploy; or a `sha` from `list_deploys`, which keeps the last 5). The commit
   the Runtime was provisioned from is in the history (note `provision`), so
   rolling back right after the first deploy works. Tell the user you rolled
   back and why.

`update_runtime` changes `app_command`, `app_port`, `app_health_path`, `cpus`
or `memory_mb` (only the fields given); `rolled` in the result says whether the
pod restarted now or the values apply on the next start. `upgrade_runtime`
moves the Runtime to a newer version of its Container, keeping the volume.

## Create a development Runtime

Same `create_runtime`, with `type: development`, a development Container, no
`subdomain` / `app_*` fields. The Project is cloned into it. There is no URL
from these tools: development Runtimes open through the Foundry portal
(`https://foundry.atom.splittingatom.io`, the workspace's Project page), so
point the user there once the status is `ready`. Idle development Runtimes are
hibernated automatically; `start_runtime` resumes them with the volume intact.
Code edited inside a Runtime reaches the Project through the portal's Commit
action (it pushes as the user); a Runtime that was deployed or rolled back by
commit sha is detached, so deploy `main` first if the user wants to commit from it.

## Lifecycle and cleanup

| Want | Tool | Notes |
|------|------|-------|
| resume a stopped Runtime | `start_runtime` | needs editor access; Runtime must be stopped or in error |
| stop (keep the volume) | `stop_runtime` | ends any open session; `confirm_self: true` is required for a Runtime the caller owns |
| hibernate | `hibernate_runtime` | development only; applications answer 409 → use `stop_runtime` |
| destroy | `delete_runtime` with `confirm: true` | irreversible: volume and URL are gone |

**Ask the user before stopping or deleting anything**, and name the Runtime
(`name`, `id`, Project) in the question. Never delete to free quota on your own
initiative. No tool deletes a workspace or a Project.

## Reading refusals

- **403**: the caller is not a member of that workspace, or their key lacks the
  workspaces contributor permission (an admin adds them to the "Foundry
  Builders" group). Personal keys are never super-admin even when the user is.
- **404 / "not found"** for a Runtime you listed a moment ago: wrong
  `workspace_ref`, or it is an Agent Runtime, which these tools do not manage.
- **409**: the Runtime is locked, already starting, or an application being
  hibernated.
- **429**: the per-type Runtime cap (`get_quota`) or the mutation rate limit.
  Quota needs the user's decision; the rate limit needs a minute.
- A tool result marked as an error passes compute's own message through. Quote
  it; do not retry the same call unchanged more than once.

## Report

When you are done, reply in markdown with:

1. **What exists now**: workspace, Project, Runtime name and id, Container,
   type, final status.
2. **Where**: the app URL and its access tier, or the portal location for a
   development Runtime.
3. **What you changed**: the commit(s) written (message and files), the deploy or
   rollback performed, any settings changed.
4. **Anything pending**: a quota the user must clear, a deletion you are waiting
   for them to confirm, a dependency you could not verify.

Do not paste raw tool JSON unless asked.
