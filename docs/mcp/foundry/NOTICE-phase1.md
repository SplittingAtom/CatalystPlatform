# Foundry MCP — rollout notice (Phase 1 read-only + Phase 2 mutations, wording approved by the owner at G3, 2026-10-24; Phase 3 workspace/project/code tools, 2026-11-07)

**What:** Catalyst Foundry now has its own MCP server, read-only in Phase 1.

- Endpoint: `https://mcp.foundry.atom.splittingatom.io/mcp` (Streamable HTTP; protocol revisions 2026-07-28, 2025-11-25, 2025-06-18).
- Credentials: the same ones you use for the datalake API — a personal API key (`X-API-Key: pk_live_…`) or your Catalyst login token (`Authorization: Bearer …`). Service-account keys (`sk_live_…`) authenticate but have no Foundry workspace identity, so workspace listings come back empty.
- Tools (all `readOnlyHint: true`): `list_workspaces`, `list_runtimes`, `get_runtime`, `get_runtime_logs`, `get_runtime_metrics`, `list_containers`, `get_capacity`, `get_quota`.
- Visibility is Foundry's own: you see the workspaces you belong to and every Runtime inside them; health, logs and metrics are available only for Runtimes you own. The server makes no authorization decision of its own — every call is checked by the compute service with your credential.
- Not exposed: Foundry Agents. Agent Runtimes and Reactions are outside this server by design; they are neither listed nor readable by id.
- Redaction: image references, Dockerfiles, node ports, Kubernetes namespaces, owner ids and anything secret-looking are stripped before results reach a client; log lines are capped at 500 lines / 256 KB.

**Connecting (Kobe / Claude / any MCP client):** add a remote MCP server at the endpoint above with your API key header. The datalake server at `mcp.catalyst…` is unchanged; this is a second, separate server.

**Phase 2 — mutations (enabled 2026-10-24):** four more tools, none marked read-only: `start_runtime`, `stop_runtime`, `hibernate_runtime`, `create_runtime`. The server still makes no authorization decision of its own: compute checks your credential, your workspace membership and your per-type running caps on every call, and its refusals (including quota, HTTP 429) are passed through.

- `create_runtime` provisions a development or application Runtime for a Project (`project_ref`, a repository in your workspace) from a ready Container. Since Phase 3 (2026-11-07) compute mints a short-lived, read-only, repository-scoped Forgejo token for **your own** Foundry identity and clones the Project with it, so a member of the workspace gets the code in the Runtime (WS b4378503 closed). You need read access to the repository; the token is never returned, logged or shown. Foundry Agent and model Runtimes cannot be created here.
- Stopping or hibernating a Runtime you own requires `confirm_self: true`, so a client cannot stop your own work by accident.
- Mutations are limited per caller: 2 in flight at a time (error `-32013`) and 10 per minute (error `-32014`, with `retry_after_seconds`). Both counters live in each server replica's memory and the Service round-robins, so with 2 replicas the effective ceiling is about twice that; compute's own quotas are the hard limit.
- The complete tool list is now 12 (8 read-only + 4 mutations). Clients that pin the tool list by hash (Kobe's connector probe, the Foundry agent connection registry) will see the change and must re-pin / re-consent; the default selection should stay read-only. Kill switch: `MCP_FOUNDRY_ENABLE_MUTATIONS=false` on the `foundry-mcp` Deployment hides the four tools again on the next initialize.

**Phase 3 — workspaces, Projects and code (enabled 2026-11-07):** three more mutation tools so an external agent can build from nothing: `create_workspace` (a new Foundry workspace, you become its owner), `create_project` (a repository in a workspace you belong to; private by default) and `write_project_files` (up to 100 file writes/deletes as ONE Git commit, 4 MiB decoded, utf-8 or base64). Every write is impersonated as your own Foundry identity, so Forgejo's own permissions are the second gate; service-account keys are refused. The usual flow is `create_workspace` → `create_project` → `write_project_files` → `create_runtime` (type `application`, with `app_command` / `app_port`, or a `foundry.yaml` in the repository). The complete tool list is now **17** (10 read-only + 7 mutations); clients that pin the tool list by hash must re-pin. The request-body cap on the Foundry host is 8 MiB.

**What changes for existing users:** the tool list grows from 8 to 17. No agent runtime image was changed and no existing connection is affected unless it pins the tool hash (see above).

**Questions / problems:** Hadron project WS, spec e369bd69 (tickets F0–F5, Phase 3: 9cdd66a6, 240d627b, 98aa26ea, b4378503).
