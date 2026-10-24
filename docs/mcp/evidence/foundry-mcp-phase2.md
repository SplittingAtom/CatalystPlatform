# Foundry MCP — Phase 2 (mutations) evidence

Spec e369bd69 §6 Phase 2, ticket F5 (a69ab40e). Date: 2026-10-24. Branch `feat/foundry-mcp`.

## What shipped

| Item | Value |
|---|---|
| foundry-mcp image | `localhost:30500/catalyst/foundry-mcp@sha256:437379916fffbfaaa1c799e7c0edee1a3a662b9a4c30aa13c899ae4190ab1f69` (2/2), built from 2ad7baf |
| Kill switch | `MCP_FOUNDRY_ENABLE_MUTATIONS=true` (manifest `k8s/system/foundry-mcp.yaml`, applied; set `"false"` + apply to hide the four tools again) |
| tools/list | **12** (8 read-only + `start_runtime`, `stop_runtime`, `hibernate_runtime`, `create_runtime`; `readOnlyHint` false on the four) — verified on the public host `https://mcp.foundry.atom.splittingatom.io/mcp` as claude@ |
| compute image (compute Deployment only) | `localhost:30500/catalyst/api@sha256:e304f9a0092b88a927dfbdfdb883173e49851a91672881156c46e714237fd01a` (3/3); `api` + `scheduler-worker` untouched (`88d36533…`) |
| Guardrails | per-principal 2 concurrent (-32013), sliding-window 10/min (-32014 `rate_limited`, `retry_after_seconds`), `confirm_self` for own Runtimes, membership pre-check before `POST /runtimes`, `type` ∈ development\|application |

## Compute hardening first (owner G3 decision 4)

| Ticket | Fix | Live check (in-cluster, as claude@ — member of demo-ws, featureset-demos, identity-ws) |
|---|---|---|
| WS c17e48c1 `GET /runtimes?all=true` | non-admins get own rows + rows attributed to a Forgejo org they belong to (one `list_user_orgs` call; service accounts / Forgejo errors → own rows). Kept for ordinary members because the portal BFF Project page depends on `all=true`. | `all=true` → **2 rows** (own agent pod in foundry-demo + the featureset-demos teammate dev Runtime) vs **25** for admin@ (orgs analytics-team, catalyst, featureset-demos, foundry-demo, ml-lab, showcase, unattributed) |
| WS 7645a06e `POST /runtimes` | `_require_scope_membership`: membership of `workspace_ref` AND the clone-URL org before any quota read / provisioning; plain clone-URL shape enforced (400), `git clone` quoted | clone URL `…/foundry-demo/anything.git` → **403** "You are not a member of workspace 'foundry-demo'"; `…/showcase/titanic.git` → 403; `workspace_ref=foundry-demo` → 403 |

Unit tests: `tests/unit/test_runtimes_list_all_authz.py`, `tests/unit/test_create_runtime_membership.py` (+ clone-command quoting in `test_serving_model_runtime_type.py`); 514 passed on `-k "workspace or runtime or agent or compute or provision"`. Security review (opus) of 6504fbf: **no CRITICAL/HIGH**; MEDIUM follow-ups filed WS 9075ac2f (resume re-injects secrets without membership re-check) and WS 6dcd3d2f (org membership vs restricted-repo Project secrets); LOWs fixed in 2ad7baf.

## Two-account mutation E2E (live, in-cluster, script `e2e_f5.py`)

Accounts: admin@ (super_admin) and claude@ (member). Throwaway development Runtimes (code-server, 0.5 CPU / 1 GiB / 2 GB): admin `foundry-demo-diabetes-automl--mcp-e2e-a` (b26cea36), member `featureset-demos-netflix-titles--mcp-e2e-m` (11489cac).

| # | Step | Result |
|---|---|---|
| 1 | admin tools/list | 12, four mutation tools present |
| 2 | admin `create_runtime` foundry-demo/diabetes-automl | created, status provisioning, name `foundry-demo-diabetes-automl--mcp-e2e-a` |
| 3 | member tools/list | 12 |
| 4 | member `create_runtime` in foundry-demo (non-member) | refused by the pre-check: compute 403 "not a member of this Workspace", nothing created |
| 5 | member `create_runtime` type=agent | schema rejection (`enum: agent does not equal any of: [development application]`) |
| 6 | member `create_runtime` featureset-demos/netflix-titles | created, `featureset-demos-netflix-titles--mcp-e2e-m` |
| 7 | member `stop_runtime` on admin's foundry-demo Runtime | 403 not a member |
| 8 | member `start_runtime` on teammate's featureset-demos Runtime (member, non-owner) | compute 404 "Workspace not found" passed through (ownership-scoped lifecycle) |
| 9 | member `hibernate_runtime` on showcase Runtime (non-member) | 403 not a member |
| 10 | both: Runtime reaches **ready** (compute's healthy status; the script expected `running`, hence 4 cosmetic FAIL lines) | ready |
| 11 | both: `stop_runtime` without `confirm_self` | refused with the explanatory message, nothing changed |
| 12 | both: `stop_runtime` confirm_self → stopped; `start_runtime` → provisioning → ready; `hibernate_runtime` confirm_self → stopped | all ok, `action` echoed |
| 13 | member: repeated `hibernate_runtime` | `-32014 rate_limited` after 14 calls — the limiter is per replica (2 replicas, round-robin), so ~20/min effective; documented in the notice |
| 14 | member `get_runtime` while rate-limited | reads unaffected |
| 15 | cleanup: compute `DELETE /runtimes/{id}` as each owner | 204 both; rows → terminated; namespaces `catalyst-ws-8a82d46e33` / `catalyst-ws-207298faee` Terminating (deletionTimestamp 13:29:01Z); Longhorn volumes gone; the two terminated rows purged by SQL (`compute.compute_workspaces` terminated count 0, total 25) |

25/29 script checks passed; the 4 failures are the `running` vs `ready` expectation, every mutation succeeded.

## Findings

- **Forgejo requires sign-in for every repository** (anonymous `git ls-remote` is refused, `/explore` 404). With the owner's "public repos only" decision, `create_runtime` today always yields a Runtime with an empty workspace (clone-repo init container ignores the clone failure). Tool description and notice say so; compute-minted clone tokens for members: **WS b4378503**.
- MCP connection registry (`compute.mcp_connections`) has no Foundry entries (only `mcp-test` notes registrations) → no agent connection flips to `needs_reconsent`; Kobe is not connected to this host. Re-pin note kept in the notice for clients that pin tool hashes.
- Status vocabulary: compute reports a healthy Runtime as `ready` (not `running`); `provisioning` while starting; `stopped` for both stop and hibernate.

## Regression (read suites on the enabled image)

See the run ledger entry for the suite tallies.
