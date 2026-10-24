# Foundry MCP — Phase 1 rollout notice (DRAFT, owner wording to approve at G3)

**What:** Catalyst Foundry now has its own MCP server, read-only in Phase 1.

- Endpoint: `https://mcp.foundry.atom.splittingatom.io/mcp` (Streamable HTTP; protocol revisions 2026-07-28, 2025-11-25, 2025-06-18).
- Credentials: the same ones you use for the datalake API — a personal API key (`X-API-Key: pk_live_…`) or your Catalyst login token (`Authorization: Bearer …`). Service-account keys (`sk_live_…`) authenticate but have no Foundry workspace identity, so workspace listings come back empty.
- Tools (all `readOnlyHint: true`): `list_workspaces`, `list_runtimes`, `get_runtime`, `get_runtime_logs`, `get_runtime_metrics`, `list_containers`, `get_capacity`, `get_quota`.
- Visibility is Foundry's own: you see the workspaces you belong to and every Runtime inside them; health, logs and metrics are available only for Runtimes you own. The server makes no authorization decision of its own — every call is checked by the compute service with your credential.
- Not exposed: Foundry Agents. Agent Runtimes and Reactions are outside this server by design; they are neither listed nor readable by id.
- Redaction: image references, Dockerfiles, node ports, Kubernetes namespaces, owner ids and anything secret-looking are stripped before results reach a client; log lines are capped at 500 lines / 256 KB.

**Connecting (Kobe / Claude / any MCP client):** add a remote MCP server at the endpoint above with your API key header. The datalake server at `mcp.catalyst…` is unchanged; this is a second, separate server.

**What changes for existing users:** nothing. No agent runtime image was changed and no existing connection is affected. Phase 2 (start / stop / hibernate / create) follows under its own notice.

**Questions / problems:** Hadron project WS, spec e369bd69 (tickets F0–F5).
