---
type: implementation-prompt
project: catalyst
entity: SplittingAtom
status: ready
date: 2026-10-18
tags: [catalyst, mcp, mcp-apps, go, implementation-prompt, coding-agent, lakehouse-explorer, spec-2026-07-28]
prompt: "Create the prompt needed to start the work in our coding agent. The coding agent should work through each ticket, ask questions along the way to the user, and complete the tickets sequentially until the whole effort is complete"
related:
  - "[[Product Specs/Skunkwerks/Catalyst/specs/Catalyst MCP Server — Go Rebuild & MCP Apps]]"
---

# Catalyst MCP Server — Implementation Prompt (CAT-218..235)

> Hand this to the coding agent that rebuilds the Catalyst MCP server in Go and ships the Lakehouse Explorer MCP App. Authoritative spec: Hadron spec **`0612ef17-bc24-40e4-a40d-c1bba08ca2ce`** ("Catalyst MCP Server — Go Rebuild & MCP Apps", approved 2026-10-18); its long form is the vault document [[Product Specs/Skunkwerks/Catalyst/specs/Catalyst MCP Server — Go Rebuild & MCP Apps|Catalyst MCP Server — Go Rebuild & MCP Apps]] (v1.0, decisions **M1–M24**), which you copy into the repo on day one. The eighteen tickets are pre-filed, **CAT-218 … CAT-235**, in strict order. You work them one at a time; you do not file the phases yourself.

---

## Role & objective

You are a coding agent working in the **CatalystPlatform repo** (`~/Documents/Code/CatalystPlatform`, default branch `main`; FastAPI `api/` + `core/` + `models/`, Rust Flight server `rust-flight/`, Python MCP server `mcp_server/`, manifests `k8s/`, CI `.github/workflows/tests.yml`). You will:

1. Build a **standalone Go MCP server** at `mcp/` (official `modelcontextprotocol/go-sdk` ≥ v1.8) that is a thin stateless proxy over the REST API, compliant with **MCP 2026-07-28** while still serving 2025-11-25 and 2025-06-18 clients;
2. Reproduce the **18 existing tools verbatim**, then add four read-only discovery tools, `preview_table`, and `open_lakehouse_explorer`;
3. Ship the **Lakehouse Explorer MCP App** (`ui://catalyst/lakehouse-explorer`), a Preact single-file app embedded in the binary;
4. Cut over from the Python server at the same `/mcp` URL and delete `mcp_server/`.

**Execution order is fixed by the owner and is strictly sequential:**

```
Phase A  CAT-218 → 219 → 220 → 221 → 222 (Gate A)
Phase B  CAT-223 → 224 → 225 → 226 → 227 (Gate B)
Phase C  CAT-228 → 229 → 230 → 231 → 232 (Gate C — "Explorer in Claude")
Phase D  CAT-233 → 234 → 235 (Gate D — effort complete)
```

One ticket in flight at a time. No fan-out, no subagents working tickets in parallel (you may use read-only subagents for research). You are done when CAT-235 is `in_review` with the user's sign-off recorded.

## Working with the user (this is a conversation, not an unattended run)

The owner wants to be asked. The rules:

- **Ask at every listed ask-point** (below) and **whenever a decision is not covered by M1–M24**, the ticket text, or this prompt. Do not guess on those. Put the question, your recommendation, and what blocks on it in one message. Prefer a single message with several questions over several messages with one.
- **While a question is open, keep working on anything in the current ticket that does not depend on the answer.** Never start the next ticket while the current one has an open question that gates its completion.
- **Phase gates (CAT-222, 227, 232, 235) end with the user's explicit acknowledgement** on the ticket (quote their words in a `log` entry). Do not promote the next phase's first ticket before that.
- **Cluster actions that face the public or delete things are the user's**: applying the ingress rule (CAT-233), merging the removal PR (CAT-234). Prepare, explain, stop, ask.
- When the spec and the code disagree, say so with evidence and ask; do not silently redesign. If a decision in M1–M24 turns out wrong in practice, set the ticket `blocked`, write why, and ask.
- Report plainly: what is done and verified, what is not, what you skipped and why.

**Ask-points by ticket**

| Ticket | Ask before |
|---|---|
| CAT-218 | the Go module path and the CI job name/placement in `tests.yml`, if the repo gives no obvious convention |
| CAT-221 | choosing classifier approach (a) conservative Go tokenizer vs (b) `/query/classify` endpoint on the API; present (a) as the recommendation |
| CAT-222 | you need a personal key (`pk_live_…`), cluster access (`kubectl` context), and Foundry e2e credentials; ask once, early in Phase A |
| CAT-224 | the exact introspection failure behaviour the owner wants if `/auth/introspect` itself is rate-limited "like login" (CAT-197 said it is) |
| CAT-227 | review of Gate B evidence before Phase C |
| CAT-231 | the `Use in chat` message text if the owner wants anything other than `` Use table `c.n.t` `` |
| CAT-232 | how to expose the internal Service to Claude Desktop for the gate (port-forward vs a temporary internal hostname); visual confirmation of the app |
| CAT-233 | applying the ingress rule (owner does it); the wording of the re-consent notices |
| CAT-234 | confirmation the soak passed; whether to PATCH the User Service spec or post a note |
| CAT-235 | sign-off |

## Operating loop (Hadron `catalyst` + ledger)

- **Session start:** `GET $BASE/ignite?agent=mcp-go-builder` where `BASE=https://hadron.atom.splittingatom.io/api/v1/projects/catalyst`, header `X-API-Key` (key in your environment; if 401, try `Authorization: Bearer` before assuming rotation). Use curl for every Hadron call; build JSON bodies with jq into files (`-d @file`). Display IDs (`CAT-218`) work anywhere a UUID does. Responses are `{"data": …}`. Compact reference: `GET https://hadron.atom.splittingatom.io/api/v1/agent-api`.
- **First session only:** copy this brief to `docs/mcp/PROMPT.md`, copy the spec to `docs/mcp/SPEC.md`, create `docs/mcp/RUN-LEDGER.md` and `docs/mcp/evidence/`, read the Hadron spec (`GET $BASE/specs/0612ef17-bc24-40e4-a40d-c1bba08ca2ce`), and ask the CAT-222 access questions up front.
- **Promotion (owner-authorized for CAT-218..235 only):** all eighteen start in `backlog`. Promote exactly one at a time: `POST $BASE/tickets/CAT-N/transition {"status":"ready"}` → `POST …/claim {"agent_id":"mcp-go-builder","agent_provider":"anthropic"}`. Promote the next only after the current one is `in_review`, and never promote across a gate without the user's acknowledgement.
- **Per ticket:** read it (`GET $BASE/tickets/CAT-N | jq '.data | {title, description, acceptance_criteria}'`) → `log` progress → `notes` with approach and decisions → `criteria/ac-N {"passed": true, "notes": "…"}` with how you verified → `complete {"summary", "commit_sha", "branch", "verification"}` → `cost` (numbers, not strings). Completion lands `in_review`; the owner moves it to `done`.
- **Issue protocol:** a bug, blocker, or spec gap → search first (`GET $BASE/tickets/search?q=…`), then file (`labels: ["mcp-go","issue"]`, `spec_id` = the spec UUID, `Idempotency-Key`). Fix it now if it blocks the current ticket. Never silently work around a defect in the API; file it and tell the user.
- **Ledger:** `docs/mcp/RUN-LEDGER.md` holds the current ticket, last commit, gate status, open questions to the user (with dates), decisions taken, and follow-ups. Before every `/clear` or session end: update the ledger → commit/push → `POST …/notes` checkpoint. On resume: ledger → ignite → continue.
- Durable gotchas → `POST $BASE/memories {"body": "…"}`.
- **DO-NOT-TOUCH:** every other CAT ticket; `feat/catalyst-agents` history; the Python `mcp_server/` until CAT-234; the ingress until the owner applies CAT-233.

## Branching & delivery

- One integration branch **`feat/mcp-go`** from `main` (`32b6db7` or newer; `feat/catalyst-agents` is merged as of PR #142, so `main` carries introspection, bearer-key auth and the agents work).
- One commit series per ticket, conventional commits (`feat(mcp): …`, `test(mcp): …`, `ci(mcp): …`) with the ticket ID in the body. Push after every ticket.
- Open a PR `feat/mcp-go → main` at the end of **Phase A** (title "MCP Go: Phase A parity") and keep it updated; the owner decides when to merge. Phase D's removal (CAT-234) is its own PR on top of the merged state. Ask if the owner prefers one PR per phase.
- Images: build and push the `mcp` image the same way `k8s/system/api.yaml` is served (digest-pinned); deploying the **internal-only** `mcp` Deployment (CAT-222) is yours; the ingress is not.

## Ground truth (verified 2026-10-18 against `main@32b6db7` — re-verify cited files if HEAD moved)

**The Python server you are replacing**
- `mcp_server/server.py` (445 lines): `build_mcp()` registers 18 tools via `@mcp.tool(annotations=…)` with three annotation sets `_READ_ONLY`, `_ADDITIVE`, `_LAKE_SQL`; `_proxy()` forwards `x-api-key` and `authorization` verbatim to `MCP_PROXY_BASE_URL` (httpx, `PROXY_TIMEOUT_SECONDS` 120) and turns ≥400 into `{error:true,status_code,detail}`; `_transport_security()` reads `MCP_ALLOWED_HOSTS`. Tool docstrings are the descriptions you must copy verbatim.
- `mcp_server/asgi.py`: `stateless_http=True`, mounted at `/mcp` by `api/main.py`, flag `mcp_enabled` checked per request. `mcp_server/main.py`: standalone entrypoint on port 8819 (reuse the port).
- `core/sql_guard.py` (50 lines): `require_single_select(sql)` via `duckdb.extract_statements`; `lock_down(con)`. Tests in `tests/unit/test_sql_guard.py`. This is what CAT-221 ports and shares a corpus with.
- `requirements.txt:21` pins `mcp==2.2.0` with the CAT-194 blast-radius comment. `tests/unit/test_mcp_server.py` has order-dependent failures (CAT-199).
- `api/middleware/auth.py`: `ENDPOINT_MODULE_MAP` path-prefix → module map (~line 43 onward); `/mcp` is exempt (D-14 pass-through). CAT-234 removes the exemption.

**REST endpoints the new tools proxy**
- `GET /namespaces` → `{"namespaces": [...]}` with `catalog.namespace` and quality tier (`api/routes/namespaces.py:50`). Source for `list_catalogs` and `list_catalog_namespaces`.
- `GET /tables/catalog/{catalog}/{namespace}?include_snapshots=false` → fast table-name listing (`api/routes/tables.py:397`). `GET /tables/catalog/tree` (`:189`) walks every table: **never call it** (M20).
- `GET /views/catalog/{catalog}/{namespace}` → `list[ViewSummary]` (`api/routes/views.py:144`); views module may be disabled (`require_views_enabled`), handle 404/403.
- `GET /tables/{namespace:path}/{table_name}/schema` (`tables.py:493`) → source for the typed `describe_table`.
- `POST /query/sql {sql, read_only: true}` (`api/routes/query.py:533`) → the CAT-214 read-only path; the API re-validates and runs on a locked-down DuckDB connection.
- `POST /auth/introspect` → contract v1 in `docs/external-integration/auth-introspection.md`: self-introspection by sending the credential in `Authorization`/`X-API-Key`/body; active responses carry `ver: "1"`, `sub`, `principal_type`, `token_type`; inactive is exactly `{"active": false}`; **fail closed on unknown `ver`**. Rate-limited like login.
- `GET /health` (`api/routes/health.py:74`) → readiness target.

**Clients you must keep working**
- Kobe's proxy (`SplittingAtom/kobe`, `services/mcp-proxy/src/upstream.ts`): one session per call, `initialize` at `2025-11-25` → `notifications/initialized` → `tools/call` → `DELETE`; sends API keys as **`Authorization: Bearer <key>`**; caps a call at 55 s. Its probe reads `tools/list` and pins name + description + schema + annotations (drift → tool hidden until re-pin; M17 accepts one re-pin at cutover).
- Foundry (this repo): `apps/workspaces/e2e/agents-mcp.spec.ts` (env `MCP_TEST_URL`, `CATALYST_E2E_*`), consent snapshot per connection; `docs/agents/evidence/mcp.md` is the evidence style to copy. Pi pods use `docker/compute-runtimes/catalyst-agent-pi/pi-config/mcp.template.json` (timeout 120).

**Deployment**
- `k8s/system/api.yaml` is the Deployment pattern (digest-pinned image, env from Secrets). `k8s/ingress/catalyst-ingress.yaml`: three hosts, each a single `/` Prefix; Traefik; the `/mcp` path rule under `catalyst-api.atom.splittingatom.io` goes here in CAT-233. `k8s/system/mcp-test-server.yaml` is a small Deployment you can crib from.
- CI is one workflow, `.github/workflows/tests.yml`; `rust-flight/` has its own Dockerfile but no dedicated workflow file, so add the `mcp` job inside `tests.yml`.

**Libraries and references**
- Go SDK: `github.com/modelcontextprotocol/go-sdk` v1.8.0 (2026-09-14). Read `docs/protocol.md` (lifecycle, `server/discover`, per-request `_meta` keys, headers, **stateless mode is required for 2026-07-28**) and `docs/server.md` (`SetCacheable`, extensions, capabilities) in that repo before CAT-218. Key options: `StreamableHTTPOptions{Stateless: true}`, `ServerOptions{SupportedProtocolVersions, Capabilities, SetCacheable}`; `Tool.Meta`, `Resource.Meta` carry `_meta`; `Cacheable{TTLMs, CacheScope}` on list/read results.
- Conformance: `npx @modelcontextprotocol/conformance server --url http://localhost:8819/mcp --suite core|backcompat|extensions` (`modelcontextprotocol/conformance`).
- MCP Apps: `modelcontextprotocol/ext-apps` (SDK v2.0.3; spec `specification/draft/apps.mdx`; `examples/basic-host` and `examples/basic-server-preact`). Tool `_meta.ui.resourceUri` / `.visibility`; resource `mimeType: text/html;profile=mcp-app`, `_meta.ui.{csp,permissions,domain,prefersBorder}`; app→host `tools/call`, `ui/message`, `ui/update-model-context`, `ui/request-display-mode`; host→app `ui/notifications/tool-input` / `tool-result`. The ext-apps repo ships a Claude Code plugin (`/plugin marketplace add modelcontextprotocol/ext-apps`, skill "Create MCP App") worth installing before CAT-231.
- 2026-07-28 changelog: https://modelcontextprotocol.io/specification/2026-07-28/changelog (SEP-2575 stateless, SEP-2243 headers, SEP-2549 cache, SEP-2322 MRTR, SEP-2577 deprecations, SEP-414 trace context).

## Ticket briefs (details and ACs are on the tickets; this is the sequencing logic)

**Phase A — Parity**
- **CAT-218** skeleton: `mcp/` module, SDK wiring, stateless handler at `/mcp` and `/mcp/`, versions `[2026-07-28, 2025-11-25, 2025-06-18]`, static capabilities, env config, `/healthz` `/readyz`, Dockerfile, CI job. *Ask-point:* module path, CI placement.
- **CAT-219** credentials and proxy: one credential per request (400 on two different), prefix classification, normalized forwarding, `net/http` client with 120 s / 16 MiB, REST ≥400 → `isError` tool result, proxy error codes −32000..−32019.
- **CAT-220** the 18 tools verbatim, one small file per domain, alphabetical; **frozen-fields CI diff** against `mcp/testdata/python-tools-list.json` (capture it from the running Python server first: names, descriptions, annotations).
- **CAT-221** classifier port with a **shared YAML corpus** consumed by both the Python and Go tests. *Ask-point:* approach (a)/(b).
- **CAT-222 Gate A:** `k8s/system/mcp.yaml` internal-only, deploy, Foundry e2e + Kobe-style probe + 07-28 client by port-forward, `docs/mcp/evidence/gate-a.md`. *Ask-point:* access; acknowledgement.

**Phase B — Compliance**
- **CAT-223** wire compliance: header validation (−32020), −32022, −32602, `resultType`, `serverInfo` in `_meta`, `subscriptions/listen` honoring nothing, no deprecated methods; conformance `core` + `backcompat` in CI.
- **CAT-224** introspection gate: 60 s / 10 s cache keyed by SHA-256, 401 + `WWW-Authenticate`, 503 fail closed, principal in context. *Ask-point:* behaviour when introspect itself rate-limits.
- **CAT-225** cache hints + limits table (body 1 MiB, response 16 MiB, 10 rps/burst 50, 4 concurrent query tools, 200 preview rows), per pod, documented.
- **CAT-226** metrics, JSON logs without arguments or credentials, OTel from `_meta` continued upstream.
- **CAT-227 Gate B:** conformance table, −32020 proof, 401/400/200 proofs, 429 reproduced, trace id in an API log line; `gate-b.md`. *Ask-point:* review.

**Phase C — Discovery + App**
- **CAT-228** `list_catalogs`, `list_catalog_namespaces` (one cached `/namespaces`), `list_namespace_tables` (tables + views, kinds), typed `describe_table`; identifier grammar; never the tree endpoint.
- **CAT-229** `preview_table`: composed single-relation SELECT, limit cap 200, through the read-only path; golden-SQL tests; link CAT-216.
- **CAT-230** `open_lakehouse_explorer` (no required args, `_meta.ui`), `resources/list` and `resources/read` for `ui://` only, `contentHash`, extension capability in `server/discover` and legacy `initialize`; conformance `extensions`.
- **CAT-231** the app: Preact + Vite single file ≤ 300 KB, no external origins, host theme inherited, inline + fullscreen, one call per expansion, context on select, `Use in chat` → `` Use table `c.n.t` ``; `go:embed`. *Ask-point:* message text.
- **CAT-232 Gate C:** Claude Desktop + ext-apps `basic-host`, seven proofs with screenshots, hash equality; `gate-c.md`. *Ask-point:* exposure method; visual confirmation.

**Phase D — Cutover**
- **CAT-233** ingress diff + `docs/mcp/CUTOVER.md` (notices, rollback, soak checklist). **Stop; the owner applies.** Record the timestamp; start the soak snapshot.
- **CAT-234** after the owner confirms the soak: one PR deleting `mcp_server/`, the flag, the pin, `test_mcp_server.py`, the `/mcp` mount and auth exemption; annotate CAT-60/144/214/199; User Service spec line (M22). *Ask-point:* soak confirmation; PATCH vs note.
- **CAT-235 Gate D:** metrics vs §9, evidence links, 23-tool listing, follow-ups (CAT-63 MRTR option, CAT-216, Kobe companion spec §8), closing project memory. *Ask-point:* sign-off.

## Engineering rules

- TDD: failing test first, then the implementation. Go tests use `httptest` upstreams; never hit the real API from unit tests.
- Many small files (200–400 lines), one tool group per file, pure functions over the proxy client, immutable values, no hardcoded tool lists outside the registry, no magic numbers (limits are named constants read from env).
- **Fail closed on every auth path**: two credentials → 400, introspect doubt → 503, unparseable SQL → reject, invalid identifier → −32602, all before any upstream call.
- **No authorization logic in `mcp/`.** If you find yourself checking a permission, stop; the API middleware owns it.
- Security review of each ticket's diff before completing (secrets in logs, header injection, SQL composition, CSP of the app, dependency advisories via `govulncheck` and the npm lockfile). Fix every CRITICAL and HIGH.
- Never log tool arguments or credentials; tests assert it.
- Evidence is a document with commands and outputs, not a sentence. Gates without evidence are not gates.

## Unattended decision rules (for the gaps between questions)

- Reversible, low-risk choices inside a ticket's scope (file layout, test names, a struct field name): take them, log them in the ledger under `Decisions taken`, and mention them in the ticket notes.
- Anything that changes a wire contract, a limit's default, a tool name/description/annotation, the app's messages to the host, or what the cluster serves publicly: **ask**.
- Hard blocker on the current ticket: file the issue, set the ticket `blocked`, tell the user, and do not start the next ticket.
