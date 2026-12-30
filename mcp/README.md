# catalyst-mcp

The Catalyst MCP server: a thin, stateless proxy over the Catalyst REST API, built on
[`modelcontextprotocol/go-sdk`](https://github.com/modelcontextprotocol/go-sdk).
It serves MCP 2026-07-28 (stateless) and the 2025-11-25 / 2025-06-18 handshake.
Spec: [`docs/mcp/SPEC.md`](../docs/mcp/SPEC.md).

## Run locally

```bash
cd mcp
MCP_PROXY_BASE_URL=http://localhost:8000 go run ./cmd/catalyst-mcp
# MCP endpoint: http://localhost:8819/mcp   health: /healthz   readiness: /readyz
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `MCP_PROXY_BASE_URL` | `http://api:8000` | REST API every tool proxies to |
| `MCP_PROXY_TIMEOUT_SECONDS` | `120` | upstream request timeout (`upstream_timeout`, −32010) |
| `MCP_MAX_RESPONSE_BYTES` | `16777216` | upstream response cap (`response_too_large`, −32012) |
| `MCP_INTROSPECT_URL` | `$MCP_PROXY_BASE_URL/auth/introspect` | credential check on every request (contract v1) |
| `MCP_INTROSPECT_TIMEOUT_MS` | `3000` | a timeout denies (503) |
| `MCP_INTROSPECT_CACHE_TTL_SECONDS` | `60` | reuse of an **active** result (1–60; inactive is never cached) |
| `MCP_INTROSPECT_CACHE_MAX_ENTRIES` | `10000` | cache bound |
| `MCP_INTROSPECT_MAX_INFLIGHT` | `64` | concurrent introspections per pod; beyond → 503 |
| `MCP_ALLOWED_HOSTS` | *(unset)* | comma-separated; when set, `/mcp` rejects other `Host` values with 421 |
| `MCP_HOST` / `MCP_PORT` | `0.0.0.0` / `8819` | listen address |

### Sign-in (OAuth 2.1)

Off unless configured; design in [docs/specs/mcp-sign-in.md](../docs/specs/mcp-sign-in.md).
Both servers take the same settings. `MCP_OAUTH_RESOURCE`, `MCP_OAUTH_ISSUER` and
`MCP_OAUTH_SERVICE_KEY` go in together, or the server refuses to start.

| Variable | Default | Purpose |
|---|---|---|
| `MCP_OAUTH_RESOURCE` | *(unset: sign-in off)* | this server's public MCP address, ending in `/mcp`, exactly what clients connect to; it is the token audience |
| `MCP_OAUTH_ISSUER` | *(unset)* | the authorization server: Catalyst's public API origin, no path and no trailing slash |
| `MCP_OAUTH_SERVICE_KEY` | *(unset)* | this server's own service account key (`sk_live_…`), entered on its resource in Catalyst; secret, never logged |
| `MCP_OAUTH_TOKEN_URL` | `/oauth/token` beside `MCP_INTROSPECT_URL` | where the server exchanges a sign-in token (in-cluster API address) |
| `MCP_OAUTH_CHALLENGE_SCOPE` | `read` | scope a 401 asks clients to request: `read` or `read write` |

With sign-in on, the server:

- serves its discovery document (RFC 9728) without a credential at
  `/.well-known/oauth-protected-resource/mcp` and `/.well-known/oauth-protected-resource`,
  naming itself as the resource and `MCP_OAUTH_ISSUER` as its one authorization server;
- answers a missing or refused credential with
  `401 WWW-Authenticate: Bearer realm="catalyst", scope="read", resource_metadata="…"`;
- accepts a sign-in access token (`cmcp_at_…`) only when introspection says it was issued
  for this server, and reuses that answer for at most 25 s, so a revoked connection stops
  within 30 s;
- never sends the sign-in token upstream: it exchanges it at the token endpoint for an
  internal token of about five minutes and calls the API with that;
- refuses a tool that is not annotated read-only on a connection without the `write` scope:
  `403 WWW-Authenticate: Bearer error="insufficient_scope", scope="write", …`. On Catalyst
  that includes `query_sql`, which runs any statement; `query_sql_readonly` stays available.

Keys and session tokens are checked and forwarded exactly as without sign-in.

## Limits (spec M16)

| Limit | Default | Env | When exceeded |
|---|---|---|---|
| Request body | 1 MiB | `MCP_MAX_REQUEST_BODY_BYTES` | HTTP 413, before the credential is checked when `Content-Length` declares it, otherwise while reading |
| Upstream response | 16 MiB | `MCP_MAX_RESPONSE_BYTES` | JSON-RPC −32012 `response_too_large` |
| Upstream timeout | 120 s | `MCP_PROXY_TIMEOUT_SECONDS` | JSON-RPC −32010 `upstream_timeout` |
| Requests per principal | 10/s, burst 50 | `MCP_RATE_LIMIT_RPS`, `MCP_RATE_LIMIT_BURST` | HTTP 429 + `Retry-After` (seconds) |
| Concurrent query tools per principal | 4 | `MCP_QUERY_CONCURRENCY` | the call **waits** up to `MCP_QUERY_WAIT_SECONDS` (15) for a slot, then JSON-RPC −32013 `too_many_concurrent_queries`. Query tools: `query_sql`, `query_sql_readonly`, `query_event_log`, `build_training_set`, `preview_table` |
| `preview_table` rows | 200 (default 50) | `MCP_PREVIEW_MAX_ROWS` | capped; a negative `limit` is −32602 |
| Concurrent introspections | 64 | `MCP_INTROSPECT_MAX_INFLIGHT` | HTTP 503 |

The principal is the `sub` returned by introspection. **Every limit is per pod.** With two replicas,
a client can get up to twice the rate and twice the query slots. That is deliberate: a shared
limiter would need Valkey, and the server keeps no state store (Event Hub D-12: no Valkey, S3 or
database client in this layer). The API's own limits stay authoritative.

Cache hints (spec M6): `tools/list` and `resources/list` → `ttlMs` 300000, `public`; `resources/read`
of a `ui://` template → 3600000, `public`; everything else that carries cache fields → 0, `private`.

## MCP Apps

Four `ui://` templates are served (`resources/list`), each a single self-contained HTML file built
from `mcp/app` (≤ 3 MB, nothing loaded at run time; spec M19 as amended by CAT-296 — Lake Query bundles ECharts) and embedded with its SHA-256:

| Tool | Resource | Visibility | What it does |
|---|---|---|---|
| `open_lakehouse_explorer` | `ui://catalyst/lakehouse-explorer` | model, app | Tree of catalogs → namespaces → tables/views with schema and sample rows (CAT-230/231). |
| `open_lakehouse_picker` | `ui://catalyst/lakehouse-picker` | model, app (app only until 2026-11-23) | Just the tree (no header, hint or refresh control); clicking a name sends one `ui/message` with the backticked identifier (`` `mlb.lahman.batting` ``) as text for the host to insert into its composer (CAT-241), followed by one `resource_link` (`catalyst://lakehouse/<catalog>[/<ns>[/<name>]]`, `name` = dotted identifier, `title` = last segment, `_meta["io.kobe/item-kind"]` = `catalog`/`namespace`/`table`/`view`) so hosts that render chips know the item's kind. Hosts that ignore `resource_link` still get the text. Every name is also a drag source over the bridge (CAT-247; Chromium blocks native drags out of a sandboxed frame, crbug.com/59081): after a pointer moves 6 px from its press the row captures the pointer and the app posts the Kobe host-extension notifications `kobe/notifications/drag-start` `{item, x, y}`, `drag-move` `{x, y}` (≤ 1 per frame, ≤ 30/s), `drag-end` `{x, y}` and `drag-cancel` `{}` (x/y = frame-relative clientX/clientY; `item` = `{kind, catalog, namespace?, name?, identifier, uri}`, the resource_link's facts, no drag beyond the same caps). The host draws the ghost, picks the drop target and inserts the item as if clicked; a press without a drag stays a click. |
| `open_lake_query` | `ui://catalyst/lake-query` | model, app | SQL editor + results grid over `query_sql_readonly`. Optional `sql` opens it pre-filled and already run; the editor publishes its SQL via `ui/update-model-context` after every change of state, and accepts a host `tool-input` re-fill (CAT-242). |
| `open_storage` | `ui://catalyst/storage` | model, app | Storage dashboard (CAT-248): bucket count, default bucket and tier coverage tiles, a table of the lake's S3 buckets (tiers, category, priority, status) and a details pane; selecting a bucket publishes it via `ui/update-model-context`. Optional `include_disabled`. The app refreshes by calling `open_storage` again; the data tool `list_storage_buckets` (GET `/storage/status` + `/storage/buckets`, allow-listed, never a credential) returns the same output for models. |

A host that shows the picker in one rail and Lake Query in another routes a picker click to the
open Lake Query app by re-sending `tool-input {sql: <context sql> + <identifier>}`; otherwise the
click lands in the composer. Both are host decisions (Kobe: KOBE-432); the server adds no protocol.

Build them all: `cd mcp/app && npm ci && npm run build` (writes `internal/app/dist/*.html` and
`*.sha256`; CI rebuilds and diffs them).
Tool results carry none (2026-07-28).

## Credentials

Each request carries **one** credential: `X-API-Key: <key>` or `Authorization: Bearer <jwt|key>`.
Two different values, a non-Bearer scheme or an empty value is HTTP 400 before any JSON-RPC.
Before any JSON-RPC is read, the credential is checked against the API's `POST /auth/introspect`
(active results cached ≤ 60 s by SHA-256): no or inactive credential → `401` with
`WWW-Authenticate: Bearer realm="catalyst"`; introspection down → `503` (fail closed); introspection
rate-limited → `429` with its `Retry-After`. The caller's `X-Forwarded-For` is passed on so each
client spends its own introspection budget. The credential is then forwarded upstream normalized:
`sk_live_`/`pk_live_` keys as `X-API-Key`, anything else as `Authorization: Bearer`. The server makes
no authorization decision; the API does.

## Observability (spec M15)

- `GET /metrics` (Prometheus, outside the auth gate, in-cluster only): `catalyst_mcp_requests_total{mcp_method,tool,principal_type,outcome}`,
  `catalyst_mcp_upstream_duration_seconds{tool}`, `catalyst_mcp_introspect_cache_total{result}`,
  `catalyst_mcp_namespaces_cache_total{result}`, `catalyst_mcp_http_rejections_total{code}`,
  `catalyst_mcp_errors_total{tool,error_class}` (`upstream_4xx`, `upstream_5xx`, `client`, `proxy`, `throttled`,
  `internal`; the soak error rate counts `proxy|internal|upstream_5xx`), plus Go runtime and process metrics.
  Scrape job: `k8s/observability/prometheus-mcp-job.yaml`.
- One JSON log line per request on stdout: `request_id`, `trace_id`, `sub`, `mcp_method`, `tool`, `duration_ms`, `outcome`,
  `upstream_status`. Never arguments, never credentials.
- Tracing: W3C `traceparent`/`tracestate`/`baggage` are read from the request `_meta` (SEP-414; HTTP headers as fallback), a
  server span is started, and the context continues as W3C headers on the upstream API request. The API logs
  `trace_id=… method=… path=… status=…` for traced requests (`api/middleware/trace_log.py`). Spans are exported over OTLP/HTTP
  only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.

## Conformance

`scripts/mcp/conformance.sh` runs the official suite (pinned in `mcp/conformance/`) against the
binary, a stub API and `cmd/conformance-authproxy` (adds a CI-only credential), gated per check by
`mcp/conformance/expected-failures.yaml`.

## Checks (the `mcp` CI job)

```bash
go vet ./... && go test -race ./... && go run golang.org/x/vuln/cmd/govulncheck@v1.9.0 ./...
docker build -t catalyst-mcp ./   # distroless, runs as nonroot
```

## Foundry MCP (foundry-mcp)

A second binary from this module: the Foundry MCP server. Like `catalyst-mcp` it is a stateless proxy with no
secrets and no authorization of its own, but it proxies the Foundry **compute** service instead of the datalake
API (and, for the model task tools, the Model Serving control plane). Every request's credential is still checked against the datalake API's `POST /auth/introspect`, then forwarded
to compute, whose middleware decides each call. The headers `X-Foundry-Client`, `X-Foundry-Agent` and
`X-Foundry-Conversation` of a request that changes something are passed on too, so that a deploy records where it came
from (`docs/workspaces/application-deploys.md`); they are the caller's claims and decide nothing. Phase 1 exposes the read-only tools `list_workspaces`, `list_projects`,
`list_runtimes`, `get_runtime`, `get_runtime_logs`, `get_runtime_metrics`, `list_containers`, `get_capacity` and
`get_quota`, plus the MCP App launch tool `open_workspace_picker` (ten read tools), frozen in
`testdata/foundry-tools-list.json`. **Foundry Agents are out of scope by owner decision:** there is no Reactions tool
and `agent` Runtimes are hidden from every tool (never listed, reported as not found by id).

**Workspace Picker MCP App** (WS 79b07e43): this server serves one `ui://` template, `ui://foundry/workspace-picker`
(`internal/app/dist/workspace-picker.html`, built from `app/src/foundry/`), and advertises the resources capability and
the `io.modelcontextprotocol/ui` extension exactly as `catalyst-mcp` does for its lake apps. `open_workspace_picker`
is app-only (`_meta.ui.visibility ["app"]`): an Apps host launches it from its rail; its output is `list_workspaces`'.
The app is a lazy tree, workspaces → Projects (`list_projects`) → the applications deployed in each (`list_runtimes`
with `type=application`), one `tools/call` per first expansion; clicking a name sends a `ui/message` with the
backticked identifier (`` `acme` ``, `` `acme/site` ``, ``application `name` (runtime_id `…`) in `acme/site` ``) and a
`catalyst://foundry/…` `resource_link` carrying `io.kobe/item-kind` (`workspace`, `project`, `application`).
`list_projects` proxies compute's membership-enforced `GET /foundry/workspaces/{ref}/projects` (the workspace's
Forgejo repositories, impersonated for members so restricted repositories stay hidden).

**Cluster Stats and Containers MCP Apps** (CAT-248): two more `ui://` templates, `ui://foundry/cluster-stats`
(`app/src/foundry/stats/`) and `ui://foundry/containers` (`app/src/foundry/containers/`), so `resources/list` is three.
Their launch tools are model-visible (`_meta.ui.visibility ["model", "app"]`): `open_cluster_stats` (no arguments) returns
`get_capacity`'s output and the app renders node, CPU, memory and volume tiles with Refresh and a 15 s Auto toggle;
`open_containers` (optional `workspace_ref`, only echoed) returns `list_containers`' output and the app shows the Container
catalog with a filter, a details pane and a "Use in chat" button that sends ``Use Container `slug` (id `…`)``. Each app
refreshes by calling its own launch tool, so no existing tool's consent surface changed; the three lake bundles and the
Workspace Picker bundle are byte-identical to before. Tool list: 26 (14 read-only + 12 mutations).

**Runtimes MCP App** (CAT-249): `ui://foundry/runtimes` (`app/src/foundry/runtimes/`), launched by `open_runtimes` (optional
`workspace_ref`, defaulting to the caller's first workspace; output = the caller's workspaces for the selector plus that
workspace's Runtimes as `list_runtimes` returns them, agents hidden). The app shows each Runtime's type, status, project,
container, live CPU and memory bars, and Start / Stop icon buttons. Live figures come from the new read tool
`get_runtimes_metrics {workspace_ref, runtime_ids[] ≤ 24}`: one `list_runtimes` call as the visibility gate (compute's
`GET /runtimes/{id}/metrics` has no authorization of its own), then the visible ids' metrics sections read in parallel
(6 at a time); an id the caller cannot see is reported as not found and never requested, and one failing sample degrades
to that reading's `error`. The app polls it every 10 s while visible. Start and Stop call the existing `start_runtime`
and `stop_runtime` (Stop after an inline confirm, with `confirm_self=true`); a host that limits app tool calls to
read-only tools (the Kobe allowlist) refuses those two and the app shows the host's error. Tool list: 28 (16 read-only +
12 mutations); `resources/list` is four templates.

**Application Picker MCP App** (CAT-250): `ui://foundry/application-picker` (`app/src/foundry/apps/`), the MCP form of the
portal's `/apps` launcher. `open_application_picker` (no arguments, read-only, visibility `["model", "app"]`) lists every
application Runtime across the caller's workspaces: `list_workspaces`, then each workspace's
`GET /foundry/workspaces/{ref}/runtimes`, keeping only `application` Runtimes (6 at a time, at most 50 workspaces, never
`?all=true`). Each row
has the launcher's display name (the label after `--`), workspace, project, status and `https://<subdomain>.<apps domain>`
URL, with ready apps first. A workspace that fails to list is reported in `errors`, and the rest are still listed. The launch
result carries no icons. The app then calls `get_app_icons` (no arguments, read-only, app-only `_meta.ui.visibility ["app"]`,
no template), which re-lists the same way and fetches the favicons of the first 100 ready apps **in-cluster** from
`http://ws-<slug>.<prefix><slug>.svc.cluster.local:80`: `/favicon.ico`, then the root page's `<link rel="icon">` (exact
`icon` token, so `apple-touch-icon` and `mask-icon` are skipped). It is the same approach as the portal BFF
(`services/workspaces/app/routes/apps_launcher.py`), because the public app hosts sit behind forward-auth. The namespace is
**derived** from the slug as compute names it (`core/compute/names.py`; prefix `MCP_FOUNDRY_WORKSPACE_NS_PREFIX`, default
`catalyst-ws-`), because compute withholds `namespace` from a teammate's row (`foundry_projection.py`), and it never leaves
the fetcher. Hardening: slugs are validated and the derived namespace must be a DNS label, redirects may not leave the
app's host, no HTTP proxy is used, only image types are inlined (≤ 96 KiB each, 2 MiB per answer), a page's absolute-URL
icon is never fetched, and a page's `data:` icon must be a well-formed base64 image. One call has an 8 s budget (6
fetches at a time). Results are cached per Runtime (hits 10 min, misses 1 min), and concurrent requests for one app share
one fetch. The app shows one row per
application: logo (or the launcher's monogram), then name. Clicking a ready app opens it in a new tab through
`ui/open-link`, or through a plain `target=_blank` anchor when the host has no open-link support. Non-ready apps are
dimmed with their status and do not open. Tool list: 30 (18 read-only + 12 mutations); `resources/list` is five templates.
**Kobe:** Kobe does not implement `ui/open-link` (SPEC §8 item 6 denies it) and its app frame is sandboxed
`allow-scripts` only, so in Kobe a click opens nothing until Kobe allows one of the two.

**Task tools** (CAT-393; reference: [docs/mcp/foundry/task-tools.md](../docs/mcp/foundry/task-tools.md)): eight tools that
name a deployment by `workspace_ref`, `project_ref`, `kind` (`model` or `app`) and `name`, never by a Runtime id, port or
subdomain. `deploy_model` (registers a file from a project commit and deploys it **private**), `test_model` (sample records
in, predictions out), `deploy_app` (creates a **private** application from a project, or deploys a commit to it),
`get_deployment` (read-only: state, step, URL, health and the reason for a failure; the one tool to poll),
`rollback_deployment`, and the three marked destructive because they need a person's approval: `share_deployment`,
`release_update` (deploy to or roll back something already shared) and `delete_deployment` (refused without
`confirm=true`). No tool waits for a long operation: a deploy returns an `operation.id` and `next` says what to call. The
private tools refuse a shared target and name `release_update`. The model half calls the **Model Serving control plane**
(`MCP_FOUNDRY_SERVING_BASE_URL`) with the caller's credential, as the rest calls compute; the server still decides nothing
itself. Tool list: 38 (19 read-only + 19 mutations).

Phase 2 (F4/F5, enabled live 2026-10-24) adds four mutation tools, registered only when `MCP_FOUNDRY_ENABLE_MUTATIONS` is true (14 tools in all): `start_runtime`,
`stop_runtime`, `hibernate_runtime` (each looks the Runtime up in the workspace first; stopping or hibernating your
own Runtime needs `confirm_self=true`) and `create_runtime` (`development` or `application` only, never `agent` or
`model`; `project_ref` is required and the clone URL is built from it; the caller's workspace membership is read
first via `GET /foundry/workspaces/{ref}/runtimes`, a visibility gate, not an authorization decision; no credential
is accepted or forwarded). Each mutation holds one
of the caller's mutation slots (overflow: JSON-RPC `-32013`) and spends one call of a per-minute sliding window
(spent: `-32014 rate_limited`, `data.retry_after_seconds`). There is no `run_workload`: Workloads are Runtimes and
compute has no run endpoint.

Build (same `mcp/` context, `BINARY` picks the command; `GIT_SHA` is stamped into the binary):

```bash
docker build --build-arg BINARY=foundry-mcp --build-arg GIT_SHA=<sha> \
  -t localhost:30500/catalyst/foundry-mcp:latest ./mcp
```

Deployment: `k8s/system/foundry-mcp.yaml` (Service and Deployment `foundry-mcp`, port **8820**, digest-pinned like
`mcp`). Public host `mcp.foundry.atom.splittingatom.io`, **`/mcp` path only** (`k8s/ingress/foundry-mcp.yaml`,
applied by the owner in F3); `/healthz`, `/readyz` and `/metrics` stay in-cluster. Scrape job:
`k8s/observability/prometheus-foundry-mcp-job.yaml`.

The shared variables in the Configuration and Limits tables above apply unchanged. Values that differ for this server:

| Variable | Default | Deployed | Meaning |
|---|---|---|---|
| `MCP_PROXY_BASE_URL` | `http://api:8000` | `http://compute:8000` | Foundry compute service every tool proxies to |
| `MCP_INTROSPECT_URL` | `$MCP_PROXY_BASE_URL/auth/introspect` | `http://api:8000/auth/introspect` | must point at the datalake API (compute has no introspection) |
| `MCP_PROXY_TIMEOUT_SECONDS` | `120` | `120` | upstream request timeout |
| `MCP_PORT` | `8819` | `8820` | listen port |
| `MCP_ALLOWED_HOSTS` | *(unset)* | public host + `foundry-mcp[.catalyst[.svc[.cluster.local]]]` | `/mcp` only; probes and `/metrics` are exempt |

Foundry-specific variables:

| Variable | Default | Meaning |
|---|---|---|
| `MCP_FOUNDRY_ENABLE_MUTATIONS` | `true` | `false` hides the mutating tools (read-only server) |
| `MCP_FOUNDRY_MUTATION_CONCURRENCY` | `2` | concurrent mutating calls per principal (per pod) |
| `MCP_FOUNDRY_MUTATION_RATE_PER_MINUTE` | `10` | mutating calls per principal per minute (per pod) |
| `MCP_FOUNDRY_LOG_TAIL_LINES` | `500` | maximum log lines a log tool returns |
| `MCP_FOUNDRY_LOG_MAX_BYTES` | `262144` | maximum log bytes a log tool returns |
| `MCP_FOUNDRY_GIT_BASE_URL` | `https://git.atom.splittingatom.io` | Forgejo base of `create_runtime`'s clone URL (`<base>/<workspace>/<repo>.git`, as the portal builds it); https, host only |
| `MCP_FOUNDRY_SERVING_BASE_URL` | `http://serving:8000` | Model Serving control plane the model task tools proxy to; a host only (no path, query or credentials) |
| `MCP_FOUNDRY_SERVING_PUBLIC_URL` | `https://serve.foundry.atom.splittingatom.io` | public base of model endpoints, for `get_deployment`'s `url`; https, host only |
