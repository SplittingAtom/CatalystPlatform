---
type: contract
project: Catalyst Foundry
spec: WS e369bd69 "Foundry MCP" (ticket F0 research)
upstream: catalyst-compute (services/compute, FastAPI, in-cluster http://compute:8000)
verified-against: branch feat/foundry-mcp @ 4955686 (read-only; no cluster contact)
---

# Foundry MCP: upstream REST contract (compute service)

What the Go tool handlers in `mcp/` (Foundry profile) proxy, and what hostile-upstream
test fixtures must model. Every claim cites `file:line` in the repo at the commit above.
Nothing here was exercised against the live cluster: shapes come from the Pydantic models,
serializers and route code. Where a live check would change a conclusion, it is listed in
"Open design questions".

Terminology: the portal says "Workload"; compute says "Runtime" (route `/runtimes`) and
the DB row is `compute_workspaces` / Pydantic `Workspace`. A "Container" is a Runtime
*definition* (image). A Foundry "Workspace" is a Forgejo org. Do not confuse the compute
`Workspace` model with a Foundry Workspace.

---

## 0. Cross-cutting facts

### 0.1 Service, auth, and the credential the MCP forwards

- App wiring: `services/compute/main.py:54-56` adds GZip, Timeout, Auth middleware; Auth is
  added last so it is outermost (auth runs first, then the timeout wrapper). Routers
  mounted at `main.py:70-126`. Runtime reads are `services/compute/runtimes.py`,
  Container/capacity are `services/compute/native.py`, Reactions are
  `services/compute/reactions.py`.
- Auth is `api.middleware.auth.AuthMiddleware` (`main.py:56`), the same class as the
  datalake API. It accepts:
  - `X-API-Key: <key>` (`api/middleware/auth.py:343-362`), or
  - `Authorization: Bearer <key>` when the bearer starts with `pk_live_` or `sk_live_`
    (`auth.py:364-370`), or
  - `Authorization: Bearer <GoTrue JWT>` (also cookie `sb-access-token` and `?token=`;
    `auth.py:310-340`).
  An API key present wins over a JWT (`auth.py:594-616`). A bad key is `401
  {"detail":"Invalid API key"}`, a bad JWT `401 {"detail":"Invalid or expired token"}`, none
  `401 {"detail":"Not authenticated"}` (`auth.py:603,613,616`, shape from
  `cors_error_response` `auth.py:195-205`).
- The positive resolution is cached per credential (`auth.py:653,670,773`, `_resolved_auth_cache`);
  revocation takes up to the cache TTL to bite. The MCP's own introspection cache (60 s max)
  stacks on top.
- `/healthz` is in `PUBLIC_ENDPOINTS` (`auth.py:229` inside `PUBLIC_ENDPOINTS` at `:226`, comment "catalyst-compute / k8s probes").
- `/runtimes*`, `/containers`, `/capacity`, `/reactions` are NOT in `ENDPOINT_MODULE_MAP`
  (`auth.py:56-84`, only `/workspaces` and `/compute` are), so the "module is public"
  anonymous-user path never applies to them.
- Because the browser BFF only accepts GoTrue Bearer JWTs (`services/workspaces/app/auth.py:47-61`,
  HS256 decode, requires `sub` and `email`), **the MCP cannot go through the BFF** with
  `pk_live_`/`sk_live_` keys. It must call compute directly. The BFF itself does exactly
  that, forwarding the caller's `Authorization` header verbatim (`routes/instances.py:35-44`,
  `COMPUTE_SERVICE_URL` default `http://compute:8000`, `instances.py:28`).

### 0.2 What `CurrentUser` looks like per credential

`CurrentUser` is frozen (`models/auth.py:428-448`): `id, supabase_id, email, display_name,
role, groups, is_super_admin, effective_permissions, is_service_account`.

| Credential | `id` | `email` | `is_super_admin` | Groups | Source |
|---|---|---|---|---|---|
| GoTrue JWT | `users.id` | real email | per role | real | `auth.py:760-772` |
| `pk_live_` personal key | owner's `users.id` | **owner's real email** | **always False** | owner's groups | `core/user_api_keys_repository.py:678-690` (`:685`), `user_management` forced to NONE (`:667-674`) |
| `sk_live_` service account | `service_accounts.id` (NOT a `users.id`) | `"<sa-name>@service-account.local"` | always False | none | `core/auth_repository.py:1397-1407` (email at `:1399`) |

Consequences used throughout this document:

- A `pk_live_` key behaves as its owner for ownership (`owner_id == user.id`), for
  group-granted access, and for Forgejo identity (real email), minus super-admin.
- An `sk_live_` key has no Forgejo identity. `forgejo_username_for` (below) would turn
  `ci-bot@service-account.local` into the Forgejo username `ci-bot`. Service account names
  are unique among service accounts (`docker/supabase/init/01-catalyst-app-schema.sql:281`)
  but nothing stops one from colliding with a real user's email local-part. See Open Question 4.
- `sk_live_` ids are not in `users`; `compute_workspaces.owner_id` is `NOT NULL REFERENCES
  users(id)` (`docker/supabase/init/18-compute-schema.sql:213`). An SA-created Runtime is
  expected to fail at insert (500). Not verified live.

### 0.3 Feature gate: `require_workspaces_enabled`

`api/routes/workspaces.py:92-100`. Every route in this document depends on it. It reads the
feature flag **`workspaces_enabled`** from the app DB (`ConfigRepository.get_flag`) on every
request (no cache) and returns:

- `404 {"detail":"Workspaces feature is not enabled"}` when the flag is missing or off
  (so an upstream 404 does NOT mean "unknown id"; check `detail`),
- `500 {"detail":"Application database not configured"}` if no DB URI.

The compute startup also only starts the reconciler/dispatcher when the flag is on
(`main.py:145,158,171,182`). `/versions` additionally needs `compute_admin_enabled`
(`api/routes/compute_admin.py:89-97`).

### 0.4 Timeout

`TimeoutMiddleware` (`main.py:55`, `api/middleware/timeout.py:109-173`): default
`REQUEST_TIMEOUT=30.0` s (`timeout.py:25`). Exempt paths are only `/health`, `/metrics`,
`/docs`, `/openapi.json`, `/redoc` (`timeout.py:57-63`; **`/healthz` is not exempt**, harmless
because it is instant). Agent `/agents/**/invoke` gets 1800 s (`:92-93`). Everything in this
document (including `/runtimes/{id}/logs`, `start`, `stop`, `POST /runtimes`) is under the
**30 s cap**. On expiry the upstream returns:

```json
{"detail": "Request timed out after 30.0 seconds", "error": "gateway_timeout",
 "path": "/runtimes/…", "timeout_seconds": 30.0}
```
with status **504**. This is the one error body that is not `{"detail": <str|list>}` only; it
has extra keys. Note `asyncio.wait_for` cancels only async handlers; sync/threadpool work
(`run_in_threadpool` DB calls) keeps running after the 504. The MCP's own default upstream
timeout is 120 s (`mcp/README.md`), so for compute the **upstream 504 will always win**.
Set the Foundry profile's per-call timeout to about 35 s so the MCP surfaces compute's 504 as
`upstream_timeout` rather than racing it. `POST /runtimes` and `start` do real k8s work and
can approach the cap (see section 12).

### 0.5 Error shape

FastAPI default: `{"detail": "<string>"}` for `HTTPException`. Exceptions to model in fixtures:

- Pydantic/path validation: `422 {"detail": [{"type":"uuid_parsing","loc":["path","runtime_id"],
  "msg":"…","input":"…","ctx":{…}}]}`; **`detail` is a list of objects, not a string**, and echoes
  `input` (the caller's raw value).
- Gateway timeout: see 0.4 (extra keys).
- Auth failures: `{"detail":"Not authenticated" | "Invalid API key" | "Invalid or expired token"}`
  (+ CORS headers).
- Uncaught exception: Starlette returns **plain text** `Internal Server Error`, status 500,
  content-type `text/plain`. Known trigger: `GET /runtimes/{id}/metrics` with a non-UUID id
  (`runtimes.py:706-709` takes `runtime_id: str`, then `UUID(runtime_id)` at `:136` raises
  `ValueError`, no handler). The MCP must validate ids itself.
- `EnvVarError` has a handler (`main.py:129-133`) but only env routes raise it.
- Response bodies are gzip-encoded when over 1000 bytes (`main.py:54`) if the client sends
  `Accept-Encoding: gzip`. Go's `net/http` transparently decompresses only when it set the
  header itself. A decompression-bomb fixture is worth having; the MCP's 16 MiB cap
  (`MCP_MAX_RESPONSE_BYTES`) must apply to the **decoded** size.
- Several handlers return 200 with a sentinel string instead of an error (logs, section 3).

### 0.6 Runtime id format (path-segment validation)

Runtime ids are UUIDs (`w.id`, `models/compute.py:470`; routes type the segment as `UUID`:
`runtimes.py:312,319,326,333,534,643,650,657,719,743,999`). FastAPI/Pydantic accepts forms the
Go side should **reject**: uppercase, no hyphens (32 hex), `{…}` braces, `urn:uuid:` prefix. The
MCP should enforce `^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$` (after
lowercasing, or reject uppercase) and then use `url.PathEscape`. Never interpolate raw tool
input: the sibling literal routes `GET /runtimes/quota` (`runtimes.py:267`) and
`GET /runtimes/usage/by-reaction/{id}` (`:758`) share the prefix, and the literal `quota` is
only safe because it is **declared before** `/{runtime_id}` (`runtimes.py:277-278`). An id of
`quota` therefore never reaches `get_runtime`, and `../` or `%2f` in an unvalidated segment
could re-target another route.

The slug (`w.slug`, `^[a-z0-9][a-z0-9-]{1,62}$`, `models/compute.py:421-425`) is NOT a path
key anywhere in compute; routes are id-addressed.

### 0.7 Visibility rules (three different ones)

| Rule | Where | Meaning |
|---|---|---|
| **R-list** | `repository.py:191-238` via `runtimes.py:72-77` | owner, OR group with a `compute_workspace_access` grant for a group the user is in; or everything when `is_super_admin` **or `all=true`** |
| **R-access** (`_require_workspace_access`) | `workspaces.py:117-150` | super-admin passes; owner = admin; else `resolve_workspace_access` (`docker/supabase/init/18-compute-schema.sql:451-490`: owner, super_admin role, max group grant), `None` -> **404** `"Workspace not found"` (hides existence); rank < required -> 403 `"Requires <level> access to workspace"` |
| **R-owner** (`_owns_or_super`, `_owned_or_403`) | `runtimes.py:714-715,873-879,1010-1011` | owner or super-admin only; else **403** `"not your runtime"` |

None of these is Foundry-org (Forgejo) membership. See section 9 and Open Question 1.

### 0.8 Module permission gating

`_require_module_read` = `workspaces` module READER (`workspaces.py:103-110`);
`_require_module_edit` = CONTRIBUTOR. Applied on `get`, `logs`, `injected-env`, `create`
(edit), but NOT on list, health, metrics, usage, start/stop/hibernate (these use R-access/R-owner
only). A service account or personal key whose role lacks `workspaces` gets `403
"Workspaces read access required"` / `"Workspaces edit access required"` on the gated routes.

---

## 1. `list_runtimes`: `GET /runtimes`

**Handler**: `runtimes.py:246-250` -> `_list_runtimes` (`runtimes.py:62-128`). Deprecated twin
`GET /instances` (`runtimes.py:1029-1033`, adds `Deprecation: true` header). Use `/runtimes`.

**Query**: `all: bool = false`. (There is no `type`, `status`, `project_ref`, pagination or
limit parameter; the response is the full set, `ORDER BY created_at DESC`,
`repository.py:234`.)

**`all` semantics (important)**: the code is

```python
is_super_admin = all or getattr(user, "is_super_admin", False)   # runtimes.py:75
```
So **`all=true` turns the query into the super-admin query for ANY authenticated caller**:
every non-terminated Runtime of every user, with `owner_id`, `owner_name`, `status_message`,
`namespace`, `ssh_nodeport`. The docstring (`:62-67`) says "the portal checks project access
first". There is no server-side check. The BFF relies on that (`instances.py:90-94` filters by
`project_ref` after fetching `all=true` (by name prefix until CAT-422); `compute_admin.py:147-151`; `apps_launcher.py:150`).
Terminated rows are always excluded (`include_terminated=False`, `:76`; `repository.py:225-226`).

> **MCP rule**: never pass `all=true` on behalf of an end user without re-filtering by a
> membership check the MCP can trust (there is none today; Open Question 1). Default (no
> `all`) returns owner + group-granted only, which is the safe superset of "mine".

**Side effect**: up to 5 rows in `pending|provisioning|starting|stopping` are reconciled against
k8s before serializing (`:84-102`, `_LIST_REFRESH_MAX_ROWS = 5` at `:42`). Failures are swallowed
(`return_exceptions=True`). Latency therefore depends on k8s; budget for seconds, not ms.

**Auth**: any authenticated user (R-list). No module permission check. `sk_live_` key: no
groups and `id` not an owner, so the default call returns `[]` unless a group grant exists.

**Response** `200`: a bare JSON **array** (not an envelope) of objects, built by hand at
`runtimes.py:104-127` (this is not the `Workspace` model):

```json
[
  {
    "id": "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f60",
    "slug": "acme-site-dev-x7k2",
    "name": "acme-site--dev",
    "status": "ready",
    "type": "development",
    "subdomain": null,
    "access_tier": "workspace",
    "project_ref": "acme/site",
    "container_id": "a1b2c3d4-0000-4000-8000-00000000c0de",
    "container": "JupyterLab",
    "cpus": 1.0,
    "memory_mb": 2048,
    "storage_gb": 5,
    "namespace": "catalyst-ws-acme-site-dev-x7k2",
    "created_at": "2026-10-20T14:03:11.482913+00:00",
    "owner_id": "9d8c7b6a-1111-4222-8333-444455556666",
    "owner_name": "Alice Example",
    "mine": true,
    "package": null,
    "status_message": null,
    "paused_at": null,
    "app_command": null,
    "app_port": null,
    "app_health_path": null,
    "config_source": null,
    "ssh_nodeport": 30422
  }
]
```

Field notes (types as serialized):

| Field | Type | Notes |
|---|---|---|
| `id` | string uuid | Runtime id; the key for every other route |
| `slug` | string | k8s-safe unique name; namespace is derived from it |
| `name` | string | free text up to 200 chars; for BFF-created Runtimes `<project_tag>--<label>` (below) |
| `status` | string enum | `pending provisioning ready stopped starting stopping paused terminating terminated error` (`models/compute.py:21-33`); `terminated` is filtered out of list |
| `type` | string enum | `development application agent model` (`:84-87`) |
| `subdomain`, `access_tier` | string or null / enum | `access_tier`: `private workspace authenticated public` (`:65-68`) |
| `project_ref` | string or null | `"<forgejo-org>/<repo>"`; set from `project_clone_url` at provision (`core/compute/provisioner.py:302-314,1317-1319`). **null** for Runtimes created without a Project (dev/headless/Project-less agents, legacy) |
| `container_id`, `container` | uuid string, string | the Container (definition) id and display name (`w.runtime_id`, `w.runtime_name`; the naming collision with `/runtimes` is historical) |
| `cpus`, `memory_mb`, `storage_gb` | number, int, int | requested sizing |
| `namespace` | string | k8s namespace (infrastructure detail) |
| `created_at` | ISO-8601 string or null | |
| `owner_id`, `owner_name` | uuid string, string or null | owner_name = `users.display_name` |
| `mine` | bool | `w.owner_id == user.id` (`:117`) |
| `package` | string or null | package bundle name |
| `status_message` | string or null | free text; may be an exception message ("Stop failed: …", provisioning errors) |
| `paused_at` | ISO string or null | |
| `app_command`, `app_port`, `app_health_path`, `config_source` | string/int/null | application config; `config_source` is `panel` or repo-file |
| `ssh_nodeport` | int or null | |

NOT present in the list serializer: `workspace_ref`, `agent_*`, `lake_key_id`, `model_key_id`,
`serving_token_id`, `headless_service_account_id`, `effective_access`, `ingress_host`,
`workspace_url`, `ready_at`. Use `GET /runtimes/{id}` for those.

**Identifying workspace / project / owner**

- Project: `project_ref = "<org>/<repo>"`. Foundry **workspace** (Forgejo org): the part before
  `/` (`services/compute/native.py:63`, `metrics_proxy.py:135-150` do exactly this split).
  `null` project_ref -> no workspace attribution from the list. The Detail route also carries
  `workspace_ref` but it is only populated for Project-less **agent** pods
  (`provisioner.py:1320-1324`).
- Owner: `owner_id` + `owner_name`; `mine` is relative to the caller.
- **Name-prefix convention (BFF)**. The module docstring says `<owner>--<repo>--<label>`
  (`instances.py:8-9`), but the code differs:
  ```python
  def _project_tag(owner, repo):                       # instances.py:31-32
      return re.sub(r"[^a-z0-9]+", "-", f"{owner}--{repo}".lower()).strip("-")
  name = f"{_project_tag(owner, repo)}--{label}"       # instances.py:201
  ```
  The regex collapses the `--` into a single `-`, so the real name is **`<owner>-<repo>--<label>`**
  (lowercase, non-alphanumerics replaced by `-`). Verified: `Acme`/`my_site` -> `acme-my-site`;
  `a-b`/`c` and `a`/`b-c` both -> `a-b-c`. The BFF then filters with a bare
  `str(name).startswith(tag)` (`instances.py:55,94,112`), so `acme-site` also matches
  `acme-site2--dev` (prefix collision) and the mapping is lossy. **Do not derive workspace or
  project from `name`**. Use `project_ref`. Treat the name prefix as display only. A Runtime
  made outside the BFF (API/CLI) can have any name.

**Sensitive fields (redaction layer)**

- `owner_id`, `owner_name`: other users' identity (PII). Strip or hash for non-mine rows when
  the caller is not super-admin.
- `status_message`: free text, may embed exception text, image/registry names, k8s errors.
  Truncate (for example 300 chars) and strip control characters.
- `namespace`, `ssh_nodeport`, `app_command`: infrastructure detail; `app_command` is a user
  shell command and can contain inline secrets (for example `API_KEY=… python app.py`).
  Recommend omitting `app_command` from the list tool, or redacting `KEY=VALUE` tokens.
- `name`, `subdomain`: attacker-controlled text from other users (prompt-injection channel).
  Treat all string fields as untrusted data when rendering to the model.

**Notes / gotchas**

- `all=true` leaks cross-tenant data (above). Default scope is not membership scope either:
  a shared-project teammate's Runtime is only visible by default if a group grant exists.
- Bare array, no pagination: a hostile/large upstream could return thousands of rows. Cap rows
  in the MCP and apply the 16 MiB body cap.
- `status` and `type` are enums in the model but the serializer passes `w.status` through
  (`:106`), so unknown future values are possible; do not hard-fail on unknown enums.
- `404 {"detail":"Workspaces feature is not enabled"}` is possible (flag off).
- No `Link`/`ETag`. Polled by the portal every 5 s (`runtimes.py:79-82`).

---

## 2. `get_runtime`: `GET /runtimes/{id}` and `GET /runtimes/{id}/health`

### 2.1 `GET /runtimes/{runtime_id}`

**Handler**: `runtimes.py:311-315` -> `api/routes/workspaces.py:679-698` (`response_model=Workspace`).

**Auth**: `workspaces` module READER (`workspaces.py:685`), then R-access READER
(`:689`): owner, super-admin, or a group grant. A shared-project member **without a group
grant gets `404 {"detail":"Workspace not found"}`** even though they saw the row in
`GET /runtimes?all=true`. (Note the message is `"Workspace not found"` here but
`"runtime not found"` on the runtime-native routes below.)

**Side effect**: reconciles status against k8s (`refresh_workspace_runtime_status`,
`workspaces.py:693-696`; failure is logged and ignored).

**Errors**: 404 (missing, or no access, or flag off: check `detail`), 403 `"Workspaces read
access required"`, 422 (non-UUID, list-form detail), 401, 504.

**Response** `200` (`models/compute.py:469-562`, populated by `_row_to_workspace`
`repository.py:1043-1121`, then `effective_access` set by `_hydrate_workspace_effective`
`workspaces.py:153-159`):

```json
{
  "id": "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f60",
  "slug": "acme-site-dev-x7k2",
  "name": "acme-site--dev",
  "description": null,
  "status": "ready",
  "status_message": null,
  "provision_phase": null,
  "type": "development",
  "subdomain": null,
  "app_command": null,
  "app_port": null,
  "app_health_path": null,
  "access_tier": "workspace",
  "config_source": null,
  "protocol_port": null,
  "always_on": false,
  "idle_timeout_minutes": 30,
  "token_quota_monthly": null,
  "agent_state": null,
  "agent_exit_code": null,
  "agent_output": null,
  "agent_timeout_seconds": null,
  "agent_reaction_id": null,
  "agent_correlation_id": null,
  "agent_started_at": null,
  "agent_finished_at": null,
  "agent_hibernate_on_completion": false,
  "runtime_id": "a1b2c3d4-0000-4000-8000-00000000c0de",
  "runtime_name": "JupyterLab",
  "runtime_slug": "jupyterlab",
  "runtime_app_port": 8888,
  "package_id": null,
  "package_name": null,
  "template_id": null,
  "cpus": 1.0,
  "memory_mb": 2048,
  "storage_gb": 5,
  "namespace": "catalyst-ws-acme-site-dev-x7k2",
  "ingress_host": "acme-site-dev-x7k2.foundry.atom.splittingatom.io",
  "workspace_url": "https://acme-site-dev-x7k2.foundry.atom.splittingatom.io",
  "ssh_nodeport": 30422,
  "project_ref": "acme/site",
  "workspace_ref": null,
  "lake_key_id": "5e6f7a8b-0000-4000-8000-000000000001",
  "headless_service_account_id": null,
  "model_key_id": "5e6f7a8b-0000-4000-8000-000000000002",
  "serving_token_id": null,
  "locked": false,
  "owner_id": "9d8c7b6a-1111-4222-8333-444455556666",
  "owner_name": "Alice Example",
  "effective_access": "admin",
  "init_progress": {"total": 4, "completed": 2, "current": "cloning project"},
  "metrics": null,
  "health": null,
  "restart_count": 0,
  "created_at": "2026-10-20T14:03:11.482913Z",
  "updated_at": "2026-10-20T14:09:02.118Z",
  "ready_at": "2026-10-20T14:04:20Z",
  "last_started_at": "2026-10-20T14:03:12Z",
  "last_stopped_at": null,
  "terminated_at": null,
  "paused_at": null
}
```

Notes on this shape:
- `metrics` and `health` are always `null` and `restart_count` always `0` in practice: the
  mapper never fills them (`repository.py:1060-1121`; model comment `models/compute.py:546-550`
  "Populated by the metrics subsystem in Phase 2"). Use `/health` and `/metrics`; do not trust
  these three fields.
- Datetimes serialize as Pydantic ISO strings (UTC `Z` or `+00:00` depending on the driver
  value); the list route uses `.isoformat()`. Parse both.
- `access_token_enc` IS selected from the DB (`repository.py:60`) but is **not** a field of
  `Workspace` (`models/compute.py:469-562`) and is not returned. `annotations` is also selected
  and only `init_progress` and `provision_phase` leak out of it. Neither is in the response
  today; a fixture should assert the MCP does not forward unknown extra fields if a future
  upstream adds them (allow-list serialization, not deny-list).
- The Pydantic model has no `extra` config, so FastAPI emits exactly these fields.

**Sensitive fields**

- Credential **references** (ids of secrets, not secret values): `lake_key_id`,
  `model_key_id`, `serving_token_id`, `headless_service_account_id`. Strip all four; they
  identify live credentials minted for the Runtime and serve no read-only use case.
- `agent_output`: captured final model output of a headless agent run; arbitrary content,
  can include secrets the agent read. Strip from `get_runtime` (offer only length and
  `agent_state`/`agent_exit_code`), or cap and mark untrusted.
- `status_message`, `description`, `name`, `app_command`: free text (see section 1).
- `owner_id`, `owner_name`, `ingress_host`/`workspace_url`, `namespace`, `ssh_nodeport`:
  identity and infrastructure. `workspace_url` is the Runtime's public ingress; for most
  Containers access is by Catalyst forward-auth or `--auth=none` behind the ingress
  (`provisioner.py:119-129`), so the bare URL is not a credential, but see `open-url` (below).
- `agent_reaction_id`, `agent_correlation_id`: opaque passthrough ids from event payloads;
  cap length (max 128 per `models/compute.py:379-380`).

### 2.2 `GET /runtimes/{runtime_id}/health`

**Handler**: `runtimes.py:998-1024`. **Auth: R-owner** (`:1010-1011`): owner or super-admin,
else `403 {"detail":"not your runtime"}`; a missing id is `404 {"detail":"runtime not found"}`.
No module check. Group-granted readers get 403 here although `GET /runtimes/{id}` works for them.

**Behavior**: reads the live pod via `provisioner.runtime_health` (`provisioner.py:2164-2208`);
if a crash reason exists it also reads the previous container's last 100 log lines
(`runtimes.py:1014-1019`). Uses the **sync** `get_repository().get_workspace` on the event loop
(`:1007`, unlike the other handlers), so a slow DB call blocks the compute event loop; keep
call volume low.

**Response** `200`:

```json
{
  "health": "crashed",
  "ready": false,
  "restart_count": 2,
  "crash_reason": "ran out of memory (OOMKilled) (exit 137)",
  "exit_code": 137,
  "replicas": 1,
  "single_replica": true,
  "pre_crash_logs": "…last 100 lines of the previous container…"
}
```
`health` is one of `stopped | starting | ok | crashed | degraded` (`provisioner.py:2177-2206`):
`stopped` when no pod, `starting` when the `workspace` container status is absent or not ready,
`degraded` when crash_reason and `restart_count >= 3`. `crash_reason` and `exit_code` are `null`
when healthy; `pre_crash_logs` is `null` unless `crash_reason` is set. `replicas` is always 1
and `single_replica` always true.

**Sensitive fields**: `pre_crash_logs` (raw container stdout/stderr, up to 100 lines, arbitrary
content). `crash_reason` is generated from a fixed map (`provisioner.py:2168-2174`) except the
fallback `_PLAIN.get(key, key)` which echoes a k8s reason string.

**Notes**: when the k8s read raises, the handler is not wrapped: expect `500` plain text
`Internal Server Error` (uncaught). A dry-run/offline cluster returns the `stopped` shape.

---

## 3. `get_runtime_logs`: `GET /runtimes/{id}/logs`

**Handler**: `runtimes.py:533-537` -> `workspaces.py:701-721`. **Not** `/logs/stream` (SSE,
`runtimes.py:549-639`, do not proxy: long-lived, 30 s timeout semantics unclear for streams).

**Query**: `tail: int = 200`. Server clamps to **`[1, 5000]`** (`workspaces.py:714`):
`tail=0` becomes 1, `tail=-5` becomes 1, `tail=999999` becomes 5000. A non-integer is a 422.
No `since`, `timestamps`, `previous`, or `container` parameter on this route (those exist only
on the stream route: `timestamps`, `tail` clamped `[0,5000]` at `runtimes.py:569`).
The spec's owner decision #4 (cap 500 lines / 256 KB) is **tighter than upstream**: the MCP
must cap `tail` to 500 on the request and also truncate the decoded `logs` string to 256 KB,
because 5000 lines can be arbitrarily large (long lines).

**Auth**: `workspaces` READER (`:709`) + R-access READER (`:713`): owner, super-admin, or group
grant; else 404 `"Workspace not found"`.

**Response** `200`: `{"logs": "<single string, \n-separated>"}`

```json
{ "logs": "2026-10-22T09:00:01Z starting server\n2026-10-22T09:00:02Z listening on :8888\n" }
```

**Sentinels returned as HTTP 200 (not errors)**: `read_workspace_logs` returns these literal
strings inside `logs` (`core/compute/k8s_client.py:1684-1710`):
- `"No pod running."` when the workload is hibernated or not yet up,
- `"Failed to read logs: <ApiException.reason>"` on a k8s API error,
- `""` in dry-run mode.
Only an exception thrown by the call itself becomes `502 {"detail":"Log read failed: <e>"}`
(`workspaces.py:719-720`). Fixtures: a literal log line `No pod running.` is indistinguishable
from the sentinel, so the tool should pass the string through verbatim and add no inferred
semantic.

**Sensitive fields**: the entire `logs` value. It is untrusted arbitrary process output and
may contain env values, tokens, URLs with credentials. Notably the project clone URL is built
as `https://oauth2:<project_git_token>@…` (`provisioner.py:1037-1039`) and the init step may
echo it into the pod log. Apply a secret scrubber to `logs` (patterns: `oauth2:[^@\s]+@`,
`pk_live_[A-Za-z0-9_-]+`, `sk_live_…`, `Bearer\s+\S+`, `hdn_proj_…`, JWT `eyJ…\.…\.…`, common
`KEY=`/`TOKEN=`/`SECRET=`/`PASSWORD=` assignments) and wrap as untrusted content (prompt
injection). Also consider ANSI/control-char stripping.

**Notes**: 30 s cap applies (k8s log read of 5000 lines normally well under). Response is not
paginated; a hostile upstream can return a huge string (cap before JSON-decoding into memory).

---

## 4. `get_runtime_metrics`: `GET /runtimes/{id}/metrics` and `GET /runtimes/{id}/usage`

### 4.1 `GET /runtimes/{runtime_id}/metrics` (instantaneous, metrics-server)

**Handler**: `runtimes.py:705-709` -> `_runtime_metrics` (`:131-146`).

**Auth: NONE beyond authentication.** The handler loads the row and returns usage for **any
Runtime id** with no ownership, group, or module check (`:136-146`). Unknown id returns
`200 {"cpu_millicores":0.0,"memory_mib":0.0}` (`:137-138`), not 404 (so it is an
id-existence oracle: unknown id returns exactly the two-key shape, known id returns four keys).
`runtime_id` is a plain `str` (`:706`); non-UUID gives an uncaught `ValueError` -> 500 plain text
(section 0.5). **The MCP must validate the UUID itself and ideally gate this tool on a prior
`get_runtime` (R-access) success** to avoid exposing metrics of other tenants' Runtimes.

**Response** `200`:
```json
{ "cpu_millicores": 12.5, "memory_mib": 412.3, "cpus": 1.0, "memory_mb": 2048 }
```
Unknown or no-usage: `{"cpu_millicores":0.0,"memory_mib":0.0}` or the same four keys with zeros
when metrics-server has no sample (`usage.get(…, 0.0)`, `:141-146`). `cpus`/`memory_mb` are the
requested limits. A 0.0 means "no sample" as well as "idle"; do not over-interpret. Metrics-server
failures inside `workspace_pod_metrics` are not wrapped (possible 500).

### 4.2 `GET /runtimes/{runtime_id}/usage` (agent token and runtime-minute rollup)

**Handler**: `runtimes.py:742-755`. **Auth: R-owner** (`_owns_or_super`, `:753`), `403 "not your
runtime"`, 404 `"runtime not found"`. Meaningful for headless agent runs; for other types the
agent fields are null and tokens are zero.

**Response** `200` (`services/compute/agent_usage.py:98-111`):
```json
{
  "runtime_id": "3f2b8c1e-5d4a-4e8b-9c7a-1b2c3d4e5f60",
  "slug": "acme-site-dev-x7k2",
  "reaction_id": null,
  "correlation_id": null,
  "state": null,
  "exit_code": null,
  "runtime_minutes": 0.0,
  "tokens": {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
}
```
`tokens` is joined from the `events:models` Valkey stream by Runtime slug, over only the last
5000 events (`agent_usage.py:41,56`), and silently empty when the Event Hub is unavailable
(`:50-53`): zeros are best-effort, not authoritative. Cached for 5 s (`:36-37`).

### 4.3 Optional: `GET /runtimes/{runtime_id}/metrics/series`

`services/compute/metrics_proxy.py:379-384`. Query `query` (required; one of `runtime_cpu`,
`runtime_memory`, `runtime_network`, `runtime_pv_usage`, plus app/agent queries valid for those
types) and `window` in `{1h, 24h, 7d}` (default `1h`; unknown value -> 400
`"Unknown window …"`, unknown query -> 400 `"Unknown metrics query …. Allowed: …"`,
`metrics_proxy.py:36-96,100-114`). Auth is `_runtime_or_403` (`:121-132`): owner/super-admin, or
visible via `list_workspaces_for_user` (group grant) else `403 "not a member of this runtime's
workspace"`. Response:
```json
{"query":"runtime_cpu","window":"1h","unit":"cores","series":[[1760000000.0,0.02],[1760000030.0,0.03]]}
```
`series` is `[[unix_ts, value], …]`, NaN/Inf dropped (`:190-196`); Prometheus errors yield
`"series": []` with 200 (`_prom` returns `{}` on any failure, `:179-189`). This is the only
metrics route with proper authorization, so prefer it (or gate 4.1 on a `get_runtime`).

**Sensitive fields (4.1-4.3)**: none credential-bearing. `slug`, `reaction_id`, `correlation_id`
are identifiers only. Metrics for an unauthorized Runtime are a confidentiality issue for 4.1.

---

## 5. `get_quota`: `GET /runtimes/quota`

**Handler**: `runtimes.py:267-308`. Auth: authenticated only (no module check, no R-*).
Declared before `/{runtime_id}` (`:277-278`); the BFF mirrors it first too
(`instances_global.py:32-39`).

**Response** `200`:
```json
{
  "unlimited": false,
  "limits":  {"development": 3, "application": 5, "agent": 5, "model": 12},
  "running": {"development": 1, "application": 0, "agent": 0, "model": 0},
  "pause":   {"enabled": false, "max_minutes": 60}
}
```
- `limits` values are per-user running caps; **`0` means unlimited**; for a super-admin the
  route forces every limit to 0 and `unlimited: true` (`:284-300`). Defaults come from
  `COMPUTE_MAX_RUNNING_PER_USER=3`, `COMPUTE_MAX_APPLICATION_RUNTIMES=5`,
  `COMPUTE_MAX_AGENT_RUNTIMES=5`, `COMPUTE_MAX_MODEL_RUNTIMES=12`, `COMPUTE_PAUSE_MAX_MINUTES=60`
  (`core/compute/config.py:279-289`).
- `running` counts `count_running_workspaces_for_owner(user.id, type)`. For an `sk_live_` key
  `user.id` is the SA id, so counts are 0.
- `pause.enabled` reflects feature flag `workloads.pause_enabled` (`runtimes.py:46,296-305`).
- A separate legacy total cap `COMPUTE_MAX_WORKSPACES_PER_USER` (default 0 = off) is enforced on
  create but **not reported** here (`workspaces.py:585-596`).

**Sensitive fields**: none. **Notes**: the preflight is advisory; `POST /runtimes` re-checks and
returns 429 (section 11). Counts are for the credential's `user.id`, which for `pk_live_` is the
owner (correct) and for `sk_live_` is meaningless.

---

## 6. `list_containers`: `GET /containers`

**Handler**: `services/compute/native.py:73-93`. Auth: authenticated only (no module check).
Flag: `workspaces_enabled`.

**Query**: none. **No `versions` on this route and no `deprecated` flag.** Disabled Containers
are filtered out (`:92`); `building` and `failed` ones remain, so filter on `status == "ready"`
before offering a Container for provisioning.

**Response** `200`: bare array:
```json
[
  {
    "id": "a1b2c3d4-0000-4000-8000-00000000c0de",
    "slug": "jupyterlab",
    "name": "JupyterLab",
    "image": "localhost:30500/catalyst/jupyterlab:v8",
    "status": "ready",
    "app_port": 8888,
    "supported_types": ["development", "application"],
    "supports_pause": true
  }
]
```
`status` is `ready | building | failed` here (`disabled` filtered; model
`ComputeRuntimeStatus` `models/compute.py:48-52`). `supported_types` is a subset of
`development|application|agent|model` and defaults to `["development"]` for unparsable DB
values (`repository.py:1124-1141`). Rows are ordered by `name` (`repository.py:920`).

**Versions / deprecation** live elsewhere and are admin-surface:
`GET /compute/runtimes/{container_id}/versions?limit=1..200` (`api/routes/compute_admin.py:345-358`)
requires `compute_admin_enabled` (404 if off) and `compute` module READER (`:104-106`). Response
`ComputeBuild[]` (`models/compute.py:252-271`) with `version_number, image_tag, status, is_active,
deprecated_at, deprecated_by, note`, **and** `kaniko_job_name`, `logs` (Kaniko build output),
`dockerfile`, `started_by`. Recommend NOT shipping `list_container_versions` in v1; if added, strip
`logs`, `dockerfile`, `kaniko_job_name`, `started_by`.

**Sensitive fields**: `image` is an internal registry reference (`localhost:30500/...`,
`COMPUTE_REGISTRY_PULL_SECRET`-backed). Not a credential, but infrastructure detail that is
useless to a model; omit it or reduce to the tag. `id` is needed for `POST /runtimes`
(`runtime_id`).

**Notes**: Container `id` is what the BFF sends as `container_id` -> `runtime_id` in the create
body (`instances.py:197-215`). Terminology trap: in `POST /runtimes`, the body field `runtime_id`
means a **Container** id, while the response field `runtime_id` on a Runtime is also the
Container's id (`models/compute.py:509`), and `container_id` in the list serializer
(`runtimes.py:111`) is the same value.

---

## 7. `get_capacity`: `GET /capacity`

**Handler**: `native.py:39-50` -> `metrics_proxy.cluster_capacity` (`metrics_proxy.py:280-318`).
Auth: authenticated only. **Cluster-wide, not per-user** (`native.py:8-9`).

**Response** `200`:
```json
{
  "query": "cluster_capacity",
  "nodes":   {"ready": 4, "total": 4},
  "cpu":     {"used": 3.21, "total": 32.0, "unit": "cores", "percent": 10.0},
  "memory":  {"used": 41.3, "total": 125.4, "unit": "GiB", "percent": 32.9},
  "volumes": {"count": 13, "provisioned_gib": 120.0}
}
```
Cached in-process for `CAPACITY_CACHE_TTL` = 5 s (`metrics_proxy.py:276-277,289-292`).

**Gotcha**: every number comes from Prometheus via `_scalar`, which returns `0.0` on **any**
Prometheus failure or empty result (`metrics_proxy.py:229-238`, `_prom` swallows errors,
`:179-189`; 4 s client timeout `:170`). A dead/full Prometheus therefore yields a **200 with
all zeros** (`nodes.total: 0`), not an error. This is a known failure mode (memory: Prometheus
PVC full -> tiles zero). The tool should flag `nodes.total == 0` as "capacity data unavailable"
rather than "cluster empty".

**Sensitive fields**: none (aggregates). Volumes count covers all `catalyst-ws-*` namespaces, i.e.
cross-tenant totals only.

---

## 8. `list_workloads`: where "Workloads" live

There is **no `/workloads` route** in compute, the BFF, or `core/compute`. "Workload" is portal
vocabulary (spec e9523fa8) for a Runtime:

- `services/compute/favorites.py:72-143`: stars on "workload" entities hydrate from
  `list_workspaces_for_user` (so a workload IS a Runtime row; id = Runtime UUID).
- `runtimes.py:46,268-272,411-421,431`: "Workload" is used in docstrings of `/pause`, `/quota`.
- BFF: `routes/instances.py`, `instances_global.py`, `compute_admin.py:147-151` (`GET /runtimes`
  = `compute /runtimes?all=true`), `apps_launcher.py:140-165` (Applications = Runtimes with
  `type == "application"`, filtered client-side from `/runtimes?all=true`).

So `list_workloads` is `list_runtimes` (section 1), optionally filtered client-side by `type`,
`project_ref`, `status`. If the MCP exposes both tool names, they must share one handler and
documentation, and the same `all` caveat applies.

Related reads that are **JWT-only BFF routes** (cannot be proxied by an API-key MCP):
`GET /runtimes` and `GET /projects/{owner}/{repo}/runtimes` on the BFF (`Depends(require_user)`,
`auth.py:47-61`). Compute has equivalent data via `GET /runtimes`.

Other workload-adjacent compute reads (not planned tools, listed so reviewers know they exist):
`GET /runtimes/{id}/git` (owner-only, execs `git status` inside the pod,
`runtimes.py:779-834,185-241`), `/ssh` (EDITOR; returns host/port/user/ssh_config,
`:656-702`), `/open-url` (READER; may embed a Jupyter token), `/injected-env` (READER, see
below), `/output` (R-owner, headless agent result, `:718-739`), `/pv-files`
(`services/compute/pv_files.py`). **Do not expose** `open-url`, `injected-env`, `ssh`, `git`, `commit`.

### 8.1 Credential-bearing sibling routes the MCP must NOT proxy

| Route | Why |
|---|---|
| `GET /runtimes/{id}/open-url` (`runtimes.py:642-646`, `workspaces.py:793-817`) | For Containers in `_RUNTIMES_SUPPORTING_URL_TOKEN = {"jupyterlab"}` (`provisioner.py:80`) the URL embeds the decrypted access token: `…?token=<token>` (`provisioner.py:119-129,2436-2462`). Returns `{"url": "<https…>[?token=…]"}`. If ever proxied, strip the `token` query param |
| `GET /runtimes/{id}/injected-env` (`runtimes.py:649-653`, `workspaces.py:724-765`) | Response `InjectedEnvView{instance_id, injected, entries[{key, type: plain\|secret\|system, value}]}` (`models/env_vars.py:146-160`; `core/compute/env_service.py:45-66`). `value` is populated for `plain` admin vars (readable by anyone with READER on the Runtime) and `null` for `secret`/`system`. Plain admin vars are not guaranteed to be non-sensitive. If ever proxied: return `key` and `type` only, drop every `value` |
| `GET /runtimes/{id}/ssh` (`runtimes.py:656-702`) | `host, port, user, ssh_command, ssh_config, has_keys, keys_injected_for_owner`; no private key, but user-specific infra detail |
| `GET /runtimes/{id}/output` (`runtimes.py:718-739`) | Agent run output; arbitrary content |

---

## 9. `list_reactions`: `GET /reactions` — **NOT BUILT (owner decision 2026-10-23: no Foundry Agents surface in this server)**

**Handler**: `services/compute/reactions.py:93-99`. Auth: authenticated only (no module check).

**Query**: `all: bool = false`, `status: draft|armed|disarmed|tripped` (enum; invalid -> 422).
**Scope**: `owner = None if (all and user.is_super_admin) else user.id` (`:98`). So unlike
`/runtimes`, **`all=true` is honored only for super-admins**; for everyone else it is silently
ignored and the list is the caller's own reactions. There is no workspace or group visibility:
a Reaction is visible to its creator only (`_load_owned`, `:65-71`: 404 missing, 403 `"not your
reaction"`). For an `sk_live_` key `user.id` is the SA id, so the list is `[]`.
`ORDER BY created_at DESC`, no pagination (`core/reactions/repository.py:78-88`).

**Response** `200`: bare array of `Reaction` (`models/reactions.py:131-146`):

```json
[
  {
    "id": "c7d8e9f0-1111-4222-8333-444455556666",
    "name": "triage-new-tables",
    "description": "Summarize new catalog tables",
    "match": {
      "streams": ["events:catalog"],
      "event_types": ["table.created"],
      "subject_glob": "baseball.*",
      "actor_filter": null,
      "data_equals": {}
    },
    "dispatch": {
      "prompt_template": "A table was created: {{subject.identifier}}. Profile it.",
      "runtime": {
        "container_slug": "opencode-agent",
        "model": null,
        "timeout_seconds": 900,
        "agent_definition_id": null,
        "workspace_ref": null
      }
    },
    "guardrails": {
      "dedupe_key": "{{correlation_id}}",
      "dedupe_window_seconds": 3600,
      "max_concurrency": 1,
      "rate_limit_per_min": 0,
      "budget_tokens": null,
      "budget_minutes": null,
      "dead_man": true
    },
    "status": "armed",
    "disarmed_reason": null,
    "spawn_count": 12,
    "last_triggered_at": "2026-10-22T08:15:00Z",
    "owner_id": "9d8c7b6a-1111-4222-8333-444455556666",
    "owner_name": "Alice Example",
    "created_at": "2026-10-01T10:00:00Z",
    "updated_at": "2026-10-22T08:15:00Z"
  }
]
```

**Sensitive fields**: `dispatch.prompt_template` (up to 20,000 chars of operator instructions;
may contain pasted secrets or injection payloads), `match.data_equals` (arbitrary key/value),
`match.subject_glob`, `owner_id`, `owner_name`, `description`, `name`. For a read-only tool
recommend returning `id, name, status, disarmed_reason, spawn_count, last_triggered_at,
match.streams, match.event_types` and a truncated `prompt_template`.

**Notes**: mutations (`arm`, `disarm`, `PATCH`, `DELETE`) are R-owner; out of scope for this
phase. `dispatch.runtime.agent_definition_id` requires Workspace membership at write time via
`_require_member` (`reactions.py:74-82`).

---

## 10. `list_workspaces`: no compute route exists

Compute has **no route that lists Foundry Workspaces (Forgejo orgs)**. The only one is the BFF
`GET /workspaces` (`services/workspaces/app/routes/workspaces.py:8-11`), JWT-only (`require_user`),
which impersonates the user in Forgejo via `Sudo` and calls `GET /api/v1/user/orgs`
(`services/workspaces/app/forgejo.py:54-55`), returning `[{"name": "<org>"}]`. The MCP cannot call
it with an API key.

### 10.1 What compute has for answering this itself

`core/compute/forgejo_authz.py` (Forgejo admin-token client, `FORGEJO_URL`/`FORGEJO_ADMIN_TOKEN`
from `core/compute/config.py:325-328`; `enabled` is False when the token is empty, `:69-72`):

| Member | Lines | Behavior |
|---|---|---|
| `forgejo_username_for(email)` | `46-55` | lowercase email local-part, `[^a-z0-9-]` -> `-`, strip `-`, reserved names get `-cat` suffix; **returns `""` if empty** (the BFF twin raises 403 instead, `services/workspaces/app/auth.py:25-37`) |
| `ForgejoAuthz.is_org_owner(org, username)` | `86-103` | lists `/orgs/{org}/teams`, finds the `Owners` team, checks `/teams/{id}/members`; fail-closed `False` |
| `ForgejoAuthz.has_repo_admin(owner, repo, username)` | `105-121` | `GET /repos/{owner}/{repo}` with `Sudo: username`, reads `.permissions.admin`; fail-closed |
| `ForgejoAuthz._get_json(path, sudo=None)` | `74-84` | private-by-convention generic GET with admin token (+optional `Sudo`); returns `(status, json|text)` |
| `authorize_scope(...)` | `132-164` | env-var admin tiers; not a membership check |

There is **no method to list a user's orgs** and no public member check. Compute's membership
check lives in `services/compute/workspace_membership.py` (`is_workspace_member`; it was in
`agent_definitions_routes.py` until CAT-388):

```python
async def _is_workspace_member(workspace_ref, user):        # :88-103
    if user.is_super_admin: return True
    forgejo = get_forgejo()                                   # :47-52 (singleton)
    if not forgejo.enabled: return False
    username = forgejo_username_for(user.email or "")
    if await forgejo.is_org_owner(workspace_ref, username): return True
    status, _ = await forgejo._get_json(f"/orgs/{workspace_ref}/members/{username}")
    return status == 204
async def _require_member(workspace_ref, user): ... 403 "not a member of this Workspace"   # :82-85
def _scope(workspace_ref, user): 422 "workspace_ref is required"; lowercases/strips        # :60-66
```
`_require_member`/`_is_workspace_member` are module-private helpers that already gate every
Workspace-scoped agent route (and are imported by `reactions.py:81`). They give a per-org
yes/no answer. To **list** orgs, compute would need a new `ForgejoAuthz.list_user_orgs(username)`
calling `GET /user/orgs` with `Sudo: <username>` (same call the BFF makes) or admin-token
`GET /admin/orgs` filtered per-membership.

### 10.2 Identity mapping per credential

| Credential | Email seen by compute | `forgejo_username_for` | Forgejo identity? |
|---|---|---|---|
| GoTrue JWT | real | the shadow username the BFF uses | yes (same rule as BFF) |
| `pk_live_` | owner's real email (`user_api_keys_repository.py:678-683`) | same as owner | **yes**, resolves exactly as the owner (but never super-admin) |
| `sk_live_` | `<name>@service-account.local` (`auth_repository.py:1399`) | `<name>` sanitized, or `<name>-cat` if reserved | **no real identity**; it could coincide with a human user's Forgejo shadow username (service account names are unique only among service accounts) |
| super-admin JWT | real | n/a (short-circuits) | `_is_workspace_member` returns True for every org, so "my workspaces" for an admin needs a different definition |

The BFF derives the Forgejo username from the **JWT `email` claim** (`auth.py:57-61`); compute from
`CurrentUser.email` (loaded from the DB). Both apply the same normalization. Shadow-user
provisioning (`ForgeSync.ensure_user`, `routes/instances.py:207`) is BFF-side; a user who never
opened the portal may have no Forgejo account, so `is_org_owner`/membership fail closed
(`False`/non-204) and `/user/orgs` Sudo would 404/403.

**Sensitive fields**: org (Workspace) names are not secret but are membership information. Never
return Forgejo tokens, team ids, or the raw Forgejo error body (Forgejo errors may echo the admin
user). `_get_json` returns `resp.text` for non-JSON responses; do not forward it.

**Open**: see Open Question 1 (the MCP's ledger gate G1 already recommends
`GET /foundry/workspaces` and `GET /foundry/workspaces/{ref}/runtimes` in a new
`services/compute/foundry_read.py`). The contract above is the raw material.

---

## 11. Phase 2 mutations

All require the same credential plumbing; the MCP's `MCP_FOUNDRY_ENABLE_MUTATIONS` kill switch is
client-side only. Server-side authority is R-access EDITOR for start/stop and ADMIN for delete.

### 11.1 `POST /runtimes`: provision

**Handler**: `runtimes.py:253-264` -> `_create_workspace` (`workspaces.py:484-671`). Returns
**201** with the hydrated `Workspace` (same shape as section 2.1, status `pending` or
`provisioning` initially; `effective_access: "admin"`).

**Body** (`WorkspaceCreate`, `models/compute.py:323-429`; unknown extra fields are ignored,
Pydantic default):

| Field | Type / constraint | Notes |
|---|---|---|
| `name` | **required**, str 1-200 | |
| **`type`** | enum `development\|application\|agent\|model`; **required on this route** | missing -> `422 {"detail":"'type' is required (development in v1; application/agent reserved)."}` (a **string** detail, `runtimes.py:259-263`, unlike validator 422s) |
| `description` | str or null | |
| `runtime_id` | uuid | **the Container id** (from `GET /containers`) |
| `runtime_version_id`, `template_id`, `package_id` | uuid | optional |
| `cpus` | float, `0 < x <= 64` | |
| `memory_mb` | int 128-262144 | |
| `storage_gb` | int 1-1024 | BFF defaults 5 (`instances.py:219`) |
| `slug` | `^[a-z0-9][a-z0-9-]{1,62}$` | autogenerated if omitted |
| `project_clone_url` | str, max 1024 | `https://git.atom.splittingatom.io/<owner>/<repo>.git` form; required for `application` and `model`, and for non-batch `agent` unless `workspace_ref` is given (`workspaces.py:453-471`, 400) |
| `project_git_token` | str, max 256 | **input credential**; never accept from the model |
| `workspace_ref` | `^[a-z0-9][a-z0-9._-]{0,62}$` | Project-less agent pods only |
| application: `subdomain` (`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`), `app_command`, `app_port` 1-65535, `app_health_path` (max 512), `access_tier` | | `public` tier -> 403 unless `apps.allow_public` or super-admin (`workspaces.py:575-582`) |
| agent: `always_on`, `idle_timeout_minutes` 1-1440, `token_quota_monthly`, `agent_prompt` (max 100,000; **its presence makes a headless run-to-completion agent**), `agent_timeout_seconds` 30-86400, `reaction_id`, `correlation_id`, `hibernate_on_completion` | | |
| model: `model_artifact_url`, `model_pull_token`, `model_version_label` | | **`model_pull_token` is an input credential**; model Runtimes are provisioned by the serving control plane, not the MCP |

Not a body field by design: `headless_service_account_id` (`models/compute.py:367-370`); the
name prefix reserved for Workspace headless pods is rejected with `400 "that Runtime name is
reserved for Workspace headless agents"` (`workspaces.py:491-492`). Recommend the MCP's create
tool accept only `{name, type: "development"|"application", container_id, project_ref?, cpus?,
memory_mb?, storage_gb?, subdomain?, app_command?, app_port?, label?}` and build
`project_clone_url` itself from a validated `project_ref`.

**Naming**: to appear in the portal's Project page, a Runtime must be named
`<owner>-<repo>--<label>` (see section 1), because the BFF filters by that prefix
(`instances.py:90-94`); the MCP-side create tool should reproduce `_project_tag` exactly if it
wants Project-page visibility. `project_ref` (and thus `list_runtimes` attribution) comes from
`project_clone_url`, independent of the name.

**Auth**: `workspaces` module CONTRIBUTOR (`workspaces.py:493`, 403), then per-type running caps
(section 5): development (`429 "Running-instance limit reached (N of M). Hibernate or delete…"`),
application, model, agent, then the legacy total cap. Super-admins skip caps (`:506,523,542,554,
585`). The owner becomes `user.id`; for `sk_live_` expect an FK failure (500
`"Provisioning failed: …"`, see 0.2).

**Errors**: 400 (scope problem, reserved name, `resolve_config` `ValueError` text, e.g. unknown
Container, `str(e)` at `:633-634`), 403 (module edit; public app), 404 (flag off), 422 (type
missing or validators), 429 (quota), **500 `"Provisioning failed: <exception text>"`**
(`workspaces.py:641`: the raw exception string is echoed; treat as untrusted and scrub).

**Timing**: provisioning creates DB row + k8s namespace/PVC/Deployment/Ingress inside the request
(`provisioner.py:1083+`). It can approach the 30 s cap; on a 504 the work may still complete
(threadpool/async work is not rolled back). An idempotency story is needed (Open Question 6).

**Sensitive fields**: request: `project_git_token`, `model_pull_token`. Response: same as 2.1.
The create path mints per-Runtime credentials (`lake_key_id`, `model_key_id`,
`serving_token_id`; `provisioner.py:1305-1311`) but only their ids are returned.

### 11.2 `POST /runtimes/{id}/start`, `/stop`, `/hibernate`

No body.

| Route | Handler | Auth | Success |
|---|---|---|---|
| `POST /runtimes/{id}/start` | `runtimes.py:318-322` -> `workspaces.py:820-846` | R-access **EDITOR** (404 hides; 403 `"Requires editor access to workspace"`); no module check | 200 `Workspace` (status `starting`) |
| `POST /runtimes/{id}/stop` | `runtimes.py:325-329` -> `workspaces.py:849-877` | EDITOR | 200 `Workspace` (status `stopped` after teardown) |
| `POST /runtimes/{id}/hibernate` | `runtimes.py:332-346` | EDITOR via `stop`; Applications -> `409 "Application Runtimes cannot be hibernated."`; missing -> 404 `"runtime not found"` | 200 `Workspace` (same as stop; PVC retained) |

Semantic notes:
- `start` requires current status `stopped` or `error`, else `400 "Cannot start workspace in
  status <s>"` (`provisioner.py:1481-1484`; surfaces as 400 via `workspaces.py:833-835`). It
  re-reads current Container/package config and requires the Container `status == ready` (`400
  "Workspace runtime is no longer available"`). `start` does NOT check the running cap.
  Starting is not idempotent: a second `start` while `starting` is a 400.
- `stop` on a `locked` Runtime -> `400 "Workspace is locked"` (`provisioner.py:1426-1427`). It
  also revokes the Runtime's Model Gateway key (`:1448-1452`), so a stopped Runtime's key is dead.
  A teardown failure sets status `error` and returns 500 `"Stop failed: <e>"`.
- `hibernate` and `stop` are the same operation for non-application types.
- `stop`/`start` publish Event Hub events as the caller (`workspaces.py:841-845,870-874`).
- `/pause` and `/unpause` (`runtimes.py:423,481`) exist, are R-owner, development-only, and
  gated by flag `workloads.pause_enabled`; the ledger marks pause partial (SIGSTOP cannot stop
  pid 1). Do not offer.
- `DELETE /runtimes/{id}` (`runtimes.py:526-530`, 204) needs ADMIN (owner/super). Destructive and
  irreversible (tombstone and PVC), so require explicit confirmation if ever exposed.

### 11.3 How a workload is "run"

There is no single "run" endpoint. By type:

1. **Development / Application** (interactive, long-lived): `POST /runtimes` with `type` +
   `runtime_id` (Container). Application processes are defined by `app_command`/`app_port`
   in the body or a repo-root `foundry.yaml` (panel values recorded as `config_source='panel'`;
   file wins; `instances.py:225-229` comment). Later hibernation and resume are `stop`/`start`.
2. **Headless agent run** (run-to-completion): `POST /runtimes` with `type: "agent"` and
   `agent_prompt` set (`workspaces.py:567`). Result is read afterwards via
   `GET /runtimes/{id}/output` (R-owner, 409 if not a headless run, `runtimes.py:718-739`) and
   `/usage`. Normally spawned by the Reaction dispatcher, not by hand.
3. **Published agent definition**: `POST /agents/definitions/{definition_id}/invoke` body
   `{workspace_ref, input, correlation_id?}` (`services/compute/agent_headless.py:260-265`); needs
   Workspace membership (`_scope` + membership) and runs under the Workspace service account
   with a **1800 s** gateway timeout (`timeout.py:44,92-93`). It is not a Runtime lifecycle verb;
   out of scope for the planned tools.
4. **Model**: provisioned by the serving control plane; not by the MCP.

---

## 12. Compute health endpoint

`GET /healthz` (`services/compute/main.py:136-138`), unauthenticated (`auth.py:229`), returns
`200 {"status":"ok","service":"catalyst-compute"}`. It does **not** touch the DB, k8s, or
Forgejo: it is liveness only. It is not gated by `workspaces_enabled`. Use it for the MCP's
`/readyz` upstream probe, but a green `/healthz` says nothing about `GET /runtimes` working
(flag off -> 404; DB down -> 500).

---

## 13. Redaction cheat-sheet (all planned read tools)

Deny-by-default allow-list serialization is recommended (the models have no `extra=forbid`, and
the DB row is wider than the response: `access_token_enc`, `annotations`).

| Field(s) | Route(s) | Action |
|---|---|---|
| `lake_key_id`, `model_key_id`, `serving_token_id`, `headless_service_account_id` | `GET /runtimes/{id}` | drop |
| `agent_output` | `GET /runtimes/{id}`, `/output` | drop or cap + mark untrusted |
| `pre_crash_logs`, `logs` | `/health`, `/logs` | scrub secrets, cap bytes, mark untrusted |
| `entries[].value` | `/injected-env` (not proxied) | drop |
| `url` `?token=` | `/open-url` (not proxied) | drop |
| `app_command` | list, get | redact `KEY=value`, or omit |
| `status_message`, `description`, `name`, `subdomain`, `owner_name` | list, get | untrusted text; truncate; strip control chars |
| `owner_id`, `owner_name` | list, get, reactions | hide for non-owner rows unless caller is super-admin |
| `namespace`, `ssh_nodeport`, `ingress_host`, `workspace_url`, `image`, `kaniko_job_name` | list, get, containers | omit unless needed |
| `dispatch.prompt_template`, `match.data_equals` | `/reactions` | truncate, mark untrusted |
| `project_git_token`, `model_pull_token` | `POST /runtimes` request | never accept from the model |
| Forgejo raw error text / admin token | workspaces (future) | never forward |

Always: reject upstream bodies over the cap, treat every string as untrusted data (never as
instructions), do not follow redirects (a hostile upstream could 30x to the metadata service),
and ignore unknown fields.

---

## 14. Fixture checklist for hostile upstreams

Derived from the gotchas above; each should have a Go test:

1. `GET /runtimes` returns 200 with a body > cap; with gzip bomb; with `null`; with an object
   instead of an array; with 100k rows; with a row missing `id`; with non-UUID `id`
   (`"../../admin"`); with unknown `status` string; with `owner_name` containing a prompt
   injection.
2. `GET /runtimes/{id}` returns the full `Workspace` plus a smuggled field (`access_token_enc`,
   `project_git_token`) and the four credential-id fields; assert they never reach the model.
3. 404 with body `{"detail":"Workspaces feature is not enabled"}` vs `"Workspace not found"` vs
   `"runtime not found"`.
4. 422 with list-form `detail` containing the raw `input`.
5. 504 with the extended gateway-timeout body.
6. 500 `text/plain Internal Server Error`.
7. `/logs` 200 with `"No pod running."`, `"Failed to read logs: Not Found"`, a 10 MB single
   line, ANSI escapes, and a line containing `https://oauth2:abcd@git…` and `pk_live_…`.
8. `/metrics` for an unknown id (200 zeros) and for a foreign id (200 real numbers).
9. `/capacity` 200 all zeros (Prometheus down).
10. `/reactions` with `all=true` by a non-admin (upstream ignores it): assert the MCP does not
    advertise cross-user visibility.
11. Redirects (302 to `http://169.254.169.254/`), slow-drip bodies, chunked bodies without
    `Content-Length`, and connection reset mid-body.
12. `POST /runtimes` 201 followed by client timeout (idempotency), 429 with quota text, 500
    `"Provisioning failed: …secret…"`.

---

## 15. Open design questions

These cannot be done correctly with today's compute routes.

1. **Membership-enforced listing does not exist in compute.** `GET /runtimes` is either
   owner + group-grant (default) or everything (`all=true`, honored for any caller,
   `runtimes.py:75`). Foundry visibility ("members of the Project's org see each other's
   Runtimes") is implemented only in the BFF by `project read access` plus a name-prefix
   filter, and the BFF is JWT-only. The MCP therefore cannot offer "all Runtimes in my
   Workspace" or `list_workspaces` honestly. Needed (ledger gate G1): a compute route such as
   `GET /foundry/workspaces` (orgs via a new `ForgejoAuthz.list_user_orgs`) and
   `GET /foundry/workspaces/{ref}/runtimes` (membership via `_is_workspace_member`, filtered by
   `project_ref LIKE '<ref>/%'`), not the lossy name prefix. Until then: `list_runtimes` default
   scope only (own + group-granted), `list_workspaces` can only be derived as
   `distinct(project_ref.split('/')[0])` from that list, which excludes orgs the user belongs to
   but has no Runtimes in.
2. **`all=true` is an authorization hole** relevant beyond the MCP (any authenticated user can
   enumerate every tenant's Runtimes). It should be restricted server-side (super-admin or
   verified-member). Out of scope for this research; flag to the owner.
3. **Shared members cannot drill down.** Rows visible via `all=true` return 404/403 on
   `GET /runtimes/{id}`, `/logs`, `/health`, `/usage` unless the caller owns it or holds a group
   grant (R-access / R-owner). Even a "membership-enforced list" would lead to dead-end ids unless
   the detail routes accept Workspace membership too.
4. **`sk_live_` keys have no Forgejo identity or ownership.** `email =
   <name>@service-account.local` collides with the shadow-username derivation (a service
   account named `alice` maps to Forgejo user `alice`). Any membership check keyed on
   `forgejo_username_for(user.email)` must skip `is_service_account` principals (or map them
   explicitly) before it is reused for the MCP. `sk_live_` also yields empty ownership lists, zero
   quotas, and (expected) FK failure on create. Decide whether the Foundry MCP supports
   service-account keys at all, or only `pk_live_`/JWT.
5. **`GET /runtimes/{id}/metrics` has no authorization**, and 500s on non-UUID. Either fix
   compute, or have the MCP gate it behind a successful `get_runtime`/`list` membership check and
   validate the UUID.
6. **Mutation idempotency and timeouts.** `POST /runtimes` and `start` run inside the 30 s
   request and are not idempotent; a client timeout leaves an unknown state. The tool should
   re-list by `name` before retry (names are not unique-constrained in the API contract, only
   `slug` is). Confirm whether a duplicate `name` is rejected (not found in code read).
7. **Log tail semantics.** Upstream clamps 1-5000 lines but has no byte cap; spec #4 (500 lines /
   256 KB) must be enforced by the MCP both on the request and the decoded response. There is no
   `since`/`previous` on `/logs`; crash history only via `/health.pre_crash_logs`.
8. **Name convention is lossy** (single-hyphen tag, prefix collisions). Any tool that accepts a
   Project and filters by name will mis-attribute. `project_ref` is authoritative but is `null`
   for Runtimes created without a Project.
9. **Capacity zero-vs-error ambiguity** (Prometheus failure returns 200 zeros). The MCP cannot
   distinguish an empty cluster from a dead metrics backend except by `nodes.total == 0`.
10. **`list_workloads` vs `list_runtimes`** are the same data; decide whether to expose one tool
    with a `type` filter. No server-side filter exists, so filtering is client-side over a full
    unpaginated list.
11. **Live verification not done.** SA-key create failure, `Workspace` JSON datetime format
    (`Z` vs `+00:00`), exact default `workspaces` module permission for `pk_live_` roles (a role
    lacking `workspaces` gets 403 on get/logs but 200 on list/health/metrics), and the true
    Prometheus-down behavior should be confirmed once against a staging or the live compute with
    a test key before the fixtures are frozen. (This research was read-only and did not contact
    the cluster.)
