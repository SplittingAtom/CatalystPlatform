# Workspace Picker MCP App — evidence (WS 79b07e43)

Date: 2026-10-24 · Branch `feat/foundry-mcp` · Commit `153f31d`

## Contract

- Compute `GET /foundry/workspaces/{ref}/projects`: membership-enforced (`_member_workspace_ref`: 422 bad ref, 403 non-member / service account), `ForgejoAuthz.list_org_repos(org, sudo)` — members impersonated, super-admins on the admin token; a non-super-admin without a shadow username is 403 (never the unscoped listing). Body `{workspace_ref, projects:[{ref, project_ref, name, description, private, updated_at}], count}`; repo names must match `^[A-Za-z0-9._-]{1,100}$` (not `.`/`..`), deduped, sorted. Forgejo outage → 502 `Workspace directory is unavailable`.
- foundry-mcp `list_projects` (read-only, `workspace_ref`) → `{workspace_ref, projects[], count, truncated}` (cap 500); `open_workspace_picker` (read-only, no args, `_meta.ui {resourceUri: "ui://foundry/workspace-picker", visibility: ["app"]}`) → `list_workspaces`' output from the same one call.
- Resource `ui://foundry/workspace-picker`: `text/html;profile=mcp-app`, `_meta.ui {prefersBorder: false}`, `io.splittingatom/contentHash`, `ttlMs` 3600000 public. The Foundry identity serves exactly this template; the lake templates are not readable on it, and it is not readable on catalyst-mcp.
- App: workspaces → Projects (`list_projects`) → applications (`list_runtimes` `type=application`, `project_ref=<repo>`), one `tools/call` per first expansion. Click → `ui/message` [text, resource_link]: `` `acme` `` / `` `acme/site` `` / ``application `name` (runtime_id `…`) in `acme/site` ``; link `catalyst://foundry/<ws>[/<repo>[/<runtime_id>]]` with `io.kobe/item-kind` workspace|project|application. No model context, no fullscreen. Agent Runtimes never appear (owner rule).

## ac-1 compute route

`tests/unit/test_foundry_projects.py` (8): member path Sudo=alice; super-admin Sudo=None; 403 non-member; 422 bad refs; 403 service account; invalid names dropped, dedupe + sort; no Forgejo internals (ids, urls, owner, permissions) in the body; 502 on outage; `list_org_repos` pagination via mocked `_get_all_pages`. Suite: 93 passed with `test_foundry_read.py`, `test_runtimes_list_all_authz.py`, `test_create_runtime_membership.py`.

## ac-2 tools

`go test ./...` and `-race` on foundrytools/server/app/cmd: green. `TestFrozenFieldsMatchFixture` now compares `_meta` (fixture regenerated: 14 tools, `open_workspace_picker` the only one with `_meta`); `TestOpenWorkspacePickerIsTheOnlyUITool`, `TestListProjectsShapeSortedAndProjected`, `TestListProjectsEmptyAndTruncated`, `TestListProjectsRefusalsAndArguments`; `TestFoundryToolsList` (10 read / 14 all). Conformance (`scripts/mcp/conformance.sh`, pinned CLI, `--requirements` 2026-07-28 and 2025-11-25): **PASS** for foundry-mcp and catalyst-mcp; `expected-failures-foundry.yaml` drops the two `sep-2549-resources-read-caching-hints` entries (the check now runs and passes).

## ac-3 resources

`TestFoundryIdentityServesOnlyTheWorkspacePicker`, `TestFoundryIdentityAdvertisesToolsAndItsOwnApp` (both eras advertise resources + `io.modelcontextprotocol/ui`), `TestFoundryTemplateIsServedAndHashed`, `TestResourcesReadOfAnythingElseIs32602` (+ the foundry URI on catalyst). Live (both accounts): `resources/list` = `["ui://foundry/workspace-picker"]`; `resources/read` text sha256 `dc20aa4983745d81…` == `_meta.io.splittingatom/contentHash` == committed `workspace-picker.html.sha256`; `ttlMs` 3600000.

## ac-4 app

`mcp/app/test/WorkspacePicker.test.tsx` + `foundryModel.test.ts` (9 new; suite 107): one call per first expansion with the contract arguments, none on collapse/re-expand; exact texts and resource_links for all three kinds; never model context; refresh calls `open_workspace_picker`; host refusal shown; hostile refs/ids/statuses dropped by the guards. `check-artifact`: ok, 262,670 bytes (budget 307,200); the three lake artifacts rebuilt byte-identical (Foundry icons live in `src/foundry/icons.tsx`).

## ac-5 live

`foundry-mcp@sha256:fecb32f2…` 2/2, compute `api@sha256:4f22c185…` 3/3 (digest-pinned; api/scheduler-worker untouched). Public host `https://mcp.foundry.atom.splittingatom.io/mcp`, probe `verify_live.py` (login JWT):

| Check | admin@ | claude@ |
|---|---|---|
| serverInfo / resources + ui ext | foundry / yes | foundry / yes |
| tools/list | 14 | 14 |
| `open_workspace_picker` | 7 workspaces, identity super_admin | 3 workspaces, identity member |
| `list_projects` | ml-lab → diabetes-automl, hr-predictor | featureset-demos → 30 Projects |
| applications | ml-lab/diabetes-automl → 2 `ready` (diabetes-risk-app, automl-studio) | none in the sampled Projects |
| unknown workspace | empty list (super-admin bypasses membership) | isError 403 `not a member of this Workspace` |

Not run: the ext-apps basic-host Playwright pass (CAT-241 recipe). Component behaviour is covered by vitest; the host-level screenshot run is owed before the app is announced to Kobe.
