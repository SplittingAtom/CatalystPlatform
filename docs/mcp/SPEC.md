---
type: product-spec
date: 2026-10-18
status: agreed
project: catalyst
version: "1.0"
tags: [catalyst, mcp, mcp-apps, go, agents, kobe, lakehouse-explorer, spec-2026-07-28]
prompt: "Rebuild the Catalyst MCP server in Go, compliant with the 2026-07-28 MCP revision, and add MCP Apps (a Lakehouse Explorer tree) so Kobe can show Catalyst data in its Workspace Rail without hard-coding Catalyst"
related:
  - "[[Product Specs/Skunkwerks/Catalyst/specs/Event Hub Evolution — Implementation Plan]]"
  - "[[Product Specs/Skunkwerks/Catalyst/specs/Feature Store — Offline Registry over Iceberg Tables]]"
  - "[[Product Specs/Skunkwerks/Catalyst/specs/Query Engine & Distributed Query — Implementation Plan]]"
  - "[[Product Specs/Skunkwerks/Kobe/specs/Kobe — Product Spec]]"
  - "[[Product Specs/Skunkwerks/Kobe/specs/Kobe — Conversational Enhancements]]"
---

# Catalyst MCP Server — Go Rebuild & MCP Apps

> **v1.0 agreed 2026-10-18** after a 21-question grill-me (draft 0.1 earlier the same day). Decisions M1–M24 below are binding; §10 records how each open question was closed. Companion Kobe host spec still to be written (§8 is its contract).
>
> **Filed to Hadron 2026-10-18:** spec `0612ef17-bc24-40e4-a40d-c1bba08ca2ce` (project `catalyst`, approved); tickets **CAT-218..235** in backlog, labels `mcp-go` + `phase-a..d` (+ `gate`): A 218 skeleton · 219 credentials/proxy · 220 tools verbatim · 221 classifier · **222 Gate A** · B 223 wire compliance · 224 introspection gate · 225 cache + limits · 226 observability · **227 Gate B** · C 228 discovery tools · 229 `preview_table` · 230 ui resource plumbing · 231 Explorer app · **232 Gate C** · D 233 ingress + cutover doc · 234 remove Python · **235 Gate D**. Strictly sequential, one in flight. Coding-agent brief: [[Product Specs/Skunkwerks/Catalyst/specs/Catalyst MCP Server — Implementation Prompt (CAT-218..235)|Implementation Prompt (CAT-218..235)]].

## Executive Summary

Catalyst's MCP server today is a 445-line Python module (`mcp_server/`) mounted inside the FastAPI process at `/mcp`. It is a **thin stateless proxy over the REST API** (Event Hub decision D-12): every tool forwards the caller's credential, holds no secrets, and makes no authorization decisions. That design is right and this spec keeps it. What changes:

1. **Language and process.** The server becomes a standalone **Go** service on the official `modelcontextprotocol/go-sdk` (≥ v1.8, 2026-09-14), living at `mcp/` in the CatalystPlatform monorepo like `rust-flight/`, deployed as its own k3s Deployment behind the existing `/mcp` URL on the `catalyst-api` host. This retires D-14 (in-process mount) and its `mcp_enabled` flag.
2. **Protocol.** The server is **2026-07-28 compliant**: stateless (no `initialize`, no `Mcp-Session-Id`), `server/discover`, per-request `_meta` version and capabilities, `Mcp-Method`/`Mcp-Name` header validation, `resultType` on every result, `ttlMs`/`cacheScope` on every list and read, JSON Schema 2020-12 tool schemas, the error-code allocation policy, and no Roots, Sampling or Logging. It keeps serving **2025-11-25 and 2025-06-18 clients** (Kobe's MCP proxy and Pi speak 2025-11-25 today) through the SDK's legacy handshake path. It declares every list static and offers no change notifications.
3. **Authentication at the door.** Every request is validated once against `POST /auth/introspect` (CAT-197) before any JSON-RPC is parsed; one credential per request; still no authorization in the server.
4. **MCP Apps.** The server ships one app, the **Lakehouse Explorer**: a `ui://catalyst/lakehouse-explorer` resource that renders catalogs → namespaces → tables and views as a lazy tree, with schema and row preview, pushes the selected object into the host's model context, and inserts `` Use table `c.n.t` `` into the host's composer on request. Any MCP Apps host (Kobe, Claude Desktop, VS Code, Goose) renders it; Kobe needs no Catalyst-specific code. Four small read-only discovery tools are added for the tree; the existing 18 tools keep their names, descriptions, annotations and semantics.

Everything a Kobe member sees in the Workspace Rail comes from this server's `tools/list` and `resources/read`. The Kobe-side host work (rail "Apps" slot, browser principal, `resources/read` for pinned `ui://` resources) is a **separate Kobe spec**; its requirements on this server are listed in §8 so the two cannot drift. This spec's own gates do not depend on Kobe (M24).

## 1. Problem Statement

**Who.** Agents and agent platforms that talk to Catalyst over MCP: Kobe (through its MCP proxy, one session per tool call), Catalyst Foundry's per-workspace Pi pods, Claude Desktop and Claude Code users with a personal key, and any future SDK caller.

**Problems, in priority order.**

1. **No visual surface.** Every host renders Catalyst as text tool results. A member who wants to know "what tables do we have?" asks the model, waits for a `list_tables` call, and reads a JSON blob. Chris's requirement is a tree a member can open from the Kobe rail without a prompt, and without Kobe knowing what Catalyst is.
2. **Spec drift.** The Python server targets the pre-07-28 protocol through `mcp==2.2.0`. The 2026-07-28 revision removed sessions and the handshake, added routing headers and cache hints, and moved Apps into a formal extension. Gateways (Kobe's proxy, Bifrost, the planned AI Gateway) will route and meter on the new headers; a server that cannot answer `server/discover` is a legacy server by definition.
3. **Coupling to the API process.** The MCP layer shares uvicorn workers with the REST API. Long tool calls (query tools, 120 s timeout) and MCP's response streams compete with every other request. D-14 foresaw an "escape hatch" standalone Deployment; this spec takes it.
4. **An unauthenticated route on the API host.** `/mcp` is exempt from the auth middleware so the old handshake could pass; anyone can list tools and spend an upstream request per probe.
5. **Polyglot drift.** Catalyst already has Rust (Flight) and TypeScript (Foundry, Workspaces) beside Python. A Go service is a fourth language, so the choice has to earn its place: single static binary, the SDK that tracked 07-28 on release day, first-class `net/http` for a stateless proxy, and no shared process with DuckDB.

## 2. What Exists Today (baseline)

Source: `mcp_server/server.py`, `asgi.py`, `main.py` at `main`; Hadron CAT-60 (done), CAT-144 (in review), CAT-194 (done, SDK 2.x), CAT-214 (in review, `query_sql_readonly`), CAT-63 (backlog, `query_sql` design review).

| Area | Today |
|---|---|
| Transport | Streamable HTTP, `stateless_http=True`, mounted at `/mcp` on the API host; trailing-slash `/mcp/` quirk (CAT-194) |
| Auth | Forwards `X-API-Key` and `Authorization` verbatim to `MCP_PROXY_BASE_URL` (localhost:8000); auth middleware decides on every proxied call; the MCP endpoint itself is unauthenticated (D-14 pass-through) |
| Host policy | `MCP_ALLOWED_HOSTS` enables DNS-rebinding protection; unset = disabled (in-cluster behind Traefik) |
| Tools (18) | Eventing: `list_streams`, `poll_events`, `read_group`, `ack_group`, `subscribe_webhook`, `publish_message`, `query_event_log`. Discovery: `list_namespaces`, `list_tables`, `describe_table`. Feature store: `list_entities`, `search_features`, `get_feature_view`, `build_training_set`, `get_training_dataset`, `get_entity_features`. Query: `query_sql` (destructive), `query_sql_readonly` (read-only, DuckDB-parser classified, fail closed) |
| Annotations | Three fixed sets: `_READ_ONLY`, `_ADDITIVE`, `_LAKE_SQL`. Kobe's D29 risk rule and Foundry's consent screen read `readOnlyHint` from `tools/list`; a changed description disables a tool until re-consent (Foundry ac-3) or marks it drifted (Kobe) |
| Errors | REST ≥400 returned as a normal result `{error:true, status_code, detail}` so the model sees the detail |
| Resources, prompts, apps | None |
| Tests | `tests/unit/test_mcp_server.py`; CAT-199 notes order-dependent failures in the suite |

Decisions carried forward unchanged: **D-12** (thin stateless proxy, caller's credential forwarded, no credentials in the MCP layer, no in-process core imports) and **D-13**'s tool list including the CAT-214 read-only SQL path. **D-14** (in-process mount) is superseded by M3.

## 3. Goals and Non-Goals

**Goals**

- G1. Feature parity: the 18 tools behave identically for every current caller before anything new ships.
- G2. 2026-07-28 compliance verified by the official conformance tests, while 2025-11-25 and 2025-06-18 clients keep working unchanged.
- G3. A Lakehouse Explorer MCP App that any Apps-capable host renders, with text fallback for hosts that cannot.
- G4. Operational independence: own Deployment, health endpoints, metrics, structured logs, OpenTelemetry trace propagation from `_meta` into the REST API.
- G5. Zero authorization logic in the server. Still a proxy. Authentication at the door is the one addition.

**Non-goals**

- OAuth authorization server, Protected Resource Metadata, Client ID Metadata Documents (M22).
- Data over `resources/read`. Resources are UI templates only; data stays behind tools so every byte passes the auth middleware.
- App-provided tools (the draft Apps spec's "App-Provided Tools" section). Not needed for a viewer.
- Replacing `query_sql` hardening (CAT-63, CAT-88). The Go server inherits the same exposure and the same review.
- Change notifications of any kind (M9).
- Kobe host changes. Listed as requirements in §8, specified in the Kobe companion spec.

## 4. Design Decisions

Numbered **M1–M24** to avoid clashing with the Event Hub plan's D-n series. Items marked *(grill-me)* were settled or changed in the 2026-10-18 interview.

**M1. Monorepo `mcp/`, official SDK.** *(grill-me)* Module `mcp/` at the CatalystPlatform root beside `rust-flight/`, own `go.mod`, Dockerfile and CI job; binary `catalyst-mcp`; `github.com/modelcontextprotocol/go-sdk` ≥ v1.8.0 pinned; Go 1.25+; distroless static image; `govulncheck`, `go test` and the official MCP conformance suite in CI. *Rejected:* a separate repo (the server's contract is the REST API in this repo; one PR carries both sides of a breaking change) and `mark3labs/mcp-go` (community, slower to track revisions).

**M2. Still a thin stateless proxy (D-12 kept).** Each tool is one `net/http` request to `MCP_PROXY_BASE_URL` with the validated credential forwarded (M14), a 120 s timeout, and a 16 MiB response cap. No Valkey, S3 or DB client in the binary. No in-process catalog. The `query_sql_readonly` and `query_event_log` local SELECT check (CAT-214) is re-implemented in Go against the same test corpus, because the API's `read_only=true` must never be the only gate.

**M3. Own Deployment, same URL.** *(grill-me)* k3s Deployment `mcp` in namespace `catalyst`, Service port 8819, Traefik path rule `/mcp` on `catalyst-api.atom.splittingatom.io` → `mcp:8819` (longest-prefix wins over the API's `/`), so Kobe's and Foundry's registered URLs do not change. Both `/mcp` and `/mcp/` are served. The API drops the `/mcp` mount, its auth-middleware exemption and the `mcp_enabled` flag after cutover (M23). Health: `GET /healthz` (process), `GET /readyz` (one `GET /health` against the in-cluster API service within 2 s; readiness gates the Service). *Supersedes D-14. Rejected:* a dedicated `catalyst-mcp` host (buys only independent TLS and rate policy, which Traefik middleware gives per route).

**M4. Stateless 2026-07-28 with legacy fallback.** *(grill-me)* `StreamableHTTPOptions{Stateless: true}` (required by the SDK for 07-28), `SupportedProtocolVersions: ["2026-07-28", "2025-11-25", "2025-06-18"]`. No sessions are minted; legacy clients get the handshake the SDK synthesizes. `2025-03-26` and earlier are **not served**; widening is a one-line change if a client ever needs it. `server/discover` is registered by the SDK and answers with capabilities, identity and the `io.modelcontextprotocol/ui` extension (M12).

**M5. Headers and routing.** `Mcp-Method`, `Mcp-Name` and `Mcp-Protocol-Version` are validated against the body; mismatch returns `-32020 HeaderMismatch`. Metrics and logs are keyed on `Mcp-Method` and `Mcp-Name` so Traefik and the future AI Gateway can route and rate-limit without parsing bodies. No tool uses `x-mcp-header` passthrough in v1.

**M6. Cache hints.** `SetCacheable` policy: `tools/list` and `resources/list` → `ttlMs: 300000`, `cacheScope: "public"`; `resources/read` of a `ui://` resource → `ttlMs: 3600000`, `"public"`, with the template's SHA-256 in `_meta["io.splittingatom/contentHash"]` so hosts that pin templates (Kobe drift) can compare without re-reading; everything else `ttlMs: 0`, `"private"`. Tools are listed in a fixed alphabetical order.

**M7. Schemas.** Input schemas are generated from Go structs (JSON Schema 2020-12). **Output schemas only on the six tools whose shape this spec owns** *(grill-me)*: `list_catalogs`, `list_catalog_namespaces`, `list_namespace_tables`, `preview_table`, `open_lakehouse_explorer`, and `describe_table` (mapped from the REST dict into a Go struct this spec defines: `{identifier, columns: [{name, type, nullable, doc}]}`). The other 17 tools stay untyped with `structuredContent` = the REST body verbatim, so API routers keep owning their shapes and new fields pass through. *Rejected:* typing all 23 (would freeze eight routers' responses and turn every API change into a `tools/call` validation error).

**M8. Results, errors, and codes.** `resultType: "complete"` on every result (SDK). REST failures stay **tool results** with `isError: true` and `structuredContent: {status_code, detail}`: the model must see a 403 as a fact, not a transport failure. Protocol errors follow the 07-28 allocation: `-32602` for unknown tools and unknown resources, `-32020`..`-32022` as specified, `-32000`..`-32019` for the proxy's own conditions (`upstream_timeout`, `upstream_unavailable`, `response_too_large`). **No MRTR in v1** *(grill-me)*: no tool needs elicitation; `query_sql` confirmation stays the host's job (Kobe signed approvals, Foundry ask-on-write), and a server-side elicitation would double-prompt those hosts and fail Kobe's one-session-per-call proxy on the legacy path. CAT-63 may adopt MRTR later behind a flag for hosts with no approval layer.

**M9. Deprecated and dynamic features are absent.** *(grill-me)* No Roots, Sampling, Logging capabilities; no `ping`, `logging/setLevel`, `notifications/message`. Logs go to stdout as JSON; tracing goes to OpenTelemetry (M15). **Everything is declared static:** `Tools.ListChanged = false`, `Resources.ListChanged = false`, no `Subscribe`, `subscriptions/listen` answered with an empty honored set. Hosts learn about changes through `ttlMs` expiry and release notes, and the server holds no long-lived connection, so it scales horizontally with no drain logic.

**M10. Four new read-only discovery tools, shaped for a tree.** *(grill-me)* All `readOnlyHint: true, idempotentHint: true, openWorldHint: false`, visibility `["model", "app"]`:

| Tool | Proxies | Returns (structured) |
|---|---|---|
| `list_catalogs` | `GET /namespaces`, grouped in Go | `{catalogs: [{name, namespace_count}]}` |
| `list_catalog_namespaces(catalog)` | the same `GET /namespaces` result | `{catalog, namespaces: [{name, quality, table_count?}]}` |
| `list_namespace_tables(catalog, namespace)` | `GET /tables/catalog/{c}/{n}?include_snapshots=false` **+** `GET /views` filtered, merged in Go | `{catalog, namespace, objects: [{name, kind: "table" \| "view"}]}` |
| `preview_table(catalog, namespace, name, limit≤200)` | the CAT-214 read-only path with a server-composed `SELECT * FROM "c"."n"."t" LIMIT n` | columnar result as `query_sql_readonly` |

The `/namespaces` result is cached 30 s per credential hash so opening the app and expanding a catalog cost one upstream call. **The `GET /tables/catalog/tree` endpoint is never called** (it walks every table). `list_namespaces` and `list_tables` stay for the model; `describe_table` gains the typed output. Identifiers are validated against the Iceberg identifier grammar before any SQL is built; `preview_table`'s statement is single-relation by construction (no join, no `_temp_`), so CAT-216's row-filter bypass does not apply to it, and a unit test asserts the composed SQL for every identifier shape (quoting, reserved words, unicode). *Rejected:* letting the app compose SQL for `query_sql_readonly` (grants an iframe arbitrary SELECT) and feature views as tree nodes (entity-first model with its own surface; revisit as a badge once the API exposes "backs a feature view").

**M11. One MCP App: Lakehouse Explorer.** *(grill-me)* Resource `ui://catalyst/lakehouse-explorer`, `mimeType: text/html;profile=mcp-app`, a single self-contained HTML file. Listed in `resources/list` with static `_meta.ui` so hosts can review it at pin time: `csp` omitted (host applies the restrictive default: `connect-src 'none'`, no frames), `permissions` omitted, `prefersBorder: false`. The app:

- On `ui/initialize` declares `availableDisplayModes: ["inline", "fullscreen"]` (no `pip`) and **inherits the host theme entirely** through the standard `hostContext` CSS variables with a neutral fallback palette; no Catalyst accent, a small wordmark in the header is the only branding. Inline lucide SVG icons with `title` tooltips (honours Kobe CE13). Below 480 px the preview stacks under the tree; above, side by side.
- Receives `ui/notifications/tool-result` from `open_lakehouse_explorer` with the catalog list, then lazy-loads namespaces, objects, schema and preview by calling `list_catalog_namespaces`, `list_namespace_tables`, `describe_table`, `preview_table` through the host's `tools/call` bridge: **exactly one call per expansion**. Nothing is fetched except what the user opens.
- **Selection** (every click on a table or view) sends `ui/update-model-context` with `structuredContent: {catalog, namespace, name, kind, identifier, columns: [{name, type, nullable}]}` and a one-line text block. Silent, last write wins, costs nothing.
- **Use in chat** (explicit button) sends `ui/message`, `role: user`, text exactly `` Use table `c.n.t` ``. The host decides what that means; §8 asks Kobe to treat it as **composer insert, not send**. Claude Desktop sends it, which is right there.
- A client-side filter box over loaded nodes and a refresh action. No `ui/open-link`, no `ui/download-file` in v1.

**M12. Opening tool and capability negotiation.** *(grill-me)* Tool `open_lakehouse_explorer` is the **only UI-bearing tool**, has **no required arguments**, is read-only, visibility `["model", "app"]`, `_meta.ui.resourceUri: "ui://catalyst/lakehouse-explorer"`. It returns the catalog list as `structuredContent` plus a text summary ("3 catalogs, 14 namespaces, 212 objects") so non-Apps hosts (Foundry's Pi pods, plain clients) still get a useful answer. **Launch model:** hosts with a rail or launcher call this tool themselves under the signed-in member (Kobe: browser principal, no model turn); chat-only hosts let the model call it. One code path in the app. The server advertises `extensions: {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}` in `ServerCapabilities` and `server/discover`, and reads the client's extension capability from `_meta["io.modelcontextprotocol/clientCapabilities"]` (07-28) or the `initialize` params (legacy). `_meta.ui` is emitted regardless; the deprecated flat `_meta["ui/resourceUri"]` key is not.

**M13. Resources are templates only.** `resources/list` returns exactly the `ui://` resources. `resources/read` accepts only `ui://` URIs; anything else is `-32602`. Reads require the same credential as tools (the host fetches the template on the user's connection; a Kobe site admin pins it with the admin's key). No `resources/templates/list`, no subscriptions.

**M14. Authentication at the door, authorization upstream.** *(grill-me)* Every request is checked once against `POST /auth/introspect` (CAT-197 contract v1, self-introspection with the credential) **before any JSON-RPC parsing**. Active results are cached 60 s keyed by SHA-256 of the credential (never the credential); inactive results 10 s. Inactive → HTTP 401 `WWW-Authenticate: Bearer realm="catalyst"` (no `resource_metadata`, M22). Introspect unreachable or unknown `ver` → 503 (fail closed, the contract's own rule). Active → `sub`, `principal_type`, `token_type` go into the request context for logs, metrics and limits only. **No permission is evaluated in the server**; the REST middleware still decides every proxied call. *Rejected:* staying unauthenticated at the MCP layer as today.

**M15. Observability.** `/metrics` (Prometheus): requests by `Mcp-Method`, tool, principal type and outcome; upstream latency histogram; introspect and `/namespaces` cache hits; 429 counts. Structured JSON logs with `sub`, method, tool, duration, status, request id. OpenTelemetry: `traceparent`/`tracestate`/`baggage` read from `_meta` (SEP-414), continued as W3C headers on the upstream request, so a Kobe run's Langfuse trace and a Catalyst API log line share an id.

**M16. Limits the server enforces itself.** *(grill-me)* All env-configurable, per pod (two replicas → effective 2×; a shared limiter would need Valkey, which D-12 keeps out of this layer):

| Limit | Default | Why here |
|---|---|---|
| Request body | 1 MiB | a tool argument that size is an attack, not a query |
| Upstream response | 16 MiB → `response_too_large` | a wide `SELECT *` must not OOM the proxy |
| Upstream timeout | 120 s (`MCP_PROXY_TIMEOUT_SECONDS`, unchanged) | matches Pi; Kobe's 55 s cap gives up first by design |
| Per-principal rate | 10 req/s, burst 50; 429 + `Retry-After` | the only burst defence until CAT-88 lands |
| Concurrent query tools per principal | 4 | `query_sql*`, `preview_table`, `query_event_log`, `build_training_set` share one semaphore |
| `preview_table` rows | 200 hard cap | the app asks for 50 |

Row counts, statement classes and Shield filters stay where they are.

**M17. Compatibility contract for existing callers.** *(grill-me)* Tool **names, descriptions and annotations are copied verbatim** from the Python server and frozen by a CI test that diffs those three fields against a stored `tools/list` from `mcp_server/`. Input schemas are the Go SDK's, not pydantic's. **Accepted: one re-consent / re-pin per connector at cutover** (Kobe drift → site-admin re-pin; Foundry `needs_reconsent` → one click), announced in the cutover notices. Response bodies are byte-identical (they are the REST bodies). *Rejected:* hand-matching pydantic's schema output (two days, and it pins Go to pydantic idioms forever).

**M18. One credential per request.** *(grill-me)* The server accepts `X-API-Key: <key>` or `Authorization: Bearer <jwt | sk_live_… | pk_live_…>` (Kobe's proxy sends keys as bearer). A request carrying **both headers with different values is rejected** (HTTP 400, `two credentials supplied`); both with the same value is fine. The single validated credential is forwarded **normalized**: keys (`sk_live_`/`pk_live_` prefix) as `X-API-Key`, anything else as `Authorization: Bearer`, so the API sees one credential of the right kind and logs, limits and the API agree on who the caller is.

**M19. App build stack.** *(grill-me)* `mcp/app/`: **Preact + TypeScript + Vite + `vite-plugin-singlefile`**, `@modelcontextprotocol/ext-apps` (v2.x) pinned, plain CSS over host variables (no Tailwind, no component library). CI builds to `mcp/internal/app/dist/lakehouse-explorer.html`, embedded with `go:embed`; fails if the output exceeds 300 KB or references any external origin. *(Amended 2026-12-04, CAT-296: budget raised to 3 MB so Lake Query can bundle ECharts; `lake-query.html` alone gets a narrow charts allowance in `artifact-rules.mjs` — ECharts' own `<canvas>`/`<div>` creation, its inert `loadImage` helper and the zrender licence link — every other construct and origin stays refused.)* The file's SHA-256 is written beside it and surfaced in `resources/read` `_meta` (M6). *Rejected:* React (~45 KB vs ~4 KB inlined under a CSP that forbids CDNs).

**M20. Discovery data source.** *(grill-me)* Catalogs and namespaces derive from one `GET /namespaces`; objects per namespace from the fast per-namespace listing plus `/views`; `GET /tables/catalog/tree` is never used. See M10.

**M21. Tree node kinds.** *(grill-me)* Tables and SQL views as sibling nodes with `kind`; both get schema and preview through the read-only path. No feature views in v1.

**M22. OAuth is out of scope.** *(Superseded 2026-12: sign-in is specified in [docs/specs/mcp-sign-in.md](../specs/mcp-sign-in.md); each MCP server serves its own discovery document and the 401 carries `resource_metadata` when sign-in is configured, CAT-359.)* *(grill-me)* Catalyst authenticates with keys and GoTrue JWTs; there is no authorization server. The 401 carries no `resource_metadata`. M14's gate treats an OAuth access token as a third `token_type` introspect may learn to answer, so nothing in `mcp/` changes when the User Service adds an AS. One line goes to the User Service Foundations spec's open questions: "MCP OAuth front door: CIMD not DCR, PRM served by the API".

**M23. Cutover.** *(grill-me)*
1. **Phase A exit:** Go server at an internal-only Service (no ingress); Foundry e2e `agents-mcp.spec.ts` and a Kobe re-probe run against it by port-forward.
2. **Phase D day 0:** add the `/mcp` path rule (Chris flips it). Send the one-time notices (M17). The Python mount stays as rollback (unreachable from outside, lazily built, idle cost zero). Rollback = delete the rule.
3. **Soak one week** on `/metrics`: error rate, p99 upstream latency, 429s.
4. **Day 7+:** one PR removes `mcp_server/`, the `mcp_enabled` flag, the `mcp` dependency, `tests/unit/test_mcp_server.py` (closing CAT-199's MCP half), the auth middleware's `/mcp` exemption, and re-points CAT-60/144/214 evidence to the Go server. The API host then has no unauthenticated route.

**M24. Gates are decoupled from Kobe.** *(grill-me)* This spec proves the app in hosts that exist today (Claude Desktop, the ext-apps `basic-host`); the **Kobe Explorer Gate** (rail click → composer insert → run) belongs to the Kobe companion spec, with §8 as its contract. Phase A is unblocked and promotes immediately.

## 5. Tool Surface (v1 of the Go server)

| Group | Tool | Annotation set | Change |
|---|---|---|---|
| Eventing | `list_streams`, `poll_events`, `query_event_log` | read-only | none |
| Eventing | `read_group`, `ack_group`, `subscribe_webhook`, `publish_message` | additive | none |
| Discovery | `list_namespaces`, `list_tables` | read-only | none |
| Discovery | `describe_table` | read-only | typed `outputSchema` (M7) |
| Discovery | `list_catalogs`, `list_catalog_namespaces`, `list_namespace_tables`, `preview_table` | read-only | **new** (M10), typed |
| App | `open_lakehouse_explorer` | read-only, `_meta.ui`, no required args | **new** (M12), typed |
| Feature store | `list_entities`, `search_features`, `get_feature_view`, `get_training_dataset`, `get_entity_features` | read-only | none |
| Feature store | `build_training_set` | additive | none |
| Query | `query_sql_readonly` | read-only | Go port of the CAT-214 classifier |
| Query | `query_sql` | lake SQL (destructive) | none; still subject to CAT-63 |

Twenty-three tools. Every tool returns `content[0]` as text (the JSON body or a one-line summary) and `structuredContent` as the REST body or, for the six typed tools, the spec-owned object.

**App allowlist (what Kobe grants the iframe):** `list_catalog_namespaces`, `list_namespace_tables`, `describe_table`, `preview_table`, `open_lakehouse_explorer`. Nothing that takes free SQL.

## 6. Security

- **Trust boundary unchanged.** The server is inside the cluster, behind Traefik, and holds nothing but the upstream URL. Compromise of the binary yields no credential; it yields what the caller's credential already yields.
- **Authentication, not authorization.** Introspection (M14) proves the credential is Catalyst's and names the principal; every permission is still decided by the API middleware on the proxied call. One credential per request (M18) removes the ambiguity the old forward-both behaviour hid.
- **Token passthrough.** The forwarded credential is a Catalyst credential used against Catalyst. The 07-28 guidance targets tokens issued for another audience; introspection confirms the audience before forwarding.
- **Host header and rebinding.** `MCP_ALLOWED_HOSTS` behaviour kept: when set, requests with another `Host` are 421.
- **App content.** The template is reviewed as source, built in CI, hashed, and embedded. Hosts apply the restrictive default CSP (no network from the iframe), so the app can only act through `tools/call`, which the host polices against the allowlist in §5. The app never receives the user's credential.
- **SQL.** `preview_table` composes SQL only from validated identifiers and is single-relation by construction (M10); `query_sql_readonly` and `query_event_log` keep the fail-closed classifier plus the API's own check plus the locked-down DuckDB connection (three layers, as CAT-214 established). CAT-216 gains a note to verify its fix against `preview_table`.
- **Rate limits and body caps** (M16) replace the implicit protection the uvicorn worker pool used to give.
- **Supply chain.** Go modules vendored and checked with `govulncheck`; the app's npm build pinned by lockfile; the HTML artifact's hash recorded in the release notes.

## 7. Delivery

| Phase | Scope | Exit |
|---|---|---|
| **A — Parity** (~1 wk) | `mcp/` module, SDK wiring, 18 tools verbatim with the frozen-fields CI diff (M17), CAT-214 classifier port with the shared test corpus, M18 credential handling, Dockerfile, Deployment (internal Service only), `/healthz` `/readyz`, unit tests | A 2025-11-25 client (Kobe proxy) and a 07-28 SDK client both list and call every tool against staging by port-forward; Foundry e2e `agents-mcp.spec.ts` passes against the Go server |
| **B — Compliance** (~1 wk) | Stateless 07-28 mode, versions (M4), static capabilities (M9), `server/discover`, header validation, cache hints, deterministic order, error codes, introspection gate (M14), limits (M16), metrics, OTel propagation | Official MCP conformance suite green for 2026-07-28 and 2025-11-25; `-32020` on header mismatch proven; anonymous request → 401; two-credential request → 400; a Kobe run's trace id visible in an API log line |
| **C — Discovery + App** (~1.5 wk) | M10 tools with output schemas, `describe_table` typing, `open_lakehouse_explorer`, the Explorer app (M11, M19), `resources/list` and `resources/read` for `ui://` | **"Explorer in Claude" gate:** from a personal key the app opens in Claude Desktop and in the ext-apps `basic-host`; expanding a namespace makes exactly one tool call; a table shows schema and a 50-row preview; **Use in chat** produces the message; a model turn after a selection shows the context was received; the template hash in `_meta` matches the CI artifact |
| **D — Cutover** (~0.5 wk + 1 wk soak) | M23 steps 2–4, re-consent notices, docs | Python `mcp_server/` deleted; API host has no unauthenticated route; CAT-60/144/214 evidence re-pointed |

The **Kobe Explorer Gate** (rail click under the browser principal → composer insert → run) is the companion Kobe spec's gate.

## 8. Requirements on the Kobe Host (contract for the companion spec)

So that this server needs nothing Kobe-specific, Kobe must:

1. Probe `resources/list` at pin time and pin `ui://` resources by `contentHash` alongside tools; a drifted template is not rendered.
2. Serve `resources/read` for pinned `ui://` URIs to the browser through the Kobe server, not the sandbox (Kobe's proxy keeps "resources: method not found" for Pi).
3. Render the app with the ext-apps `AppBridge` or assistant-ui's MCP Apps renderer, enforcing the spec's default CSP, with a `tools/call` allowlist = the connector's pinned **read-only** tools whose visibility includes `"app"`, plus write tools a team admin has granted to that specific app (amended 2026-11-12, see [APP-GRANT-CONTRACT.md](APP-GRANT-CONTRACT.md)).
4. Route app `tools/call` through the existing decide pipeline under a **browser principal** (member + team, no thread): read-only tools, plus per-app write grants keyed `(team, connector, template_uri, tool)`. A grant never overrides a deny or ask rule and never widens exposure ([APP-GRANT-CONTRACT.md](APP-GRANT-CONTRACT.md)).
5. **Rail rule:** a pinned connector tool with `_meta.ui` and no required arguments is a rail app; clicking it calls that tool under the browser principal and renders the result with the template (no model turn).
6. `ui/message` → **insert into the composer draft, do not send**; `ui/update-model-context` → the next run's context; deny `ui/open-link` and `ui/download-file`.
7. Show the app in the rail "Apps" section when the connector is enabled for the team and the member holds a grant.

## 9. Metrics

- Explorer p50 time-to-first-tree < 1.5 s on the demo lake (one `/namespaces` call); expand-a-namespace < 500 ms (one listing call).
- Conformance suite: 100% for 2026-07-28 and 2025-11-25.
- Zero authorization-relevant code paths in `mcp/` (reviewed: the only policy is the SELECT classifier and identifier validation).
- After cutover: API p99 latency unchanged or better; MCP error rate < 0.5% excluding 4xx from upstream; 401s on `/mcp` visible for the first time.

## 10. Resolved Questions (grill-me 2026-10-18)

| Q | Decision |
|---|---|
| Q1 repo | Monorepo `mcp/` like `rust-flight/` (M1) |
| Q2 floor | Drop 2025-03-26; serve 07-28, 11-25, 06-18 (M4) |
| Q3 introspection | Gate every request, 60 s cache, fail closed (M14); plus one credential per request (M18) |
| Q4 launch | Rail launch = host calls `open_lakehouse_explorer` under the browser principal (M12, §8.5) |
| Q5 preview | Dedicated `preview_table`, never app-composed SQL (M10) |
| Q6 MRTR | None in v1; CAT-63 may add it behind a flag (M8) |
| Q7 tree source | `/namespaces` + per-namespace expand, 30 s cache; tree endpoint never called (M20) |
| Q8 OAuth | Out of scope; one line to the User Service spec (M22) |
| Q9 node kinds | Tables and views; no feature views (M21) |
| Q10 theming | Inherit host theme, inline + fullscreen (M11) |
| Q11 re-consent | Accept one re-consent; freeze names/descriptions/annotations by CI diff (M17) |
| Q12 preview privacy | Ship; single-relation SQL is outside CAT-216's bypass (M10, §6) |
| (new) notifications | Static capabilities, no `subscriptions/listen` (M9) |
| (new) limits | Table in M16 |
| (new) interactions | Context on select, composer insert on "Use in chat" (M11, §8.6) |
| (new) stack | Preact + Vite single file, `go:embed` (M19) |
| (new) typed outputs | Six spec-owned tools only (M7) |
| (new) cutover | M23 sequence; Chris flips the ingress rule |
| (new) gates | Decoupled from Kobe (M24) |

## 11. Sources

- MCP 2026-07-28 changelog and blog post ([changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [post](https://blog.modelcontextprotocol.io/posts/2026-07-28/)); SEP-2575 stateless, SEP-2243 headers, SEP-2549 cache, SEP-2322 MRTR, SEP-2106 schemas, SEP-2577 deprecations, SEP-414 trace context.
- Go SDK v1.8.0 docs: `docs/protocol.md` (lifecycle, discovery, per-request `_meta`, headers, stateless mode required for 07-28), `docs/server.md` (MRTR, cacheable results, extensions).
- MCP Apps extension: `modelcontextprotocol/ext-apps` specification (2026-01-26 and draft), SDK v2.0.3; [overview](https://modelcontextprotocol.io/extensions/apps/overview).
- Catalyst: `mcp_server/*.py`, `api/routes/{namespaces,tables,query}.py`, `api/middleware/auth.py` path map, `docs/external-integration/auth-introspection.md`, `docs/agents/evidence/mcp.md`; Hadron CAT-60, CAT-63, CAT-144, CAT-194, CAT-197, CAT-199, CAT-214, CAT-216.
- Kobe: `services/mcp-proxy/src/{mcp,upstream,credentials,probe}.ts` (2025-11-25, one session per call, bearer forwarding, resources not offered).
