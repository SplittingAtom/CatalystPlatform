# Foundry MCP — Phase 4 (deploy and manage workloads) evidence

Spec e369bd69 (owner amended the §3 v1 non-goals on 2026-11-07), tickets WS 524ea98b (P4-A tools), ba749f67 (P4-B update_runtime + compute route), 92441a34 (P4-C deploy + E2E). Date: 2026-11-07. Branch `feat/foundry-mcp-phase3`, commit d2a07a2.

## What shipped

| Item | Value |
|---|---|
| foundry-mcp image | `localhost:30500/catalyst/foundry-mcp@sha256:1d812fd1a536756cd083efd6bb5097e29ba4f941e823d59d2994f2b50a059773` (2/2), built from d2a07a2 |
| compute image (compute Deployment only) | `localhost:30500/catalyst/api@sha256:9fc7c59ba4e8c7d6e17f1ce33f864009551a1c69e1cc5c4d1231c1c860e2f393` (3/3); `api` + `scheduler-worker` untouched |
| tools/list | **23** (11 read-only + 12 mutations) on the public host as admin@ and claude@; new: `deploy_runtime`, `list_deploys` (read-only), `rollback_runtime`, `update_runtime`, `upgrade_runtime`, `delete_runtime` |
| New compute route | `PATCH /runtimes/{id}/settings` (`services/compute/runtime_settings.py`): owner-only; persists `app_command`/`app_port`/`app_health_path`/`cpus`/`memory_mb`, flips `config_source` to `panel` on run-setting changes, re-rolls a READY Runtime through `provisioner.reapply_workspace_deployment` (stop + start, so there is one render path) |
| Existing compute routes now reachable | `POST /runtimes/{id}/deploy`, `GET /deploys`, `POST /rollback`, `POST /upgrade`, `DELETE /runtimes/{id}` |
| Hardening | deploy `ref` must match `^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$` (no `..`), and the checkout is `git checkout <ref> --` so a path-looking ref cannot discard the working copy |

Authorization is unchanged (D-12): the MCP gates every tool with the membership-scoped Runtime lookup (agent Runtimes hidden), then compute decides. These routes are owner-only (or super-admin); a non-owner's "not your runtime" 403 is passed through.

## Review (opus, before commit)

No CRITICAL. One HIGH fixed: the settings re-roll stopped the Runtime before knowing it could start again (a building Container or an over-quota size would leave the app down or purged). Now quota and Container readiness are checked before anything is persisted or stopped; only READY Runtimes re-roll; PROVISIONING, PAUSED and transitional states answer 409 busy; a failed re-roll answers 502 without exception text. MEDIUM fixed: compute deploy ref validation (above). E2E non-owner checks now require compute's own 403 and never attempt a non-owner delete. Pre-existing LOWs filed as a follow-up: `rollback` reads deploy history before the ownership check (409 vs 400 vs 403 leaks the deploy count), `upgrade` writes the DB before the image roll and has no lock/status check.

## Tests

- Python: 490 passed across the compute/workspace/runtime/env/forgejo suites; `tests/unit/test_runtime_settings.py` has 31 (pre-checks, busy states, 502 wording, repository column updates).
- Go: `go test ./...`, `-race`, gofmt, vet, conformance (both revisions) PASS; fixture regenerated (23 tools).

## Live E2E (in-cluster, `scripts/mcp/foundry_e2e_p3.py` with `E2E_PHASE4=1`, claude@, non-admin) — **28/28 PASS**

Phase 3 steps (workspace → project → two commits → application Runtime ready, clone verified via logs) as before, then:

| Step | Result |
|---|---|
| `deploy_runtime ref=main` | `commit_sha 5b807e8` = the v2 commit from `write_project_files`; Runtime ready again after the roll |
| `deploy_runtime ref=<v1 sha>` | `commit_sha 0c1b837` = the v1 commit |
| `list_deploys` | 2 entries, then after `rollback_runtime` (no sha → previous = v2) 3 entries, newest `note: rollback`, sha `5b807e8`; DB row annotation confirms the same history |
| `delete_runtime` without confirm | refused locally, names the Runtime, nothing sent |
| `update_runtime` (`app_command` → `foundry-app-run -- env PORT=8502 python app.py`, `app_port` 8502, `memory_mb` 1024) | `rolled: true`; Runtime ready again; DB row: `app_port 8502`, `memory_mb 1024`, `config_source panel` |
| `upgrade_runtime` (no version) | compute 409 "no Container version to upgrade to" passed through: the `python-app` Container has no versioned builds, so the route is exercised but an upgrade could not be demonstrated here |
| non-owner `deploy_runtime` / `update_runtime` on a teammate's Runtime (featureset-demos a19edc97) | compute 403 "not your runtime" |
| `delete_runtime confirm=true` | `deleted: true`; `get_runtime` afterwards → 404 |
| Read regression | `f1-member` 13/13, `f2-member` 4/4 |
| Cleanup | terminated row purged, namespace deleted, Forgejo repo + org deleted (204) |

## Gotchas

- `upgrade_runtime` only works for Containers with versioned builds; the builtin `python-app` / `node-app` have none, so agents get a clean 409.
- `update_runtime` on a live app is a stop + start: the app is briefly down and its lake/model/serving credentials rotate, exactly like a resume.
- Compute's DELETE leaves the namespace and PVC for the reaper; after purging the DB row by hand, delete the namespace by hand too.

## Addendum (same day): `get_app_url` + Workspace Picker opens applications

WS be5bb56f. foundry-mcp `@sha256:5e8e70217ea6c9ef15c0ebbade63de4b52e17eccf1d2794d03c9e29161bff283` (2/2), **24 tools**. `get_app_url` returns the application URL, its access tier text and `verified` once ready; `list_runtimes` / `get_runtime` carry `url` on application rows. The Workspace Picker opens an application in a new window on click (ui/open-link via a Foundry-only bridge) and keeps an `insert` button; the three lake bundles are byte-identical. Live: public tools/list 24 as admin@; E2E `get_app_url` step passes as claude@ (url `https://<ws>.app.foundry.atom.splittingatom.io`, `verified: true`). Not run: ext-apps basic-host Playwright (owed).
