# Foundry MCP — Phase 3 (workspaces, Projects, code) evidence

Spec e369bd69, tickets WS 9cdd66a6 (P3-A compute), 240d627b (P3-B tools), 98aa26ea (P3-C deploy + E2E), b4378503 (clone token). Date: 2026-11-07. Branch `feat/foundry-mcp-phase3`, commit f30ab5d.

Owner ask: external agents connect to the Foundry MCP, create workspaces and Projects, move code into a Project, and create an application workload that runs that code.

## What shipped

| Item | Value |
|---|---|
| foundry-mcp image | `localhost:30500/catalyst/foundry-mcp@sha256:1c212b96070c50e2bf17dd8901f5f8a5576e18681fd6adf115ce3ddd9028a854` (2/2), built from f30ab5d |
| compute image (compute Deployment only) | `localhost:30500/catalyst/api@sha256:8bbbaad868d85aa94983ed7d150cc9e30ea8709ca23dae9aca5fddd591642326` (3/3); `api` + `scheduler-worker` untouched (`273b111e…`) |
| tools/list | **17** (10 read-only + 7 mutations: `start_runtime`, `stop_runtime`, `hibernate_runtime`, `create_runtime`, **`create_workspace`, `create_project`, `write_project_files`**) — verified on the public host as claude@ |
| New compute routes | `POST /foundry/workspaces`, `POST /foundry/workspaces/{ref}/projects`, `POST /foundry/workspaces/{ref}/projects/{project}/files` (`services/compute/foundry_write.py`, `foundry_files.py`) |
| Clone token (WS b4378503) | `POST /runtimes` with `project_clone_url` and no token → compute mints `read:repository` Forgejo token `catalyst-clone-<stamp>-<rand>` for the caller's own shadow user (basic auth, `forgejo-admin` secret), prunes that user's clone tokens older than 24 h, clones with it (`services/compute/clone_token.py`) |
| Manifests | `k8s/system/compute.yaml` + `FORGEJO_ADMIN_USER/PASSWORD` (secret `forgejo-admin`); `k8s/system/foundry-mcp.yaml` + `MCP_MAX_REQUEST_BODY_BYTES=8388608` (4 MiB decoded ≈ 5.6 MiB base64 JSON) |

Authorization model is unchanged (D-12): the MCP forwards the caller's credential and compute decides. Every Forgejo write is `Sudo`-impersonated as the caller's shadow user (super-admins included), so Forgejo's permissions are the second gate; service accounts are refused before Forgejo is touched.

## Security review (opus, before commit)

No CRITICAL. Two HIGH, both fixed in f30ab5d:

1. The membership gate checks the org *name* parsed from the clone URL, not the host, so a clone URL on a foreign host would have carried the minted token there → tokens are minted only when the URL's host is the platform Git host (`FORGEJO_PUBLIC_HOST`, default `git.atom.splittingatom.io`) or the in-cluster Forgejo service (`tests/unit/test_create_runtime_clone_token.py::test_foreign_git_host_never_gets_a_token`).
2. Shadow usernames collide (`a.b@x`, `a-b@y` → `a-b`; an org also answers `GET /users/{name}`) → `ensure_user` accepts an existing account only when its email is the caller's; otherwise 403 "no identity" (`test_colliding_shadow_user_*` in both suites).

MEDIUM follow-ups filed (see ledger): the clone token stays in the init container command and `.git/config` on the volume (pre-existing for the BFF path, confirmed live: `TOKEN-IN-GIT-CONFIG`); org names can squat future shadow usernames and workspace creation has no per-user cap; stale clone tokens are pruned only on the user's next mint.

## Tests

- Python: 397 passed (`tests/unit/test_foundry_write.py` 41 new, `test_create_runtime_clone_token.py` 13 new, plus every compute/workspace/runtime/env/forgejo suite).
- Go: `go test ./...`, `go test -race ./internal/foundrytools/`, gofmt, vet, conformance (both protocol revisions) PASS; frozen fixture regenerated (17 tools).

## Live E2E (in-cluster, `scripts/mcp/foundry_e2e_p3.py`, claude@ via login, non-admin)

Run 3 (`E2E_SUFFIX=07164701`) **14/14 PASS**; run 4 (`E2E_KEEP=1`, `07165000`) **13/13 PASS** then inspected by hand.

| Step | Result |
|---|---|
| tools/list | 17, the four needed tools present |
| `create_workspace mcp-e2e-…` | 201; `list_workspaces` shows it; Forgejo: org owners `['claude']`, teams `['members', 'Owners']` |
| `create_project hello-app` | 201 (private, auto_init main) |
| `create_project` in `ml-lab` (not a member) | isError 403 "not a member of this Workspace" |
| `write_project_files` (app.py + README.md) | one commit `e2e: initial app`; `app.py created`, `README.md updated` (auto_init seeded it) |
| `write_project_files` (app.py v2, delete README.md) | one commit `e2e: v2 + drop readme`; `updated` + `deleted`; Forgejo tree = `['app.py']` |
| `write_project_files` into `ml-lab/x` | isError 403 |
| `list_containers` → `python-app` | found, ready, supports application |
| `create_runtime type=application` (`foundry-app-run -- python app.py`, port 8501, health `/`) | 201 provisioning → **ready** in ~40 s |
| Clone (b4378503 ac-1) | pod `/home/workspace`: `.git app.py .foundry-venv`; `git log`: `95ad567 e2e: v2 + drop readme`, `dfdeaea e2e: initial app`, `c262793 Initial commit` |
| App runs the pushed code | `get_runtime_logs`: `foundry-app-run: exec: python app.py`; readiness on `/` passed (Service `ws-b9082e8b3f:80` → 8501) |
| Clone tokens | Forgejo lists `catalyst-clone-20261107164707-45cbf9` and `…165007-15882d`, scopes `['read:repository']`; never in any tool output or log |
| Workspace name taken | run 2 (same-minute suffix) → isError 409 "workspace name already taken" |
| Read regression | `f1-member` 13/13, `f2-member` 4/4 on the new image |
| Cleanup | compute `DELETE /runtimes/{id}` 204 ×2, terminated rows purged, orgs + repos deleted (204), namespaces terminating |

## Gotchas

- `auto_init` seeds `README.md`, so a first `write_project_files` that includes it reports `updated`, not `created`.
- Workspace slugs are global (Forgejo orgs); a second create with the same name is a clean 409.
- The app's public URL (`<subdomain>.app.foundry…`) is workspace-tier (forward-auth), so the in-cluster Service is the way to curl it unauthenticated.
- The kept-run body fetch was truncated by my own `tail`; the readiness probe on `/` and the exec log are the evidence that the app served.
