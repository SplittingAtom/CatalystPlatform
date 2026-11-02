# Foundry MCP — rollout notice (Phase 1 read-only + Phase 2 mutations; wording approved by the owner at G3, 2026-10-24)

**What:** Catalyst Foundry now has its own MCP server, read-only in Phase 1.

- Endpoint: `https://mcp.foundry.atom.splittingatom.io/mcp` (Streamable HTTP; protocol revisions 2026-07-28, 2025-11-25, 2025-06-18).
- Credentials: the same ones you use for the datalake API — a personal API key (`X-API-Key: pk_live_…`) or your Catalyst login token (`Authorization: Bearer …`). Service-account keys (`sk_live_…`) authenticate but have no Foundry workspace identity, so workspace listings come back empty.
- Tools (all `readOnlyHint: true`): `list_workspaces`, `list_runtimes`, `get_runtime`, `get_runtime_logs`, `get_runtime_metrics`, `list_containers`, `get_capacity`, `get_quota`.
- Visibility is Foundry's own: you see the workspaces you belong to and every Runtime inside them; health, logs and metrics are available only for Runtimes you own. The server makes no authorization decision of its own — every call is checked by the compute service with your credential.
- Not exposed: Foundry Agents. Agent Runtimes and Reactions are outside this server by design; they are neither listed nor readable by id.
- Redaction: image references, Dockerfiles, node ports, Kubernetes namespaces, owner ids and anything secret-looking are stripped before results reach a client; log lines are capped at 500 lines / 256 KB.

**Connecting (Kobe / Claude / any MCP client):** add a remote MCP server at the endpoint above with your API key header. The datalake server at `mcp.catalyst…` is unchanged; this is a second, separate server.

**Phase 2 — mutations (enabled 2026-10-24):** four more tools, none marked read-only: `start_runtime`, `stop_runtime`, `hibernate_runtime`, `create_runtime`. The server still makes no authorization decision of its own: compute checks your credential, your workspace membership and your per-type running caps on every call, and its refusals (including quota, HTTP 429) are passed through.

- `create_runtime` provisions a development or application Runtime for a Project (`project_ref`, a repository in your workspace) from a ready Container. **No Git token is sent** (owner decision at G3: public repositories only for now), so a repository that needs sign-in to read fails to clone and the Runtime starts with an empty workspace. On this installation Forgejo requires sign-in for every repository (anonymous `git ls-remote` is refused), so today that is every repository: the Runtime is created, named and attached to the Project, but the code must be cloned from inside it. Server-side clone tokens for members are a compute follow-up (WS b4378503). Foundry Agent and model Runtimes cannot be created here.
- Stopping or hibernating a Runtime you own requires `confirm_self: true`, so a client cannot stop your own work by accident.
- Mutations are limited per caller: 2 in flight at a time (error `-32013`) and 10 per minute (error `-32014`, with `retry_after_seconds`). Both counters live in each server replica's memory and the Service round-robins, so with 2 replicas the effective ceiling is about twice that; compute's own quotas are the hard limit.
- The complete tool list is now 12 (8 read-only + 4 mutations). Clients that pin the tool list by hash (Kobe's connector probe, the Foundry agent connection registry) will see the change and must re-pin / re-consent; the default selection should stay read-only. Kill switch: `MCP_FOUNDRY_ENABLE_MUTATIONS=false` on the `foundry-mcp` Deployment hides the four tools again on the next initialize.

**What changes for existing users:** the tool list grows from 8 to 12. No agent runtime image was changed and no existing connection is affected unless it pins the tool hash (see above).

**Questions / problems:** Hadron project WS, spec e369bd69 (tickets F0–F5).
