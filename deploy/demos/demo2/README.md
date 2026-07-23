# Demo 2 — PII Sentinel (spec 027664d7)

**Schema change → event → agent applies a masking policy** (lake-acting agent,
writes only its own namespace). Left running as a sustained load generator;
cumulative with Demo 1.

- **Generator** (`cronjob.yaml`, `*/10`): adds a uniquely-named PII-looking
  column `ssn_<epoch>` to `demo.pii_raw.customers` → fires **`column.added`** on
  **`events:schema`** (subject `demo.pii_raw.customers.ssn_<ts>`; `data` carries
  only `{data_type, nullable}` — the column name is the last dot-segment).
- **Reaction `PII-Sentinel-D2`** (`reaction.json`): armed on
  `events:schema`/`column.added`, `subject_glob demo.pii_raw.*`. Its headless
  agent detects the PII and **applies a masking policy**, writing ONLY to its own
  governance namespace `demo.pii_sentinel.masking_applied` (a lake write it owns)
  **and** attempting the platform Shield policy (`POST /data-policies`).
- **Guardrails (armed first):** dedupe by column (one agent per new column),
  `max_concurrency 2`, budget 3M tok / 180 min, `dead_man`.

## Known gap surfaced (WS c2685565)

The Shield `/data-policies` API is **JWT-only**; the proxy forwards only
`Authorization: Bearer`, so the agent's `X-API-Key` yields Shield 401 → 502. The
agent therefore records its masking decision to its own namespace (works) and
reports that it could **not** apply the platform Shield policy. The Demo-2
keep-best fix (mint a Shield JWT from the API-key principal) unlocks real policy
application; then the agent applies genuine Shield masking.

## Deploy / reproduce

```bash
# on compute1. SA key + admin JWT NOT in git.
export DEMO2_API_KEY="$(kubectl get secret demo2-generator-key -n catalyst -o jsonpath='{.data.API_KEY}' | base64 -d)"
export ADMIN_JWT="<admin bearer>"; export REACTION_API="https://foundry.atom.splittingatom.io/bff"
KUBECTL="sudo kubectl" ./apply.sh
```

The generator SA (`demo2-pii-sentinel`) has explicit `catalog`+`ingestion`+`query`+`shield` contributor.

## Health / teardown

```bash
kubectl get cronjob demo2-pii-generator -n catalyst
# masking decisions the agent recorded:
curl -s -X POST $API/query/sql -H "Authorization: Bearer $JWT" -d '{"sql":"SELECT * FROM demo.pii_sentinel.masking_applied ORDER BY correlation_id"}'
# teardown (end of soak only):
kubectl delete cronjob demo2-pii-generator -n catalyst; curl -X POST $REACTION_API/reactions/<rid>/disarm -H "Authorization: Bearer $JWT"
```
