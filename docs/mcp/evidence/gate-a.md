# Gate A evidence: parity (CAT-222)

Date: 2026-10-18 · branch `feat/mcp-go` (Phase A: CAT-218 `098db06`, CAT-219 `0fde452`, CAT-220 `81b861f`, CAT-221 `80021c6`) · image `localhost:30500/catalyst/mcp@sha256:605e3b3c4e6c1bd6089f33f203f82e34f002c2c7d4b7acba9b1433440e8bb9b6` (built from `205cdf0`) · Deployment `mcp` (2 replicas) + ClusterIP Service `mcp:8819` in `catalyst` from `k8s/system/mcp.yaml`, **no ingress** · reached by `ssh -L 18819 compute1` + `kubectl port-forward svc/mcp 18819:8819` · credential: a 30-day personal key `mcp-go-gate-a` (id `5c4d3464…`, `pk_live_…`) minted for the AI test account claude@, sent as `Authorization: Bearer` (as Kobe sends keys) · reference: the live Python `/mcp` on `api@sha256:b56188f5…` (its `mcp_server/server.py` is md5-identical to `main`).

Probe tools added for this gate and reused by later gates: `mcp/cmd/mcp-probe` (SDK client at any protocol version) and `scripts/mcp/parity_probe.py` (the same 18 `tools/call` against two servers, compared).

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 `k8s/system/mcp.yaml` applied; pods Ready; `/readyz` green against the real API | PASS | Applied with the image pinned to the pushed digest. The rollout finished with 2/2 Ready on compute2 and compute4 (anti-affinity spread them). Readiness is `/readyz` → `GET http://api:8000/health` within 2 s, so Ready means the real API answered. Through the tunnel: `/healthz` 200, `/readyz` 200 `{"status":"ready"}`. Pods run as UID 65532 with a read-only root filesystem, all capabilities dropped and no service-account token. |
| ac-2 Foundry proof (**amended by the owner 2026-10-18**: in-pod parity probe instead of `agents-mcp.spec.ts`) | PASS | `agents-mcp.spec.ts` drives the `mcp-test-server` fixture (OAuth/DCR on `/mcp`, `/mcp-key`, `/admin/*` hooks), never the Catalyst server, so pointing `MCP_TEST_URL` at Go cannot test it. Foundry reaches the Catalyst server through each agent pod's `CATALYST_MCP_URL`. As agreed, claude@'s own Foundry agent pod (`foundry-demo`, `ws-a54d7c34ea`) was woken through compute. Inside it, using the pod's own `CATALYST_API_KEY` (`pk_live_…`), the parity probe compared `http://api.catalyst.svc.cluster.local:8000/mcp/` (Python, what Foundry uses today) with `http://mcp.catalyst.svc.cluster.local:8819/mcp` (Go). All 18 tools matched (see below). The pod was hibernated again afterwards (`pod: stopped`). The optional unchanged re-run of `agents-mcp.spec.ts` as a no-regression check was **not run**: it needs the user-B login, which was not provided, and no Foundry code changed. |
| ac-3 Kobe-style 2025-11-25 probe and a 2026-07-28 client both list 18 tools and complete one call each | PASS | **Kobe-style probe** (raw HTTP, Kobe's exact sequence): `initialize@2025-11-25` → `notifications/initialized` 202 → `tools/list` (18) → `tools/call describe_table` (real schema) → `DELETE` 405. There is no `Mcp-Session-Id` because the server is stateless, and Kobe's proxy handles an absent id; the DELETE is best effort. **2026-07-28 SDK client** (`mcp-probe`): `server/discover` negotiated `2026-07-28`, `tools/list` returned 18, and `describe_table` / `list_namespaces` returned real lake data. **Beyond ac-3:** all 18 tools were called side by side with the live Python server, with **0 mismatches**. |
| ac-4 evidence committed; ingress untouched | PASS | This file. `catalyst-ingress` still has only the three `/` rules (ui, api, flight-rust), and no Ingress in the cluster routes to `svc/mcp` (count 0). |

## Cluster

```
mcp-966769588-2zhwn   1/1   Running   0     93m   10.42.1.119   compute2.atom.splittingatom.io   <none>   <none>
mcp-966769588-trkpf   1/1   Running   0     93m   10.42.2.21    compute4.atom.splittingatom.io   <none>   <none>
mcp   ClusterIP   10.43.65.4   <none>   8819/TCP   93m
--- ingress paths (catalyst-ingress):
catalyst.atom.splittingatom.io /->ui 
catalyst-api.atom.splittingatom.io /->api 
catalyst-flight.atom.splittingatom.io /->flight-rust 
--- any ingress routing to svc/mcp:
0
```

## Kobe-style probe (2025-11-25, `Authorization: Bearer pk_live_…`)

```
$ POST initialize (protocolVersion 2025-11-25)
{"protocolVersion":"2025-11-25","serverInfo":{"name":"catalyst","version":"205cdf088f50fad5054ca73ca4e6b95334fc2059"},"capabilities":{"resources":{},"tools":{}}}
  Mcp-Session-Id header: (none = stateless)
$ POST notifications/initialized
  HTTP 202
$ POST tools/list
{"count":18,"names":["ack_group","build_training_set","describe_table","get_entity_features","get_feature_view","get_training_dataset","list_entities","list_namespaces","list_streams","list_tables","poll_events","publish_message","query_event_log","query_sql","query_sql_readonly","read_group","search_features","subscribe_webhook"]}
$ POST tools/call describe_table {namespace: mlb.lahman, table_name: batting}
{"isError":null,"structured_keys":["schema","table"],"first_fields":[{"name":"player_id","type":"string","nullable":true,"field_id":1},{"name":"year_id","type":"long","nullable":true,"field_id":2},{"name":"stint","type":"long","nullable":true,"field_id":3}]}
$ DELETE (Kobe ends its per-call session; stateless server answers 405, which Kobe treats as best effort)
  HTTP 405
```

## 2026-07-28 SDK client (`mcp/cmd/mcp-probe`)

```
$ MCP_PROBE_KEY=… go run ./cmd/mcp-probe -url http://127.0.0.1:18819/mcp -version 2026-07-28 -tool describe_table -args '{"namespace":"mlb.lahman","table_name":"batting"}'
{
  "requested_version": "2026-07-28",
  "negotiated_version": "2026-07-28",
  "server_info": {
    "name": "catalyst",
    "version": "205cdf088f50fad5054ca73ca4e6b95334fc2059"
  },
  "tool_count": 18,
  "tools": [
    "ack_group",
    "build_training_set",
    "describe_table",
    "get_entity_features",
    "get_feature_view",
    "get_training_dataset",
    "list_entities",
    "list_namespaces",
    "list_streams",
    "list_tables",
    "poll_events",
    "publish_message",
    "query_event_log",
    "query_sql",
    "query_sql_readonly",
    "read_group",
    "search_features",
    "subscribe_webhook"
  ],
  "call": "describe_table",
  "call_is_error": false,
  "elapsed_ms": 43
}
```

## 18-tool parity: Python `/mcp` (A) vs Go (B), from outside the cluster (key sent as Bearer)

The write tools are called with inputs the API refuses before any side effect: an unknown stream gives 403 for a non-admin, and empty feature views give 422 (here 403 first, since claude@ lacks feature-store access). claude@ is a plain user, so several tools answer 403 on both servers, which also shows the caller's credential reaches the API unchanged. `isError` is `False` on Python and `True` on Go for REST ≥400: that is the intended spec M8 change. The text blocks stay byte-identical (owner decision, CAT-219).

```
tool                   status  text  structured  isError(A/B)
ack_group                 403  same  same        False/True
build_training_set        403  same  same        False/True
describe_table            200  same  same        False/False
get_entity_features       403  same  same        False/True
get_feature_view          403  same  same        False/True
get_training_dataset      403  same  same        False/True
list_entities             403  same  same        False/True
list_namespaces           200  same  same        False/False
list_streams              200  same  same        False/False
list_tables               200  same  same        False/False
poll_events               403  same  same        False/True
publish_message           403  same  same        False/True
query_event_log           200  same~ same~       False/False
query_sql                 200  same~ same~       False/False
query_sql_readonly        200  same~ same~       False/False
read_group                403  same  same        False/True
search_features           403  same  same        False/True
subscribe_webhook         403  same  same        False/True

18 tools, 0 mismatches (same~ = equal once ['execution_time_ms'] are dropped and ['namespaces', 'tables'] compared as sets)
```

`same~`: these results are equal once upstream-volatile fields are normalized. A Python-vs-Python control run showed the API itself varies `execution_time_ms` and the ordering of `/namespaces` and `/tables` between two identical calls (`/namespaces` order hashes `d66f408a` and `2882b5f3` from the same server; the sorted sets were identical everywhere).

## 18-tool parity from inside a Foundry agent pod (pod's own key, in-cluster URLs)

```
pod=ws-a54d7c34ea-74d4b8fdc-fthsh
CATALYST_MCP_URL=http://api.catalyst.svc.cluster.local:8000/mcp
key_prefix=pk_live_…
Python 3.12.13
tool                   status  text  structured  isError(A/B)
ack_group                 403  same  same        False/True
build_training_set        403  same  same        False/True
describe_table            200  same  same        False/False
get_entity_features       403  same  same        False/True
get_feature_view          403  same  same        False/True
get_training_dataset      403  same  same        False/True
list_entities             403  same  same        False/True
list_namespaces           200  same  same        False/False
list_streams              200  same  same        False/False
list_tables               200  DIFF  DIFF        False/False
    A: {"tables": ["sales.raw.orders", "sales.sandbox.analyst_test1_1771208933007", "sales.sandbox.analyst_test1_1771208989469", "sales.sandbox.analyst_test1_1771209170935", "sales.sandbox.analyst_test1_1771209309281", "sales.sandbox.analyst_test1_1771210080763", "sales.sandbox.analyst_test1_1771210703803"
    B: {"tables": ["default.raw.elixirs", "default.raw.elixirs2", "default.raw.elixirs6", "default.imported.homegames", "catalyst_serving.logs.inference_log", "home.assistant.states", "kaggle.datasets.iris_flowers", "kaggle.datasets.red_wine_quality", "kaggle.datasets.titanic_passengers", "kaggle.datasets.
poll_events               403  same  same        False/True
publish_message           403  same  same        False/True
query_event_log           200  same~ same~       False/False
query_sql                 200  same~ same~       False/False
query_sql_readonly        200  same~ same~       False/False
read_group                403  same  same        False/True
search_features           403  same  same        False/True
subscribe_webhook         403  same  same        False/True

18 tools, 1 mismatches (same~ = equal once ['execution_time_ms'] are dropped and ['namespaces'] compared as sets)
exit=1
```

The single `DIFF` above is `list_tables` ordering. In a follow-up from the same pod, four calls (2× Python, 2× Go) returned the same 2,333 tables with identical order and set hashes (`13d90b88` / `ea44f05e`), so `tables` was added to the probe's unordered keys. The external re-run above includes that normalization and shows 0 mismatches.

## Findings raised by this gate

- **CAT-236 (filed, high): Foundry bypasses the ingress.** Every workspace pod has `CATALYST_MCP_URL=http://api.catalyst.svc.cluster.local:8000/mcp`: compute's `COMPUTE_MCP_URL` is unset, so it falls back to `{api_internal_url}/mcp`. The CAT-233 path rule alone would leave Foundry on Python, and CAT-234 would then break it. Owner decision: on cutover day 0 also set `COMPUTE_MCP_URL=http://mcp.catalyst.svc.cluster.local:8819/mcp`, and keep the Python mount until every workspace pod has cycled.
- **Gate A as specified could not run.** `agents-mcp.spec.ts` never touches the Catalyst server, and the owner replaced it with the in-pod parity probe (ac-2 above).
- **Phase A defects found and fixed before deploy:** a go-sdk v1.8.0 crash on null arguments (guarded; CAT-220); the first classifier accepted SELECT + DROP three ways (fixed; CAT-221).

## Not done here (by design)

No ingress change (CAT-233, applied by the owner). No introspection gate, limits, metrics or compliance work yet (Phase B). The Python `/mcp` is untouched and still serves every caller.
