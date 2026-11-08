# Foundry MCP — deploy a Python application end to end (agent flow)

Date: 2026-11-07 · Ticket: WS abde2124 · Script: `scripts/mcp/foundry_e2e_deploy.py` (runner `scripts/mcp/foundry-e2e-deploy.sh`) · Caller: `claude@splittingatom.com` (non-admin, personal session) · Server: in-cluster `foundry-mcp` (24 tools)

## What the test does

The flow the `foundry-deploy` catalog skill prescribes, checked against what the
application actually serves, not only against Runtime status:

1. pre-flight: `tools/list`, `list_workspaces`, `get_quota`, `list_containers` (python-app)
2. `create_workspace` → `create_project` → `write_project_files` v1 (Flask `app.py`, `requirements.txt` with `flask==3.0.3`, `README.md`) = one commit
3. `create_runtime type=application` (`foundry-app-run -- python app.py`, port 8501, health `/healthz`) → poll `get_runtime` to `ready`
4. `get_app_url` (verified) → GET the public URL through Traefik + forward-auth with the caller's Bearer: `{"app":"pyapp","version":1}`; `get_runtime_logs` shows the `requirements.txt` install and the app start
5. `write_project_files` v2 → the URL still serves version 1 (a commit is not live until deployed)
6. `deploy_runtime ref=main` → ready → URL serves version 2; `list_deploys` newest = v2 and carries the provisioned commit as baseline (note `provision`)
7. `rollback_runtime` (no sha) → ready → URL serves version 1
8. `deploy_runtime ref=no-such-branch` is refused with compute's message; the app keeps serving v1
9. `delete_runtime confirm=true` → `get_runtime` 404; runner deletes the Forgejo repo + org

## Runs

| Run | Workspace | compute image | Result |
|-----|-----------|---------------|--------|
| 1 | `mcp-e2e-07235131` | pre-fix (`api@sha256:9fc7c59b…`) | 21 PASS / 1 FAIL: `rollback_runtime` → **409 "no previous deploy to roll back to"** after the first deploy |
| 2 | `mcp-e2e-07235713` | baseline fix (`api@sha256:39dc8358…`) | **27/27 PASS**; refused deploy's detail leaked `PREV:`/`PREVREF:` marker lines (cosmetic) |
| 3 | `mcp-e2e-08000108` | final (`api@sha256:0d3f01f3…`) | **27/27 PASS**; refused deploy detail is clean (`deploy failed: fatal: invalid reference: no-such-branch`) |

## Defect and fix (WS abde2124)

`annotations.deploys` on `compute_workspaces` was written only by `POST /runtimes/{id}/deploy`; the commit a Runtime was provisioned from (clone-repo init container) was never recorded. After the first explicit deploy the history held one entry and `rollback_runtime` (needs two) refused. The Phase 4 E2E deployed twice before rolling back, which hid it.

Fix in `services/compute/runtimes.py`: the deploy script echoes `PREV:` / `PREVREF:` (the working copy's HEAD) **before** `git fetch` / `checkout`; `_record_deploy_baseline` appends that commit first when the history is empty (note `provision`) or does not head at it (note `baseline`), and skips it when the deploy lands on the commit already running. Failure details are cleaned of the marker lines (`_without_markers`). Unit tests: `tests/unit/test_runtime_deploy_baseline.py` (9). Deployed compute-only by digest (api / scheduler-worker untouched; foundry-mcp unchanged, it passes compute's answers through).

## Notes for operators

- Runtime first start ≈ 2–3 min (venv + Flask install on the PV); each deploy/rollback roll ≈ 1 min.
- The public app URL accepts `Authorization: Bearer <JWT>` at forward-auth, so the test exercises Traefik → BFF `/auth/forward-app` → app; TLS is not verified by the test (the apps domain's certificate is out of scope here).
- No MCP tool deletes a workspace or Project: the runner removes the Forgejo repo + org from the `workspaces-bff` pod (`scripts/mcp/foundry_e2e_cleanup.py`).
