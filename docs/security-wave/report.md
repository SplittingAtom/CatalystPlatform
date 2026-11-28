# Security + bug wave (2026-11-28) — gate report

Branch `fix/security-bugs` (worktree `../CatalystPlatform-sec`), based on
`feat/query-scale-out` @ d2ee9f3. **Deployed live 2026-11-28 (~23:35–00:00Z)
from 4b0912b** after owner approval ("approve with defaults"). Not pushed.
Five implementation waves, three independent security reviews (REVIEW-wave1..3),
and canary E2E against live data (canary pods with no Service/ingress).

## Tickets

| Ticket | What changed |
|---|---|
| CAT-215 (critical) | Every caller-SQL DuckDB connection: `enable_external_access=false` + `lock_configuration`, one statement per request, statement-type DDL block, settings/introspection functions refused |
| CAT-274 (high, new) | Per-connection private spill dir (the lockdown left the shared spill dir readable) — query, staging, feature builder |
| CAT-216 (high) | Shield masks/row filters applied at table registration on DuckDB; raw relation unreachable |
| CAT-275 (high, new) | Same enforcement on views data + schema inference, Feature Store preview/build/download/entity context, scheduler SQL jobs (as owner), view splicing restricted to accessible views |
| CAT-283 (critical, new, live) | DataFusion masks by result column name: `SELECT email AS x` returned raw values on live flight — fixed at registration (wave 5) |
| CAT-253 (high) | `query:reader` required for lake reads on both engines + Iceberg REST credential vending; flag `query_engine_gbac_enforced` (DuckDB) / env `FLIGHT_LAKE_READ_GBAC` (flight); audit by default |
| CAT-279 (critical, new) | Python script jobs (`exec` with full builtins) restricted to super admins at routes, executor and reactor dispatch |
| CAT-95 | Policy column refs validated on create/update; `GET /data-policies/health`; `POLICY_ERROR` code |
| CAT-94 / CAT-97 | Error envelope `{detail, error_code}`; structured 504 TIMEOUT; long-query docs |
| CAT-96 / CAT-98 | count route hardened + Shield; schema endpoint returns columns |
| CAT-202 | JWT `aud` present-but-wrong (or empty) rejected — api, workspaces BFF, rust |
| CAT-203 | Email linking only for verified emails; empty email rejected |
| CAT-204 / CAT-276 | XFF trusted only with Traefik-attested `X-Catalyst-Edge` secret; flight/mcp forward the resolved IP |
| CAT-205 | Flight denies when Shield is on and no identity; `user_metadata.is_super_admin` no longer trusted |
| CAT-213 | `events:auth` needs user_management:contributor; webhooks re-authorized at delivery |
| CAT-244 | Service-account delete audit ordering (FK) |
| CAT-254 | Iceberg OAuth tokens resolve to the service account; invalid after key rotation |
| CAT-256 | Flight per-principal rate limit (same limits), HMAC admission header from the api |
| CAT-277 | Hash-mask salt from Secret; hash masks fail closed on the public default salt |
| CAT-278 | Policy staging connection sandboxed/closed; fixed policy error text; missing-from-Shield = denied |
| CAT-280 | `/logs` requires logs:reader |
| CAT-281 | Reactors super-admin only, token-authenticated callbacks, no endpoint takeover |
| CAT-282 | `/tmp` removed from ingestion allowed paths; spill dir always rejected |
| CAT-81 (interim) | Iceberg REST vends S3 keys only to callers passing the gate with no Shield restriction on the table |
| CAT-236, CAT-149 | Already done live (verified) — close |

## Evidence
- Unit: Python 4442, Rust 194, Go shield+mcp ok, UI 178, workspaces 120.
- Canary E2E (live data, test pods): DuckDB 32/32, CAT-253 enforce 4/4 (DuckDB) + 4/4 (flight), flight limiter/401, CAT-283 masks hold under alias/upper/subquery/comma join/GROUP BY/UNION/concat and no raw-value filter oracle.
- Flight latency (25 sequential, canary vs live): light query p50 33 vs 32 ms; masked query p50 8 vs 7 ms — no regression from per-query policy views.
- Pre-existing, unchanged (same on live): flight rejects CTE references (`Tables must be referenced as catalog.namespace.table`); `mask-pii-email` masks a `phone` column that `gate0.demo.customers` lacks, so selecting `phone` 500s.

## Behaviour changes users will notice
- No query can read files/URLs (admins and scheduler included); non-admins: SELECT/EXPLAIN only; one statement per request.
- Error bodies gain `error_code`; `detail` carries the cleaned root cause.
- Views, Feature Store, scheduler SQL jobs now apply Shield; group views only for members; POST /views works again (broken since 811d23a).
- `/logs`: only super admins + users whose effective permissions include logs:reader (Data Engineer, Data Shepherd roles; the "Log Auditors" group already has a logs:reader override, so its member keeps access). Viewer-only users lose the Logs tab.
- Iceberg OAuth tokens minted before deploy are refused (clients re-auth).
- Scheduled ingestion jobs reading `/tmp` fail: `gate3-ledger` and `gate3-watermark` (enabled ingestion-plan test jobs).
- DuckDB memory per database lowered (api 512MB, workers 768MB) to fit the staging database.

## Owner decisions (defaults in brackets)
1. Approve deploy. [—]
2. CAT-253 enforcement: flip `query_engine_gbac_enforced` + `FLIGHT_LAKE_READ_GBAC=enforce` now, or stay in audit and watch the would-deny counters first. Only `claude@` lacks query:reader — give it Viewer? [audit for 24h; give claude@ Viewer]
3. `sales.raw.orders` policy `row-filter-region` references a missing column (keyed queries fail closed with POLICY_ERROR). Disabling it widens access to all rows. [leave as is; owner rewrites it]
4. Hash-mask salt: creating `catalyst-masking-salt` changes every hashed masked value (joins on old hashes break). Without it hash masks now fail closed. [create it]
5. Log Auditors group: grant a `logs:reader` override? [yes]
6. `gate3-ledger` / `gate3-watermark`: pause, or move their inputs out of /tmp. [pause]
7. Follow-ups filed, not done: CAT-81 STS-scoped credentials; general scheduler module GBAC; NetworkPolicy on api:8000; flight limiter shared across replicas (Valkey).

## Deploy runbook (after approval)
1. On compute1: `scripts/ops/apply-edge-secret.sh` with `WITH_MASKING_SALT=1` (edge secret + Traefik Middleware + salt); create `catalyst-query-admission` (`openssl rand -hex 32`).
2. Build + push images from the branch head: api (also scheduler-worker, compute, duckdb-query), flight-rust (context `rust-flight/`), mcp, workspaces BFF. Record rollback digests first.
3. Apply manifests with digests substituted (never `:latest`): duckdb-query, api, scheduler-worker, compute (`set image`), flight-rust, mcp, foundry-mcp env; then `k8s/ingress/catalyst-ingress.yaml` + `foundry-mcp.yaml` (Middleware must exist first).
4. Ensure flag `query_engine_gbac_enforced` exists and is disabled (created 2026-11-28, disabled).
5. Verify: rerun the canary suites against the live services; UI smoke (login, Query, Views, Logs as admin), MCP tools/list + query, Iceberg REST load for flight-rust-catalog, login rate limit per real client IP.
6. Delete canary deployments `duckdb-query-secwave`, `flight-rust-secwave`.
Rollback: `kubectl set image` back to the recorded digests; Ingress without the middleware annotation.

## Deployment record (2026-11-28)
Owner decision: "approve with defaults".

| Deployment | New digest | Rollback digest |
|---|---|---|
| api, compute, scheduler-worker, duckdb-query | api `c75f13c1` | api `9233b954` |
| flight-rust | `4bf33733` | `51961397` |
| mcp | `e3d0c471` | `1027df19` |
| foundry-mcp | `29ed9b89` | `357eda59` |
| workspaces-bff | `eb594742` | `eefb51bb` |

Order used: secrets + Middleware (`apply-edge-secret.sh`, `WITH_MASKING_SALT=1`;
`catalyst-query-admission` created) → Ingress/IngressRoute with the middleware
(before the services, so XFF attestation was live when pods started) → api image
(manifests for duckdb-query, api, scheduler-worker; `set image` for compute) →
flight-rust manifest → mcp manifest → foundry-mcp (patch: image + EDGE_PROXY_SECRET
only; the manifest's unapplied MCP_MAX_REQUEST_BODY_BYTES=8MiB left out) →
workspaces-bff (`set image`). `/health/build` reports git_sha 4b0912b.

Decisions applied: CAT-253 stays in audit (flag `query_engine_gbac_enforced` off,
flight env audit); claude@ given Viewer; `row-filter-region` left as is; masking
salt created (hashed mask values changed); Log Auditors needed no change (override
already present, member resolves logs:reader); `gate3-ledger` and `gate3-watermark`
paused. Canary deployments deleted.

Live verification: DuckDB suite 32/32 against catalyst-api; flight 401 without
credentials, masks hold with and without alias (CAT-283); MCP tools/list (api 28,
foundry 30), query_sql_readonly works and refuses file reads; Iceberg REST list +
loadTable 200; BFF JWT 200 / no token 401; no error lines in any rolled service
for 15 min; all pods Ready. Not re-tested on live: the flight limiter at the real
20/min limit (verified on the canary), CAT-253 enforce mode (audit by decision).
Note: GET /views is 404 because `views_enabled` is off on live (pre-existing).

Next: after ~24h of audit, check the would-deny counters, then flip
`query_engine_gbac_enforced` + `FLIGHT_LAKE_READ_GBAC=enforce`.
