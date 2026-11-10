# MCP Go Rebuild — Run Ledger

Spec: `docs/mcp/SPEC.md` (Hadron `0612ef17-bc24-40e4-a40d-c1bba08ca2ce`) · Brief: `docs/mcp/PROMPT.md` · Evidence: `docs/mcp/evidence/`
Agent id: `mcp-go-builder` · Branch: `feat/mcp-go` (from `main@32b6db7`)

## Current state

| Field | Value |
|---|---|
| Current ticket | CAT-233 (in_progress) — **CUT OVER 2026-10-19T01:15:41Z** (owner applied the ingress); soak day 0; awaiting notices + owner's Kobe test |
| Last commit | `e23c0af` (CAT-231) |
| Phase / gate | Phase D; **Gate C acknowledged 2026-10-18** ("Gate C confirmed, move to phase D"); **Gate B acknowledged 2026-10-18** ("gate B acknowledged. Move to phase C"); Gate A acknowledged 2026-10-18 |
| PR | #143 "MCP Go: Phases A–B" (kept updated) |

## Ticket progress

| Ticket | Status | Commit | Notes |
|---|---|---|---|
| CAT-218 | in_review | `098db06` | skeleton; evidence `evidence/cat-218.md` |
| CAT-219 | in_review | `0fde452` | credentials + proxy; evidence `evidence/cat-219.md` |
| CAT-233 | in_progress | `c4e26d4` | public /mcp → Go since 2026-10-19T01:15:41Z (owner); COMPUTE_MCP_URL set 01:19:54Z (agent); evidence `evidence/cat-233.md` |
| CAT-232 | in_review | `262e95e` | Gate C; evidence `evidence/gate-c.md` |
| CAT-231 | in_review | `e23c0af` | Lakehouse Explorer app (+ fix `8821370`); evidence `evidence/cat-231.md` |
| CAT-230 | in_review | `b9c0fd7` | explorer tool + ui:// resource; evidence `evidence/cat-230.md` |
| CAT-229 | in_review | `546342f` | preview_table; evidence `evidence/cat-229.md` |
| CAT-228 | in_review | `5b7ca4b` | discovery tools + typed describe_table; evidence `evidence/cat-228.md` |
| CAT-227 | in_review | `cbab7f7` | Gate B — **acknowledged** 2026-10-18; evidence `evidence/gate-b.md` |
| CAT-226 | in_review | `b691540` | metrics, logs, OTel; evidence `evidence/cat-226.md` |
| CAT-225 | in_review | `d9ef693` | cache hints + limits; evidence `evidence/cat-225.md` |
| CAT-224 | in_review | `30be68c` | introspection gate; evidence `evidence/cat-224.md` |
| CAT-223 | in_review | `d7260a5` | wire compliance + conformance; evidence `evidence/cat-223.md` |
| CAT-222 | in_review | `e49029e` | Gate A — **acknowledged** 2026-10-18; evidence `evidence/gate-a.md` |
| CAT-221 | in_review | `80021c6` | classifier + corpus; evidence `evidence/cat-221.md` |
| CAT-220 | in_review | `81b861f` | 18 tools + frozen diff + guard; evidence `evidence/cat-220.md` |

## Open questions to the owner

| Date | Ticket | Question | Recommendation | Blocks |
|---|---|---|---|---|
| — | — | none open | | |

Answered 2026-10-18 (all as recommended): module path `github.com/SplittingAtom/CatalystPlatform/mcp`; CI = new `mcp` job in `tests.yml` (no path filter); Gate A access = I mint a 30-day `pk_live_` for claude@ and use admin@/claude@ for Foundry e2e, kubectl via `ssh claude@compute1`; PRs = one PR kept updated (CAT-234 removal separate).

Answered 2026-10-18 (CAT-219): REST ≥400 text block stays byte-identical to Python's 2-space-indented `{"error": true, "status_code": N, "detail": …}`, with `isError: true` and `structuredContent {status_code, detail}` (ac-2 reads "text carries the API detail"); proxy codes `upstream_timeout` −32010, `upstream_unavailable` −32011, `response_too_large` −32012.

Answered 2026-10-18 (CAT-221, ac-4): classifier approach **(a)** — conservative Go tokenizer, strictly stricter than DuckDB, plus the API's `read_only=true` DuckDB re-check; no `/query/classify`. `query_event_log` refuses a `where` with `--`, `/*` or `;` outside literals (local 400); `query_sql_readonly` keeps accepting comments.

Answered 2026-10-18 (CAT-222): Gate A ac-2 = in-pod parity probe from claude@'s Foundry agent pod (agents-mcp.spec.ts targets the mcp-test-server fixture, not the Catalyst server); CAT-236 = set `COMPUTE_MCP_URL=http://mcp.catalyst.svc.cluster.local:8819/mcp` on cutover day 0 with the ingress rule, Python mount kept until every workspace pod has cycled.

Answered 2026-10-18 (CAT-223): conformance CI = `@modelcontextprotocol/conformance@0.2.0-alpha.12` pinned at `--spec-version 2026-07-28` and `2025-11-25` with an expected-failures baseline of fixture-absent checks only (the ticket's `core`/`backcompat` suites don't exist); legacy (11-25/06-18) `ping` answered, `logging/setLevel` + `prompts/*` refused everywhere, 07-28 `ping` → −32601.

Answered 2026-10-18 (CAT-224): introspect 429 → MCP 429 + upstream `Retry-After`, no stale serving, and forward the caller's `X-Forwarded-For` on introspect (per-client budget; CAT-204 XFF-trust caveat); cache **active only** per the introspection contract §5 (overrides spec M14's 10 s inactive cache).

Answered 2026-10-18 (CAT-225): 5th concurrent query tool waits ≤ 15 s then −32013 `too_many_concurrent_queries`; introspection cache TTL stays 60 s; ac-2 tested as burst 50 (51st immediate → 429), ac-1 tool results carry no cache fields (spec-correct).

Answered 2026-10-18 (CAT-226): API gets a small trace-logging middleware (one INFO line with `trace_id` for requests carrying `traceparent`) + API redeploy in CAT-226/227; I add the `catalyst-mcp` Prometheus scrape job to the live ConfigMap and commit the snippet.

Answered 2026-10-18 (CAT-228): tier on expand (`list_namespace_tables.quality` from `properties.quality`; `/namespaces` has no tier, spec M10 assumed it did); new tool descriptions approved verbatim.

Answered 2026-10-18 (CAT-229): `preview_table` composes **unquoted** `SELECT * FROM c.n.t LIMIT n` (API loads only unquoted references, `core/query.py:401`; grammar makes quoting unnecessary); limit absent/0 → 50, negative → −32602, >200 → 200. `preview_table` description approved 2026-10-18 (with CAT-230's).

Answered 2026-10-18 (CAT-230): explorer totals = catalogs + namespaces only (one cached call); `preview_table` and `open_lakehouse_explorer` descriptions approved verbatim.

## Decisions taken

- 2026-10-18 — Branch `feat/mcp-go` from `origin/main@32b6db7`. The untracked table-profiler skill files in the working tree are not part of this run and are never staged.

- 2026-10-18 — serverInfo name stays `catalyst` and `instructions` are copied verbatim from the Python server (wire identity unchanged); binary is `catalyst-mcp`.
- 2026-10-18 — SDK default response framing (SSE) kept, as FastMCP's default; Kobe's proxy reads both JSON and SSE.
- 2026-10-18 — Toolchain pinned `go1.26.9` (go directive 1.25.0) + builder `golang:1.26.9-alpine`: go1.26.2 stdlib had 19 govulncheck hits.
- 2026-10-18 — `MCP_ALLOWED_HOSTS` check applies to `/mcp` only, so kubelet probes on pod IP still reach `/healthz` `/readyz`. SDK localhost DNS-rebinding protection left on.
- 2026-10-18 — Resources capability declared static now (per CAT-218 text) even though `ui://` resources arrive in CAT-230; `resources/list` returns empty until then.
- 2026-10-18 — 2025-03-26 "refused" = handshake counter-offer of 2025-11-25 (lifecycle spec forbids erroring) + 400 on any request with that `Mcp-Protocol-Version`.

- 2026-10-18 (CAT-219) — Malformed credentials (non-Bearer `Authorization`, empty value, control characters/whitespace inside) are 400 like two credentials (fail closed); Python forwarded them verbatim.
- 2026-10-18 (CAT-219) — A JWT sent in `X-API-Key` is forwarded as `Authorization: Bearer` (classification is by value, not by header).
- 2026-10-18 (CAT-219) — Upstream 3xx is never followed and maps to `upstream_unavailable` (credential must not travel to a `Location`); Python's httpx returned the 3xx body.
- 2026-10-18 (CAT-219) — Text blocks are `json.Indent` of the raw REST body (key order, number forms and escapes kept) — same bytes as pydantic's `to_json(indent=2)` for the API's compact UTF-8 output. Non-JSON bodies → `{"raw": first 2000 chars}`; non-object JSON → `{"result": …}` as in Python.
- 2026-10-18 (CAT-219) — Text blocks whose indented size would exceed 32 MiB are emitted compact (security HIGH: depth-multiplied indentation); identical to Python for everything below that.
- 2026-10-18 (CAT-219) — `proxy.Path` refuses segments with `/ \ % ? #`, control chars or dot segments (uvicorn decodes before routing); tools turn that into −32602 in CAT-220.
- 2026-10-18 (CAT-219) — Logs carry a route template (`Request.Route`), never the argument-bearing path. `MCP_MAX_RESPONSE_BYTES` (16 MiB) added to config now; the full limits table is CAT-225.
- 2026-10-18 (CAT-219) — Repo-root `mcp/` is a Python namespace-package candidate for `import mcp`; harmless because the installed `mcp` regular package wins and the API image COPYs explicit dirs. Gone after CAT-234 drops the Python dependency.

- 2026-10-18 (CAT-220) — Frozen contract captured from the live Python `/mcp` (deployed `server.py` md5 = main). Descriptions keep Python's raw docstring indentation (that is what clients pinned). `descriptions.go` generated from the frozen file.
- 2026-10-18 (CAT-220) — Input schemas: pydantic-like relaxations — unknown arguments ignored (no `additionalProperties:false`), optional args nullable (pointer fields), required lists not nullable; Python defaults advertised in the schema and applied by the SDK.
- 2026-10-18 (CAT-220) — Free-form objects (`data`, `keys`, `filters`) forwarded as the caller's raw JSON (key order, big integers kept); typed bodies use ordered structs mirroring Python's key order; request JSON not HTML-escaped.
- 2026-10-18 (CAT-220) — **go-sdk v1.8.0 bug**: `"arguments": null` on a tool whose schema has defaults panics in jsonschema-go `ApplyDefaults` on an SDK goroutine net/http doesn't recover → whole process dies. `internal/guard` adds panic recovery + null→`{}` normalization as receiving middleware. Upstream issue not filed (outward-facing; asked owner).
- 2026-10-18 (CAT-220) — `poll_events` limit passes through unchanged (API enforces 1..1000, as with Python); `query_event_log` clamps 1..10000 in Go, SQL byte-identical to Python. ac-3's "≤ 10,000" applies to `query_event_log`.
- 2026-10-18 (CAT-220) — Path arguments that would change the upstream route (`/ \ % ? #`, dot segments) → −32602 before any upstream call; Python forwarded them raw.
- 2026-10-18 (CAT-220) — Until CAT-221 lands, `main` wires a fail-closed classifier stub: `query_sql_readonly` and `query_event_log` refuse everything (not deployed before CAT-222).

- 2026-10-18 (CAT-221) — Corpus `tests/sql_guard_corpus.yaml` (85 cases) read by both `tests/unit/test_sql_guard.py` (replacing its hand lists; message assertions kept via `error:`) and `mcp/internal/sqlguard`. Python verdicts are DuckDB 1.5.5 ground truth; `go:` overrides only toward reject, with `why:`; the Go test enforces never-looser.
- 2026-10-18 (CAT-221) — Go is stricter on: `PRAGMA …`, `$…` (dollar quotes, params), backtick identifiers, nested block comments (DuckDB nests; Go doesn't → fails safe), statements not starting with SELECT/WITH/FROM/VALUES/DESCRIBE/SHOW/SUMMARIZE/TABLE/(, and unquoted columns named like forbidden keywords (`set`, `use`, `load`, …; quoting passes).
- 2026-10-18 (CAT-221) — **Adversarial review broke v1 of the scanner** (3 bypasses: CR ends `--` in DuckDB; DuckDB nests `/* */`; non-ASCII before `E'`), plus a 4th from post-fix fuzz (`*/` overlapping `/*/*`). All fixed by refusing wherever the lexers could disagree (backslash in literals, non-ASCII outside literals, nested `/*`, non-ASCII whitespace/controls); 2nd review: 0 bypasses in 300k. Lesson: mutation fuzzing missed the lexer-disagreement class; targeted alphabets + adversarial review found it. Harness kept: `scripts/mcp/sqlguard_differential.py` — run before any classifier change.
- 2026-10-18 (CAT-221) — LOW recorded, not changed: `where` with `UNION ALL SELECT …` skips the event-log dedup on the first branch (no clause cut off; owner scope was comments and `;`).
- 2026-10-18 (CAT-221) — Differential fuzz (first rounds, before review): 100k mutated inputs, zero cases where DuckDB parsed a non-SELECT/multi-statement that Go accepted; Go "looser" only on DuckDB parse errors (nothing executes). Native `FuzzRequireSingleSelect` found a unicode-digit infinite loop (U+07C7) → fixed, seed kept in `testdata/fuzz`.

- 2026-10-18 (CAT-222) — `mcp` deployed internal-only: 2 replicas, digest-pinned (`605e3b3c…`), non-root/RO-rootfs/no SA token, ClusterIP `mcp:8819`; git manifest carries `:latest`, applied via sed to the digest (api pattern).
- 2026-10-18 (CAT-222) — Credential for gates: claude@ personal key `mcp-go-gate-a` (id `5c4d3464…`, expires 2026-11-17), value only in the session scratchpad. **Revoke after Gate D.**
- 2026-10-18 (CAT-222) — Upstream nondeterminism measured: `execution_time_ms` and the order of `/namespaces` and `/tables` vary between identical calls to the same API; `parity_probe.py` normalizes exactly those (shown as `same~`). Relevant for Phase C: discovery tools must sort.

- 2026-10-18 (CAT-223) — Real gap: SDK answers `prompts/*` (and legacy `logging/setLevel`) without declared capabilities; `guard.refuseUndeclared` → −32601 for prompts/*, logging/setLevel, completion/complete, resources/(un)subscribe at every version (ping untouched).
- 2026-10-18 (CAT-223) — Conformance gate is per check (`scripts/mcp/conformance_gate.py` + `mcp/conformance/expected-failures.yaml`), not the CLI's per-scenario baseline; gated = `--requirements` set + `enforce` (http-header-validation etc.); SKIPPED not passing; fixture entries must still show a missing-fixture message. CLI pinned by `mcp/conformance/package-lock.json`.

- 2026-10-18 (CAT-224) — Gate is a required `HandlerOptions.Authenticate`; introspect client never follows redirects (review MED); in-flight introspections capped (`MCP_INTROSPECT_MAX_INFLIGHT`=64 → 503); JWT without `exp` not cached; integer-only `Retry-After`. Conformance runs through `cmd/conformance-authproxy` (test-only, not in the image) with a CI-only key the stub introspect accepts.

- 2026-10-18 (CAT-225) — Principal reaches tool handlers via internal header `X-Catalyst-Mcp-Principal`, stamped by the gate on a request clone after deleting any inbound value (the SDK's TokenInfo key is unexported). Batch bodies refused (400) before auth (review MED). Conformance runner lifts the rate limit for its run.

- 2026-10-18 (CAT-226) — DEPLOYED: mcp `9c89826b` (gate+limits+telemetry); api/scheduler-worker/compute `11cf9c10` (git 8cfffdd = live 80caf88 + API TraceLogMiddleware only). Rollback digests: api `b56188f5`, mcp `605e3b3c`. Prometheus `catalyst-mcp` job live (ConfigMap backed up; **subPath mount → pod restart needed, reload alone does nothing**).
- 2026-10-18 (CAT-226) — Never pipe govulncheck/test commands through `tail` in a pass/fail chain: it hid GO-2026-6617 (x/net 0.59) for one commit; fixed in 8cfffdd.

- 2026-10-18 (CAT-228) — Typed tools (outputSchema) return REST failures as isError **text only** (structuredContent must match the schema; SDK validates even error results; TS client validates what it gets). Applies to describe_table now (error structuredContent gone; text unchanged) and to all Phase C typed tools. Names returned by the API that break `^[a-z][a-z0-9_]*$` are dropped (prompt-injection hygiene).

- 2026-10-18 (CAT-230) — Template hash computed from the go:embed bytes at startup (cannot drift). The conformance CLI has no MCP Apps (`ui`) scenarios; the extension is proven by unit tests. `caching / sep-2549-resources-read-caching-hints` now passes → baseline entry removed.
- 2026-10-18 (CAT-231) — The artifact gate enforces the ticket's intent (zero external origins) rather than the literal "no `https://`" rule, because the dependencies contain 11 inert URL constants (schema ids, DOM namespaces, a zod template, a doc example, a repo link). It uses an exact allowlist plus forbidden loading, connecting and evaluating constructs (`artifact-rules.mjs`, 34 tests). Flagged to the owner in the CAT-231 report. Vite's module-preload polyfill is disabled (it was the only `fetch(`).
- 2026-10-18 (CAT-231) — Found and fixed two latent bugs. (1) A typed-nil params pointer in `observe.metaOf` made every params-less request −32603; this was in the deployed CAT-226 build, and is fixed in `8821370`. (2) The root `.gitignore` rule `dist/` kept the `go:embed` source out of git, so CAT-230 failed on a clean checkout; fixed with a scoped negation and the artifact committed. Deployed mcp `d0362507` (rollback `9c89826b`).

- 2026-10-18 (CAT-232) — Gate C ran over a port-forward plus a local `mcp-remote` 0.14.3 stdio bridge in Claude Desktop with the claude@ gate key (owner decision). The temporary Desktop entry was removed afterwards. MCP Apps render in **regular** Desktop chats only; local agent mode calls the tool but never reads the `ui://` resource.
- 2026-10-18 (CAT-233) — Added `catalyst_mcp_errors_total{tool,error_class}`, because the §9 error rate excludes upstream 4xx and `requests_total` can't express that. Deployed mcp `164c2abf` (rollback `d0362507`). Ingress `/mcp` rule and `COMPUTE_MCP_URL` committed, not applied; the server-side dry run is valid. The pre-cutover baseline:
  - API p99 excluding `/mcp`: 0.084 s over 7 days;
  - Python `/mcp`: 1.44 M requests in 7 days (1.41 M POST, 32 k GET). It grows with API uptime and resets on restarts; a likely looping client, ~0 since the 21:50 UTC API restart, started around 10-07/08, principal unknown;
  - 7 Foundry pods on the Python URL.
  `cutover_check.py` tells the servers apart (both are named `catalyst`).
- 2026-10-19 (CAT-233) — The owner applied the ingress rule at **01:15:41Z** (kubectl-patch). The agent set `COMPUTE_MCP_URL` at 01:19:54Z. `cutover_check.py` passes on the public `/mcp` and `/mcp/`. Day-0 snapshot (15 min): 0 errors, 2 × 401 (checker), API p99 excluding `/mcp` 0.364 s (short window; baseline 0.084 s / 7 days), Python residual 378.
- 2026-10-19 (CAT-233) — Kobe re-pin.
  - Kobe's hourly drift refresh probes with **no credential**, so against the Go server, which requires auth, it gets `auth_required` and never detects the 5 new tools.
  - Deleting and re-adding the connector registered it unpinned: the new connector id had no admin key yet.
  - Fix used: auth=API key, enable the connector for a team, the admin saves their key, then `POST /v1/site/connectors/:id/pin` from the browser console (there is no UI for it). This pinned 23 tools (Go log: `tools/list` ok at 01:52:35Z). The owner confirmed "it worked".
  - Kobe gaps **filed** in Hadron project kobe: **KOBE-431** (refresh probes without credentials; bug, high), **KOBE-430** (an existing Re-probe button ticket, note added), **KOBE-432** (companion spec, MCP Apps host per SPEC §8; this is the CAT-235 ac-3 Kobe follow-up).
- 2026-10-19 (CAT-240 → CAT-241) — Owner asked for a second app, **lakehousepicker**, with drag-to-composer.
  - The spike (branch `spike/lakehouse-picker`, 7dca7c9, not for merge) showed that a native drag out of the app's sandboxed cross-origin iframe doesn't drop in a real browser, so drag is a no-go for MCP Apps.
  - Owner decisions: Kobe only; click to insert via `ui/message` (§8.6); contract approved (`open_lakehouse_picker`, `_meta.ui` visibility `["app"]`); the inserted text is just the backticked identifier.
  - The build is **CAT-241** (backlog; deploying it adds a public tool, so it needs a rollout notice). Kobe requirements are added to KOBE-432.

- 2026-10-19 (CAT-241 + CAT-242, branch `feat/mcp-apps-picker-query`) — Owner asked for two more apps: the **Lakehouse Picker** (CAT-241 contract) and **Lake Query** (editor + results), so a host can show the picker in a left rail and Lake Query in the middle.
  - Owner decisions: picker→query insertion is **host-routed** (Query publishes its SQL via model context; Kobe re-sends `tool-input`); `open_lake_query` visible to model+app with optional `sql` (pre-run through the read-only path; non-Apps hosts get rows); grid shows the first 200 rows + total, SQL unmodified.
  - Built: `mcp/internal/app` now a template registry (three `ui://` templates), `open_lakehouse_picker` (app-only) and `open_lake_query`; `mcp/app` builds three single-file artifacts (`APP=` env), `check-artifact` covers all; CI step renamed. `tools/list` 23 → **25**.
  - Verified: Go + app suites, local binary → production API, and the ext-apps basic-host with Playwright (evidence `evidence/cat-241.md`, `evidence/cat-242.md`). Review fixes: a host re-fill now supersedes a run in flight; a failed pre-run keeps `{sql, error}` in structuredContent.
  - Sample host `mcp/examples/dual-rail-host` (picker left, Lake Query middle, routing rule) verified live; it surfaced that Lake Query must publish its SQL while typing (fixed, debounced 400 ms).
  - **Not deployed**: adds two public tools → needs the CAT-233-style notice + Kobe re-pin (KOBE-431/430); Kobe routing/rail in KOBE-432.
  - **DEPLOYED 2026-10-19T21:50Z** (owner: "deploy the new MCP with changes"): mcp `a030912f` (git 7125924), 2/2 Ready on compute2/compute4, no panics. **Rollback digest: mcp `164c2abf`** (the CAT-233 cutover build). Live verification with a throwaway key (revoked): `tools/list` = **25**, `resources/list` = the three `ui://catalyst/*` templates (each reads as `text/html;profile=mcp-app`, ~261–265 KB), `open_lakehouse_picker` → 18 catalogs, `open_lake_query` pre-run `SELECT … LIMIT 3` → 3 rows / 22 columns, `DELETE …` → isError with `{sql, error}`, empty call → hint. Branch pushed (`origin/feat/mcp-apps-picker-query`).
  - Notices for this rollout (drafts, owner approves wording; same channels as CUTOVER.md §1): Kobe site admin → connector probe will show two changed/new tools (`open_lakehouse_picker`, `open_lake_query`), re-pin needed (KOBE-431/430 still mean the hourly probe cannot see them on its own); Foundry users → Recheck + Allow selected. Picker/Lake Query rails in Kobe remain KOBE-432.
- 2026-10-22 (Kobe chips, branch `feat/mcp-apps-picker-query`, **built, not deployed**) — Owner asked the Lakehouse Picker to say what each inserted item is, so Kobe can render chips with a per-kind icon.
  - Change: every picker click still sends the same text block (`` `cat.ns.name` ``), now followed in the same `ui/message` by one `resource_link` — `uri: catalyst://lakehouse/<catalog>[/<namespace>[/<name>]]` (segments percent-encoded), `name` = dotted identifier, `title` = last segment, `_meta["io.kobe/item-kind"]` = `catalog` | `namespace` | `table` | `view` (objects use the kind from `list_namespace_tables`). Caps: name ≤ 511, uri ≤ 2047; over the cap the link is dropped and the text goes alone. The bridge's `sendMessage` now takes a string or a content array (`src/model.ts` `pickLink`/`pickContent`, `src/bridge.ts`). Explorer, Lake Query, tools and the "Inserted …" status line are unchanged.
  - Also (owner, same day): tree icons in the apps — catalog = folder, namespace = database, table = table (swap in `src/icons.tsx`; affects the Explorer and Picker trees).
  - Verified: `tsc`, 91/91 vitest (new `test/pickLink.test.ts`, `test/icons.test.tsx`, Picker + bridge cases), `check-artifact` ok, `go test ./...` ok. New template hashes: picker `545cc3724b1f…`, explorer `27bf8edd6ff5…`, lake-query `00af3056c976…` (Lake Query only re-bundles the shared bridge; behaviour unchanged).
  - On deploy: Kobe site admin must re-pin + approve the new `lakehouse-picker` template (and the other two if Kobe pins per hash) before members get it; no `tools/list` change (still 25).
- 2026-11-07 (Lakehouse Picker = just the tree, branch `feat/table-profiler-skill`, **DEPLOYED 2026-11-07T05:03Z**, owner: "commit, then rebuild and digest-pin the mcp deployment") — Owner asked to simplify the picker UI to just the tree. Commit `16cd304`: header bar (wordmark, hint, refresh button), the "Inserted …" status line and the Insert tooltips are gone; the lazy tree and the `ui/message` text + `resource_link` contract are unchanged; the only non-tree chrome is an error line when the host refuses an insert. Tests: picker refresh test replaced by a bare-tree test (107/107 vitest, `go test` ok, `check-artifact` ok). New picker template hash `84810dca44d5…` (explorer `27bf8edd…` and lake-query `00af3056…` unchanged; `workspace-picker.html` byte-identical).
  - mcp `01c18746` (git 16cd304), 2/2 Ready on compute1/compute3. **Rollback digest: mcp `a030912f`** (git 7125924, the CAT-241/242 build). This rollout also carries `4955686` (Kobe chips `resource_link` + folder/database/table icons, built 2026-10-22 and not deployed until now) and the shared-module changes from the foundry-mcp series; `foundry-mcp` was not rebuilt (still `fecb32f2`).
  - Live verification with a throwaway claude@ personal key (id `85643794…`, revoked, HTTP 204): `serverInfo.version` = 16cd304…, `tools/list` = **25**, `resources/read ui://catalyst/lakehouse-picker` → `text/html;profile=mcp-app`, 260742 bytes, sha256 `84810dca…` = local build, no "Catalyst · Picker" / hint strings; `open_lakehouse_picker` → 17 catalogs, 30 namespaces.
  - Still owed (unchanged from 2026-10-22): Kobe site admin re-pin + approve the new `lakehouse-picker` template hash (KOBE-431/430), no `tools/list` change.
- 2026-11-07 (Lakehouse Picker drag source, branch `feat/picker-drag`, **built, NOT deployed** by owner instruction) — Owner wants drag-from-picker into Kobe's composer. Re-reading the CAT-240 spike: it was tested in the ext-apps basic-host, whose composer has no drop handler for the picker's types, and its own status line reported "not accepted by the drop target"; a sandboxed cross-origin iframe may start a native drag and the browser carries it to the parent page, so the no-go was the host, not the browser. Kobe already accepts Files-tree drags this way (`application/x-kobe-workspace-path` → composer-mention-drop). Contract handed to the Kobe agent (owner building that side): `effectAllowed=copy`; `text/plain` = backticked identifier; `application/x-catalyst-lakehouse+json` = `{kind, catalog, namespace?, name?, identifier, uri}` with the click's resource_link facts, omitted beyond MAX_LINK_NAME/URI; `dataTransfer.types` only during dragover, data on drop; the drop must equal the ui/message state (text + chip). Implementation `mcp/app/src/picker/drag.ts` + `drag.css` (Lakehouse-only, so `workspace-picker.html` is byte-identical); every pick button is `draggable`; the drag ghost is a permanent off-screen span because the artifact gate forbids `createElement(` at run time; setDragImage failures are tolerated. Tests: `test/drag.test.ts` + Picker drag cases (116/116 vitest, happy-dom's real DataTransfer, dragstart dispatched directly because fireEvent copies transfer fields read-only), `check-artifact` ok, `go test` ok. New picker template hash `d40f4d691704…` (deploying it = another Kobe re-pin + approve). Untested in a real browser until the Kobe side lands; first check there = a `text/plain` drop into the composer with no Kobe change.
  - **DEPLOYED 2026-11-07T13:38Z** (owner: "the Kobe side is ready, deploy it"): mcp `9bd7a0d1` (git cf218c3), 2/2 Ready on compute2/compute4, both pods log `version` cf218c3…. **Rollback digest: mcp `01c18746`** (git 16cd304, the bare-tree build). `foundry-mcp` not rebuilt.
  - Live verification with a throwaway claude@ personal key (id `04c238bb…`, revoked, HTTP 204): `serverInfo.version` = cf218c3…, `tools/list` = **25**, `resources/read ui://catalyst/lakehouse-picker` → `text/html;profile=mcp-app`, 261837 bytes, sha256 `d40f4d69…` = local build; `open_lakehouse_picker` → 17 catalogs, 30 namespaces.
  - Kobe at deploy time still serves the previous template (`connector_ui_resources` row for connector `289b6c8e`: sha `84810dca…`, pinned, approved 05:06Z, no drag MIME in the html). Owed: site admin re-probe + approve the `d40f4d69…` template, then the real-browser drag check (picker row → composer; expect text `` `cat.ns.name` `` + chip, same as a click).
- 2026-11-07 (Lakehouse Picker pointer drag over the bridge, CAT-247, branch `feat/picker-pointer-drag` on `feat/picker-drag`, **built, NOT deployed**) — The owner's real-browser check of the deployed native drag (mcp `9bd7a0d1`) in Chrome: the drag started but nothing accepted the drop. Chromium refuses native HTML5 drags between cross-origin frames of one page (crbug.com/59081; `IsValidDragTarget` + Blink's `drag_initiator_` origin check) and Kobe's app frame is `sandbox="allow-scripts"` with an opaque origin, so the page never sees it; Firefox delivers it (probed in Playwright Chromium + Firefox). Replaced by a pointer-driven drag the host sees over the bridge, per the shared `DRAG-CONTRACT.md` (Kobe side KOBE-553): pointerdown (primary button) + a move past 6 CSS px → `setPointerCapture` on the row (keeps pointermove/pointerup coming while the pointer is outside the frame, frame-relative CSS px) → JSON-RPC notifications `kobe/notifications/drag-start {item, x, y}` (item = the old JSON payload from `dragPayload`, no drag when the click would send no resource_link), `drag-move {x, y}` (latest point, at most one per animation frame, at most 30 in any second), `drag-end {x, y}`, `drag-cancel {}` (pointercancel, lostpointercapture without an up, Escape, frame hidden). The host draws the ghost and the cue and inserts the item. A release under the threshold is still a click (`ui/message` unchanged); the click after a drag (or an Escaped drag) is suppressed once; keyboard activation unchanged; rows `touch-action: pan-y`; `dragging` class while dragging. Rows are no longer `draggable`, the ghost span and the DataTransfer code are gone (so the Firefox native path ends too). Sent through the ext-apps `App.notification()` (2.0.3 passes non-spec methods through unvalidated and unwrapped; its capability check is a no-op), the same postMessage channel as every other message; never awaited, failures dropped. Code: `mcp/app/src/picker/drag.ts` (`PointerDrag`), `pickerBridge.ts` (`PickerBridge extends Bridge` + `pickerBridge(app)`, kept out of the shared `bridge.ts` so `lakehouse-explorer.html`, `lake-query.html` and `workspace-picker.html` stay byte-identical). Tests: 134/134 vitest — `test/drag.test.ts` (threshold, capture, start/move/end/cancel payloads, per-frame coalescing, 30/s cap over a 2 s burst checked per sliding second, no move after the release, Escape, lostpointercapture, pointercancel, visibility, click suppression and no stale suppression, ignored buttons/pointers/over-cap items; fake rAF/performance timers, capture stubbed), Picker pointer-drag cases (no `draggable`, payloads per kind, click under the threshold, Escape, keyboard), `test/pickerBridge.test.ts` (a real ext-apps `App` over a fake transport emits exactly `{jsonrpc, method, params}`); `check-artifact` ok; `go test ./...` ok. New picker template hash `a22b2cf57a3c124776af1ba3ecc29eb94ce59aa8b2c16e185511c68734a17d35` (264895 bytes; deploying it = another Kobe re-pin + approve). End-to-end check owed: Kobe's `e2e/browser/tests/frame-drag.spec.ts` (Chromium + Firefox).
  - **DEPLOYED 2026-11-07T19:51Z** (owner: "deploy the picker"): mcp `0d6e9345` (git e614f85), 2/2 Ready on compute1/compute3, both pods log `version` e614f85. **Rollback digest: mcp `9bd7a0d1`** (git cf218c3, the native-drag build). `foundry-mcp` not rebuilt. Built from an rsync of `mcp/` only (`~/catalyst-mcp-cat247` on compute1, removed after). Kobe gate1: site owner re-probe said "1 app template to review"; the `lakehouse-picker` template `a22b2cf5…` approved 19:53Z (rail placement kept; explorer and lake-query unchanged). Proof: Kobe's `frame-drag.spec.ts` against gate1 with the live picker (no intercept) passed in Chromium and Firefox at 20:0xZ: a real pointer drag of a picker row onto the composer adds the click's chip and the send carries it.

## Soak log

| Day | Window | Error rate | 429 | 401 | API p99 per endpoint (vs 7d) | /health rps | Python residual | Notes |
|---|---|---|---|---|---|---|---|---|
| 0 (2026-10-19T01:35Z) | 15m | 0.0 | 0 | 2 | (API-wide 0.364 s: not comparable, see CAT-237) | — | 378 | only checker traffic so far |
| 0 (2026-10-19T02:30Z) | 1h | 0.0 (394 req; 4 upstream_4xx excluded) | 0 | 6 | query/sql 4.71 (6.65) ✓; schema 0.49 (0.50) ✓; **namespaces 2.33 (0.99) ⚠; auth/introspect 2.20 (0.49) ⚠** | 62 | 1458 | Kobe test: 180 describe_table + 15 query_sql_readonly; 0 panics, 0 gate 503s. ⚠ rows are API-wide, not from Go (Go makes ~29/1758 introspects/h); likely the CAT-237 load. Watch |

## 2026-11-10 — Storage MCP App + storage tools (CAT-248, branch `feat/mcp-apps-dashboards`)

Owner ask: MCP-UI dashboards for Foundry cluster stats, Catalyst Storage and Foundry Containers (one ticket, CAT-248; the Foundry half is in `docs/mcp/foundry/RUN-LEDGER.md`).

- catalyst-mcp: `list_storage_buckets` (model+app; GET `/storage/status` + `/storage/buckets?include_disabled=`; allow-listed projection, UUID/token validation, control characters stripped, 200-bucket cap; credentials never read) and the launch tool `open_storage` (`_meta.ui` → `ui://catalyst/storage`, model+app, optional `include_disabled`). `tools/list` 25 → **27**; `resources/list` 3 → **4**. Per-bucket size/object counts were dropped from the plan: the REST layer's `BucketMetrics` is a placeholder of zeros (`core/storage_repository.py:_get_bucket_metrics_quick`).
- App `mcp/app/src/storage/` (264,129 B, sha `537e034e…`): tiles (buckets, default, tier coverage badges), bucket table, details pane, Show-disabled toggle, Refresh; publishes an overview context after every load and the bucket on selection. The three lake bundles rebuilt byte-identical (explorer `27bf8edd…`, picker `a22b2cf5…`, lake-query `00af3056…`), so pinned hosts keep their hashes.
- Verified: `go test ./...` + `-race` on the changed packages, vitest 173/173 (21 files), `check-artifact` ok ×7, `tsc` clean. Live from a local binary against the production API as admin@: tools/list 27, resources/list 4, `resources/read` sha == committed, `open_storage` → 4 buckets (bronze/silver/gold/sandbox all covered, no default bucket flagged live), `include_disabled` → 5; no credential field in any output. Host-level render pass: `docs/mcp/evidence/cat-248.md`.
- **DEPLOYED 2026-11-10** (owner: "deploy"; PR #150 merged as `c03c6d9`): `mcp@sha256:6efedf64…` (2/2, no errors). **Rollback digest `0d6e9345…`.** Live on the public `/mcp` as admin@: tools/list **27**, resources/list the 4 `ui://catalyst/*` templates, every `resources/read` sha == committed, `open_storage` → 4 buckets. Notices owed: Kobe's connector probe shows two new tools and needs a re-pin (KOBE-431/430 still mean the hourly probe cannot see them on its own); Foundry agent connections need a Recheck.

## Follow-ups

- ~~CAT-219: upstream `Transport` timeouts~~ done (dial 5 s, TLS 5 s, response-header = proxy timeout). Revisit the server-wide `WriteTimeout` (proxy timeout + 15 s) if any response ever streams longer than one tool call (go-reviewer M1/L7).
- ~~CAT-221: decide whether the classifier rejects SQL comments~~ decided (where-only). Was: (`--`, `/*`) and `;` — via `query_event_log.where` a comment can strip the QUALIFY dedup and the LIMIT clamp (security LOW-3, CAT-220). Python's DuckDB-parser classifier accepts it today; changing that is a behaviour change → ask the owner.
- CAT-236 (filed 2026-10-18, high): fold `COMPUTE_MCP_URL` + pod-cycle check into `docs/mcp/CUTOVER.md` (CAT-233) and the CAT-234 pre-removal checklist.
- Revoke personal key `mcp-go-gate-a` (5c4d3464) at Gate D (CAT-235).
- ~~CAT-231: CI scan of the built app HTML for external origins and size ≤ 300 KB (CAT-230 review LOW-1)~~ done (`check-artifact.mjs` + CI rebuild diff).
- GitHub Actions is billing-blocked (see memory `ci-billing-blocked`): CI job steps are also run locally and the output recorded as evidence.
