# MCP test server (E2E fixture)

A self-contained MCP server used only to verify Catalyst's **MCP-connection**
feature end to end. It is **not** part of the product. Built on the Python
`mcp` SDK **2.x** (`mcp.server.mcpserver.MCPServer`, Streamable HTTP, stateless).

| Path | What |
|---|---|
| `/mcp` | OAuth-protected Streamable HTTP MCP server (resource server) |
| `/mcp-key` | Same tools, protected by a static API key |
| `/authorize`, `/token`, `/register`, `/revoke` | This app is also the **authorization server** (issuer = `PUBLIC_URL`) |
| `/.well-known/oauth-authorization-server` | RFC 8414 AS metadata (SDK-generated) |
| `/.well-known/oauth-protected-resource` and `.../oauth-protected-resource/mcp` | RFC 9728 PRM: `resource` = `PUBLIC_URL/mcp`, `authorization_servers` = `[PUBLIC_URL]`, `scopes_supported` = `["read","write"]` |
| `/admin/*` | `X-Admin-Key`-protected hooks to mutate tool descriptions at runtime |
| `/healthz` | `{"ok": true}` |

## Files

- `server.py` — Starlette app factory (`create_app(Settings)`), consent page, PRM, admin, `main()`.
- `oauth_provider.py` — in-memory `OAuthAuthorizationServerProvider` + consent transactions.
- `gates.py` — `ApiKeyGate` (`/mcp-key`) and `ToolScopeGate` (per-tool scope → HTTP 403).
- `tools.py` — the three tools, the mutable `TOOL_DESCRIPTIONS` dict, the note store.
- `test_server.py` — in-process tests (httpx `ASGITransport`, no network).
- `Dockerfile`, `requirements.txt` — `python:3.12-slim`, `mcp==2.2.0`.
- `k8s/system/mcp-test-server.yaml` (repo root) — Deployment + Service + Traefik IngressRoute.

## Environment

| Var | Required | Meaning |
|---|---|---|
| `PUBLIC_URL` | yes | External base URL, e.g. `https://mcp-test.atom.splittingatom.io`. Used as OAuth issuer, PRM `resource` (`+/mcp`) and Host allow-list. Must be `https://` unless the host is `localhost`/`127.0.0.1` (SDK issuer rule). |
| `API_KEY` | yes | Key for `/mcp-key` (`X-API-Key: <key>` or `Authorization: Bearer <key>`). |
| `ADMIN_KEY` | yes | Key for `/admin/*` (`X-Admin-Key: <key>`). |
| `PORT` | no | Listen port, default `8080`. |

Secrets are never logged.

## Tools (identical on both mounts)

| Tool | Args | Annotations | Scope on `/mcp` |
|---|---|---|---|
| `echo_read` | `text` | `readOnlyHint=true, destructiveHint=false, openWorldHint=false` | any valid token |
| `write_note` | `title`, `body` | `readOnlyHint=false, destructiveHint=true, openWorldHint=false` | `write` |
| `list_notes` | — | read-only | any valid token |

Default descriptions: `Echo text back (read-only)`, `Store a note (write)`,
`List stored notes (read-only)`.

## OAuth flow

1. **DCR** `POST /register` with `{"redirect_uris": [...], "client_name": "...", "scope": "read write"}`.
   Allowed redirect hosts: `https://foundry.atom.splittingatom.io/*` and `http://localhost*` /
   `http://127.0.0.1*`. Anything else → `400 invalid_redirect_uri`.
   `token_endpoint_auth_method` defaults to `client_secret_post` (the response carries
   `client_secret`); `"none"` (public client) is also accepted.
2. **Authorize** `GET /authorize?client_id&redirect_uri&response_type=code&code_challenge&code_challenge_method=S256&state&scope&resource`
   → **200 HTML consent page** (no login) with `<button type="submit" id="approve">Approve</button>`
   and a hidden Deny. PKCE S256 is mandatory (SDK rejects anything else).
3. **Approve** `POST /authorize` (form `txn=<from page>&action=approve`) → `302` to
   `redirect_uri?code=…&state=…&iss=<PUBLIC_URL>` (RFC 9207). `action=deny` → `error=access_denied`.
4. **Token** `POST /token` (form) `grant_type=authorization_code&code&redirect_uri&client_id&client_secret&code_verifier[&resource]`
   → `{"access_token","token_type":"Bearer","expires_in":600,"scope","refresh_token"}`.
   `grant_type=refresh_token&refresh_token&client_id&client_secret[&scope]` rotates both tokens
   (old refresh token becomes invalid). `/revoke` is enabled.

Tokens are random opaque strings: access tokens live **10 minutes**, refresh tokens **1 day**,
authorization codes 5 minutes (single use), consent transactions 10 minutes. All state is
**in memory** (one replica only; a restart invalidates every client and token).

### Scopes

- Valid scopes: `read`, `write`. **Default is `read`**: a client registered without `scope`
  gets `read`, and an `/authorize` without `scope` yields `read`.
- To obtain `write`, the client must **register with `"scope": "read write"`** and request
  `scope=read write` at `/authorize` — the SDK only lets a client request scopes it registered
  with (`invalid_scope` otherwise).
- `resource` (RFC 8707) is accepted at `/authorize` and `/token` and echoed into the token;
  it is **not** enforced (`validate_token_resource=False`) so clients that omit it still work.

### Unauthenticated / insufficient scope

- No/invalid/expired bearer on `/mcp` → `401` with
  `WWW-Authenticate: Bearer error="invalid_token", error_description="Authentication required", resource_metadata="<PUBLIC_URL>/.well-known/oauth-protected-resource/mcp"`
  (SDK default; note the RFC 9728 path-aware PRM URL — the bare `/.well-known/oauth-protected-resource`
  is served too, with the same document).
- `tools/call` of `write_note` with a `read`-only token → **HTTP 403** with
  `WWW-Authenticate: Bearer error="insufficient_scope", scope="write", resource_metadata="…"`
  and body `{"error":"insufficient_scope",…}`.

## SDK limitation: per-tool scopes

`mcp` 2.x only supports one global `AuthSettings.required_scopes` list for the whole `/mcp`
route; there is no per-tool scope mechanism, and a tool handler cannot change the HTTP status
(JSON-RPC results are always `200`). This server therefore enforces `write_note`'s scope in
two layers:

1. `gates.ToolScopeGate` — an ASGI wrapper in front of `/mcp` that buffers the POST body, and
   when it is a JSON-RPC `tools/call` for a scoped tool whose bearer token lacks the scope,
   answers **403 + `WWW-Authenticate: Bearer error="insufficient_scope", scope="write"`**
   itself. Missing/invalid tokens fall through to the SDK's normal 401.
2. The tool itself calls `get_access_token()` and raises `ToolError('insufficient_scope: this
   tool requires scope="write"')`, which the SDK returns as a `CallToolResult` with
   `isError: true` (HTTP 200). This is the fallback if a call ever bypasses the gate.

Also note the AS metadata `issuer` is rendered by the SDK as `https://host/` (trailing slash);
MCP clients compare it loosely. The SDK's own PRM route (`…/oauth-protected-resource/mcp`) is
shadowed by this app's route so `scopes_supported` can be `["read","write"]` rather than the
SDK's `required_scopes` (which is empty here).

## Admin API (`X-Admin-Key`)

```
POST /admin/tools/{name}/description   {"description": "..."}   # subsequent tools/list shows it
POST /admin/reset                                               # defaults + clears notes
GET  /admin/state                                               # {"descriptions": {...}, "note_count": N}
```

The description change mutates the SDK's registered `Tool` object on both servers (the SDK
builds `tools/list` from `ToolManager._tools` on every call, so the change is visible to the
very next `tools/list` without a restart). Unknown tool → `404`; empty/non-string → `400`.

## Run locally

```bash
PUBLIC_URL=http://localhost:8080 API_KEY=dev ADMIN_KEY=dev \
  /path/to/.venv/bin/python tests/e2e/mcp-test-server/server.py
curl -s localhost:8080/.well-known/oauth-authorization-server | jq
curl -si -X POST localhost:8080/mcp -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

The Host allow-list is `PUBLIC_URL`'s host, `localhost`, `127.0.0.1`, and the in-cluster
Service names (`mcp-test-server[.catalyst[.svc.cluster.local]]`); other Host headers get `421`.

## Tests

```bash
.venv/bin/python -m pytest tests/e2e/mcp-test-server -q -c /dev/null -o asyncio_mode=auto -p no:cacheprovider
# with coverage (the repo's pyproject.toml omits tests/*, hence --cov-config=/dev/null)
.venv/bin/python -m pytest tests/e2e/mcp-test-server -q -c /dev/null -o asyncio_mode=auto -p no:cacheprovider \
  --cov=tests/e2e/mcp-test-server --cov-config=/dev/null --cov-report=term-missing
```

Tests run the app in-process with `httpx.ASGITransport`. The MCP SDK client uses the vendored
`httpx2`, so the `tools/list` tests build an `httpx2.ASGITransport` client with the
`Authorization` header and pass it to `mcp.client.streamable_http.streamable_http_client(url, http_client=...)`.

## Build / deploy (k3s)

```bash
# on compute5, the build host (after rsync of tests/e2e/mcp-test-server)
cd ~/catalyst-src/tests/e2e/mcp-test-server
sudo docker build -t localhost:30500/catalyst/mcp-test-server:latest .
sudo docker push localhost:30500/catalyst/mcp-test-server:latest

# on compute1 (after rsync of k8s/system)

sudo kubectl create secret generic mcp-test-server-secrets -n catalyst \
  --from-literal=API_KEY="$(openssl rand -hex 24)" --from-literal=ADMIN_KEY="$(openssl rand -hex 24)"
sudo kubectl apply -f ~/catalyst-src/k8s/system/mcp-test-server.yaml
sudo kubectl rollout status deployment/mcp-test-server -n catalyst
curl -s https://mcp-test.atom.splittingatom.io/healthz
```

`imagePullPolicy: Always` + `:latest` means `kubectl rollout restart deployment/mcp-test-server -n catalyst`
picks up a newly pushed image.
