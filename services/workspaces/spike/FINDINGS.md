# Sudo Impersonation Spike — Findings

**Date:** 2026-07-17 · **Target:** live Forgejo 15.0.5-rootless (deploy/forgejo) via in-cluster service · **Script:** `sudo_spike.py` (41/42 matrix pass; the one "fail" is a deliberate probe, see §3)

## Verdict

**The BFF pattern holds.** One admin token + per-request `Sudo: <username>` impersonation works across the entire v1 portal surface, and Forgejo enforces permissions for the impersonated user. The only gap is Actions **log retrieval**, which has no API in v15 (fallbacks below).

## 1. Verified working under Sudo (impersonated non-admin)

| Area | Endpoints exercised | Result |
|------|--------------------|--------|
| Org CRUD | `POST/GET/PATCH /orgs`, `DELETE /orgs/{org}` | ✅ |
| Repo CRUD | `POST /orgs/{org}/repos`, `GET/PATCH/DELETE /repos/{o}/{r}`, `POST /user/repos` | ✅ |
| Contents | `POST/PUT/GET /contents/{path}`, `GET /git/trees/{sha}?recursive`, `GET /raw/{path}` | ✅ |
| Commits/diffs | `GET /commits`, `GET /git/commits/{sha}.diff` | ✅ |
| Branches | `POST/GET /branches` | ✅ |
| Tags/releases | `POST/GET /tags`, `POST/GET /releases` | ✅ |
| PRs (ac-2) | `POST /pulls`, `GET /pulls`, `GET /pulls/{n}.diff`, `POST /pulls/{n}/merge` | ✅ |
| Actions listing (ac-3) | `GET /actions/tasks`, `GET /actions/runs` | ✅ (after unit fix, §4) |
| Permission enforcement (ac-4) | impersonated user reading another user's private repo/contents | ✅ 404 as required |

A real workflow was executed end-to-end (temporary `forgejo-runner` on
compute1, label `docker`); run status reached `success` and is visible via
the Sudo'd task list.

## 2. Gap: Actions log retrieval (v15)

All of these return **404** on 15.0.5, with token+Sudo, for a completed run:

- `GET /api/v1/repos/{o}/{r}/actions/runs/{run}/jobs`
- `GET /api/v1/repos/{o}/{r}/actions/jobs/{id}/logs`
- `GET /api/v1/repos/{o}/{r}/actions/tasks/{id}/logs`
- web route `/{o}/{r}/actions/runs/{n}/jobs/{j}/logs` with token or basic auth (session-only)

**Fallbacks, in preference order:**

1. **Upgrade path (recommended):** Forgejo v16.0.0 (released 2026-07-16)
   targets Gitea 1.24 API parity, which includes the actions runs/jobs/logs
   API. Re-probe on v16; adopt when we take that upgrade. Portal v1 ships
   run *listing* (works today) and links logs behind this.
2. **Storage-side read:** actions logs are wired to MinIO
   (`[storage.actions_log] STORAGE_TYPE=minio`; init log confirms
   `Creating Minio storage at 192.168.1.5:9000:forgejo base path actions_log/`).
   Logs live in DBFS during a run and transfer to storage asynchronously —
   transfer was *not observed* inside our probe window, so verify timing
   before relying on this for completed-run log views.
3. **Session-cookie proxy** of the web log routes — brittle, last resort.

## 3. Findings that shape the identity ticket

- **PAT minting rejects token auth** (`POST /users/{u}/tokens` with admin
  *token* → 401 — deliberate probe, expected). With admin **basic auth** it
  works and returns the new token (201, verified). The BFF/identity sync
  needs the admin *password* (or a dedicated basic-auth credential) for PAT
  provisioning — the admin token alone is not enough.
- **SSH key provisioning works admin-side:** `POST /admin/users/{u}/keys` → 201.
- `/api/v1` is intentionally **not** routed on `git.atom` — the BFF must use
  the in-cluster service (`forgejo-http.catalyst:3000`), which is also what
  this spike did.

## 4. Config traps discovered (already fixed in deploy/forgejo)

- **`repo.actions` must be in `DEFAULT_REPO_UNITS`** — with the trimmed unit
  list, new repos 404 on every `/actions/*` API. Fixed:
  `DEFAULT_REPO_UNITS: repo.code,repo.releases,repo.pulls,repo.actions`.
- **Runner RPC needs `/api/actions`**, which the filtered `git.atom` ingress
  does not expose. In-cluster runners register against the internal service
  URL (what we did). If external runners are ever needed, `/api/actions`
  must be added to the machine-surface ingress.
- `[storage.actions_log]` does not inherit the global `[storage]` minio type
  automatically — set explicitly.

## 5. Residual spike infra

- A `forgejo-runner` (v12.13.0) container runs on compute1 (docker, name
  `forgejo-runner`, registered as `compute1-spike`, label
  `docker:docker://node:20-bookworm`, instance = in-cluster service URL).
  Keep for portal/jobs development; replace with an in-cluster runner
  deployment as part of the jobs work. Remove with
  `sudo docker rm -f forgejo-runner`.
- Admin PAT for spikes stored at `~/.spike-token` on compute1 (delete when
  BFF work lands its own credentials).
