# Gate B evidence: 2026-07-28 compliance (CAT-227)

Date: 2026-10-18 · All proofs run against the **deployed internal-only** `mcp` (Deployment `mcp`, 2 replicas, `localhost:30500/catalyst/mcp@sha256:9c89826b…`, git `8cfffdd`), reached by `kubectl port-forward svc/mcp`. Upstream: the live API (`api@sha256:11cf9c10…`, same git), with real `POST /auth/introspect`. Credential: the 30-day personal key `mcp-go-gate-a` (claude@), shown as `$KEY`. The ingress is untouched; the public `/mcp` is still the Python server.

Phase B tickets: CAT-223 (wire compliance, conformance in CI), CAT-224 (introspection gate), CAT-225 (cache hints and limits), CAT-226 (metrics, logs, tracing). Evidence: `cat-223.md` … `cat-226.md`.

| # | Proof | Result |
|---|---|---|
| 1 | Official conformance for 2026-07-28 and 2025-11-25 | **PASS**: 0 unexpected failures (table below) |
| 2 | Header mismatch → −32020 | **PASS**: `Mcp-Method` and `Mcp-Name` mismatches both −32020, HTTP 400 |
| 3 | anonymous → 401; two credentials → 400; valid key → 200 | **PASS** |
| 4 | Rate limit 429 reproduced | **PASS**: 60 concurrent requests → 51 × 200, 9 × 429 with `Retry-After: 1` |
| 5 | Same trace id in an API log line | **PASS**: one id in the mcp log and the API log |

## 1. Conformance against the deployed service

Same pinned CLI and check-level gate as CI (`scripts/mcp/conformance_gate.py`, baseline `mcp/conformance/expected-failures.yaml`). Requests went through `cmd/conformance-authproxy`, which adds `$KEY`, so introspection was real. The suite sends hundreds of requests from one key, so the deployed rate limit was raised **for this run only** (`kubectl set env MCP_RATE_LIMIT_RPS=1000 MCP_RATE_LIMIT_BURST=1000`) and removed straight after. The pod-template hash went back to the original `65c9d89964`, and proof 4 below ran on the defaults.

```
[2026-07-28] gated scenarios: 40 (required + enforce), 40 run; passing checks: 93; expected failures: 42
  result: PASS
[2025-11-25] gated scenarios: 33 (required + enforce), 33 run; passing checks: 42; expected failures: 29
  result: PASS
```

**On "100%"** (ac-2): every check the gate scores passes. The non-passing checks are all baselined, under the CAT-223 owner decision, in two categories with reasons:
- `fixture`: the check calls a reference-server test tool or resource that a product server doesn't register, and the gate verifies the failure message still says so.
- `design`: the check exercises a capability the spec deliberately leaves out (no prompts, completions, logging or subscriptions (M9); no MRTR (M8); no `x-mcp-header` tools (M5); stateless (M4)).

A literal 100% of all checks would need the fixture tools in a product server.

### 2026-07-28

Gated checks: **93 pass**; failures **0 unexpected**, 15 fixture-absent, 27 by design.

| Scenario | Gated | Checks passing | Non-passing checks (all baselined) |
|---|---|---|---|
| caching | required | 6/8 | design |
| completion-complete | required | 1/2 | design |
| dns-rebinding-protection | required | 2/2 | — |
| http-custom-header-server-validation | enforce | 1/6 | design |
| http-header-validation | enforce | 14/14 | — |
| input-required-result-basic-elicitation | required | 1/2 | design |
| input-required-result-basic-list-roots | required | 1/2 | design |
| input-required-result-basic-sampling | required | 1/2 | design |
| input-required-result-capability-check | required | 1/2 | design |
| input-required-result-ignore-extra-params | required | 1/2 | design |
| input-required-result-missing-input-response | required | 1/2 | design |
| input-required-result-multi-round | required | 1/2 | design |
| input-required-result-multiple-input-requests | required | 1/2 | design |
| input-required-result-non-tool-request | required | 1/2 | design |
| input-required-result-request-state | required | 1/2 | design |
| input-required-result-result-type | required | 1/2 | design |
| input-required-result-tampered-state | required | 1/2 | design |
| input-required-result-unsupported-methods | required | 2/2 | — |
| input-required-result-validate-input | required | 3/3 | — |
| json-schema-2020-12 | enforce | 1/2 | fixture |
| prompts-get-embedded-resource | required | 1/2 | design |
| prompts-get-simple | required | 1/2 | design |
| prompts-get-with-args | required | 1/2 | design |
| prompts-get-with-image | required | 1/2 | design |
| prompts-list | required | 1/2 | design |
| resources-list | required | 2/2 | — |
| resources-read-binary | required | 1/2 | fixture |
| resources-read-text | required | 1/2 | fixture |
| resources-templates-read | required | 1/2 | fixture |
| sep-2164-resource-not-found | required | 4/4 | — |
| server-sse-multiple-streams | required | 2/2 | — |
| server-stateless | required | 24/30 | design, fixture |
| tasks-capability-negotiation | info only | 1/5 | extension, not gated |
| tasks-dispatch-and-envelope | info only | 3/9 | extension, not gated |
| tasks-lifecycle | info only | 1/9 | extension, not gated |
| tasks-mrtr-composition | info only | 1/2 | extension, not gated |
| tasks-mrtr-input | info only | 1/4 | extension, not gated |
| tasks-request-headers | info only | 2/5 | extension, not gated |
| tasks-request-state-removal | info only | 1/2 | extension, not gated |
| tasks-required-task-error | info only | 1/2 | extension, not gated |
| tasks-status-notifications | info only | 0/1 | extension, not gated |
| tasks-wire-fields | info only | 1/4 | extension, not gated |
| tools-call-audio | required | 1/2 | fixture |
| tools-call-embedded-resource | required | 1/2 | fixture |
| tools-call-error | required | 1/2 | fixture |
| tools-call-image | required | 1/2 | fixture |
| tools-call-mixed-content | required | 1/2 | fixture |
| tools-call-simple-text | required | 1/2 | fixture |
| tools-call-with-progress | required | 1/2 | fixture |
| tools-list | required | 4/4 | — |

### 2025-11-25

Gated checks: **42 pass**; failures **0 unexpected**, 15 fixture-absent, 14 by design.

| Scenario | Gated | Checks passing | Non-passing checks (all baselined) |
|---|---|---|---|
| completion-complete | required | 1/2 | design |
| dns-rebinding-protection | required | 2/2 | — |
| elicitation-sep1034-defaults | required | 1/2 | fixture |
| elicitation-sep1330-enums | required | 1/2 | fixture |
| json-schema-2020-12 | enforce | 1/2 | fixture |
| logging-set-level | required | 1/2 | design |
| ping | required | 2/2 | — |
| prompts-get-embedded-resource | required | 1/2 | design |
| prompts-get-simple | required | 1/2 | design |
| prompts-get-with-args | required | 1/2 | design |
| prompts-get-with-image | required | 1/2 | design |
| prompts-list | required | 1/2 | design |
| resources-list | required | 2/2 | — |
| resources-read-binary | required | 1/2 | fixture |
| resources-read-text | required | 1/2 | fixture |
| resources-subscribe | required | 1/2 | design |
| resources-templates-read | required | 1/2 | fixture |
| resources-unsubscribe | required | 1/2 | design |
| server-initialize | required | 3/3 | — |
| server-session-lifecycle | enforce | 1/1 | — |
| server-sse-multiple-streams | required | 0/1 | design |
| server-sse-polling | enforce | 4/7 | design |
| tools-call-audio | required | 1/2 | fixture |
| tools-call-elicitation | required | 1/2 | fixture |
| tools-call-embedded-resource | required | 1/2 | fixture |
| tools-call-error | required | 1/2 | fixture |
| tools-call-image | required | 1/2 | fixture |
| tools-call-mixed-content | required | 1/2 | fixture |
| tools-call-sampling | required | 1/2 | fixture |
| tools-call-simple-text | required | 1/2 | fixture |
| tools-call-with-logging | required | 1/2 | design |
| tools-call-with-progress | required | 1/2 | fixture |
| tools-list | required | 3/3 | — |

## 2–4. curl proofs

```
## (2) header mismatch → -32020
$ curl … -H "Mcp-Method: tools/call" -H "X-API-Key: $KEY" -d <tools/list body>
{"jsonrpc":"2.0","id":1,"error":{"code":-32020,"message":"header mismatch: Mcp-Method header value 'tools/call' does not match body value 'tools/list'"}}
HTTP 400
$ curl … -H "Mcp-Method: tools/call" -H "Mcp-Name: query_sql" -d <tools/call list_streams body>
{"jsonrpc":"2.0","id":2,"error":{"code":-32020,"message":"header mismatch: Mcp-Name header value 'query_sql' does not match body value 'list_streams'"}}
HTTP 400

## (3) anonymous → 401, two credentials → 400, valid key → 200
$ curl … (no credential) -d <tools/list>
HTTP/1.1 401 Unauthorized
Www-Authenticate: Bearer realm="catalyst"
$ curl … -H "X-API-Key: $KEY" -H "Authorization: Bearer sk_live_some_other_key" -d <tools/list>
two credentials supplied
HTTP 400
$ curl … -H "Authorization: Bearer $KEY" -d <tools/list>
HTTP/1.1 200 OK
tools: 18, resultType: complete, ttlMs: 300000, cacheScope: public, serverInfo: catalyst
## (4) rate limit: 60 concurrent tools/list from one principal (default 10/s, burst 50; port-forward pins one pod)
  HTTP 200: 51
  HTTP 429: 9
  first 429 response headers:
    HTTP/1.1 429 Too Many Requests
    Retry-After: 1
```

The pod's own `/metrics` after these runs: `catalyst_mcp_http_rejections_total{code="429"} 9`, `{code="401"} 1`, `{code="400"} 3` (two −32020 header mismatches and one two-credential request).

## 5. One trace id from the request to the API

```
## (5) one trace id: synthetic traceparent (Kobe-run stand-in, allowed by the ticket) → mcp → API
$ curl … -H 'Mcp-Name: describe_table' -d '{…"tools/call" describe_table(mlb.lahman, batting), "_meta":{…,"traceparent":"00-9219237b8c8bcfd5b0cb9f339d65da87-bd341538600e42f7-01"}}'
{"isError":false,"table":"mlb.lahman.batting","fields":22}
$ kubectl logs -l app.kubernetes.io/name=mcp | grep 9219237b8c8bcfd5b0cb9f339d65da87
{"time":"2026-10-18T21:55:52.896295339Z","level":"INFO","msg":"mcp request","request_id":"eff5f04cd7c851d3","trace_id":"9219237b8c8bcfd5b0cb9f339d65da87","sub":"6d306325-7d24-4b53-ab92-da6020b64765","mcp_method":"tools/call","tool":"describe_table","duration_ms":441,"outcome":"ok","upstream_status":200}
$ kubectl logs deploy/api | grep 9219237b8c8bcfd5b0cb9f339d65da87
2026-10-18 21:55:52,896 INFO catalyst.trace: trace_id=9219237b8c8bcfd5b0cb9f339d65da87 method=GET path=/tables/mlb.lahman/batting/schema status=200
```

The ticket allows a synthetic `traceparent` in place of a Kobe run. Kobe's proxy is still registered against the public (Python) `/mcp` until cutover. The `_meta.traceparent` a Kobe run sends takes exactly this path: `observe.Middleware` continues it as a server span, the proxy injects W3C headers upstream, and `api/middleware/trace_log.py` logs the id.

## State after Gate B

- Deployed: `mcp@sha256:9c89826b` (2/2), `api`, `scheduler-worker` and `compute` at `@sha256:11cf9c10`. Prometheus scrapes both mcp pods (job `catalyst-mcp`). The ingress is unchanged.
- PR #143 carries Phases A and B.
- Open owner items: none blocking. CAT-236 (Foundry `COMPUTE_MCP_URL`) is folded into the cutover plan.
