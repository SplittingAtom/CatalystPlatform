# Demo 2 — PII Sentinel · Build & Verify

Generator `deploy/demos/demo2/` (CronJob `*/10` → adds `ssn_<ts>` column to
`demo.pii_raw.customers` → **`column.added` on events:schema**). Reaction
`PII-Sentinel-D2` (`6328d5ce…`) armed with guardrails; its headless agent
detects PII and applies masking.

## Success criteria — PASS (agent is lake-ACTING)

| criterion | result |
|-----------|--------|
| Each schema change fires `column.added` on events:schema | ✅ subject `demo.pii_raw.customers.ssn_<ts>` |
| Reaction spawns an agent per new column (dedupe by subject) | ✅ 1:1 |
| Agent detects PII + **applies masking, writing to its OWN namespace** | ✅ wrote to `demo.pii_sentinel.masking_applied`: `{column ssn_*, is_pii true, mask_function partial, correlation_id …}` — a real lake write it owns |
| Agent does NOT mutate the shared source table | ✅ only added a governance record to demo.pii_sentinel; demo.pii_raw data untouched |
| Attempts the platform Shield policy, honestly reports the outcome | ✅ `shield_policy_status=403/502` — the real gap (WS c2685565) surfaced, not hidden |

## Two real platform gaps found (flag, don't hide)

1. **WS 778cfc64 (FIXED):** headless opencode auto-denied tool use — the agent
   couldn't ACT. Fixed `opencode.json permission:{edit,bash,webfetch:allow}`
   (image rebuilt) + agents must use `/home/workspace` for temp files (opencode
   blocks external dirs like `/tmp`). This is the enabler for ALL acting agents.
2. **WS c2685565 (open, Demo-2 keep-best):** Shield `/data-policies` is JWT-only;
   an X-API-Key agent gets 403/502 → cannot create a REAL masking policy. Fix =
   proxy mints a short-lived Shield JWT from the validated API-key principal.
   Until then the agent records the decision to its own namespace (works) but
   can't push the platform policy.

## Delta (demo1+2) — pending
_(capture `event-metrics.sh demo1p2` + `run-backend.sh demo1p2` under both
generators; fill delta table demo1+2 column.)_
