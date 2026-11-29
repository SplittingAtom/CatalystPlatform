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

---

# Final waves (2026-11-29) — gate report

Owner decisions (2026-11-29): CAT-253 → enforce after the full 24h audit; orders policy →
deny-all; all four follow-ups in scope; gate3 jobs deleted; foundry-mcp 8 MiB limit applied;
Views turned on; api NetworkPolicy ships with Foundry workloads allowed; claude@ gets scheduler
contributor; push + PR (owner merges); one approval gate before live/MinIO.

## Already applied live (no gate, owner-approved)
- `row-filter-region` filter → `false`: non-admins get 0 rows from sales.*.orders (no error) on both engines.
- gate3-ledger, gate3-watermark, gate3-hawin job definitions deleted.
- Flag `views_enabled` created (it never existed) and enabled; GET/POST /views verified as claude@.
- foundry-mcp `MCP_MAX_REQUEST_BODY_BYTES=8388608`.
- Group "AI Test Automation" (claude@, scheduler:contributor) — inert until CAT-284 deploys.

## Code (branch head after merges of fix/sec-{i,j,k,l,m,n,o}-*)
| Ticket | Change |
|---|---|
| CAT-284 | Every /scheduler route needs scheduler reader/contributor/admin; contributors mutate only their own jobs; python-script, internal-job-type and ownerless-job checks on every mutation; /ingest/schedule* and fusion compaction setup go through the same checked create; source-API `headers` stored in the encrypted envelope and masked in responses; other users' execution output/logs/errors hidden |
| CAT-285 | NetworkPolicy `api`: only Traefik, Prometheus, platform services, demo CronJobs and Foundry workload namespaces (component=workspace AND managed-by=catalyst-compute); blocks Kobe and every other namespace |
| CAT-285/M1 | NetworkPolicy `valkey`: only the catalyst services that use it (live client list) |
| CAT-286 | rust-flight per-principal limit counted in Valkey (DB 2, `flightqrl:`), atomic Lua sliding window; 50 ms timeout → per-replica fallback + `flight_query_rate_fallback_total` |
| CAT-287 | Iceberg REST STS credentials scoped to the table prefix behind `ICEBERG_STS_ENABLED` (default OFF = unchanged); always-on location rules: no warehouse-root or overlapping table locations, no `set-location` / out-of-location `write.*.path`, register checks the declared location; static-key exemption keyed on service-account id |

## Evidence
- Unit: Python 4680, conformance 37, Rust 209 (+1 ignored Valkey integration), Go ok.
- Reviews: REVIEW-wave4 (0 critical, 2 high, 5 medium, 8 low) → all fixed; REVIEW-wave5 verified every
  fix, no new high/critical; its new ownerless-job finding fixed (7da72b8); remaining lows below.
- Canary (live auth + data, no Service): scheduler/ingest/Iceberg/views/logs 12/12 via in-pod TestClient
  (no second cron poller); flight limit shared across 2 replicas (3 allowed, then 429 on both pods);
  Valkey unreachable → queries keep working (~19 ms) on per-replica limits; masks still hold.
- Live tables: 284 Iceberg tables all satisfy the new location rules (read-only check).
- STS probe: MinIO STS answers, but the bucket keys cannot sign AssumeRole → needs the dedicated user (runbook).

## Behaviour changes
- Scheduler: only super admins, scheduler-role holders and claude@ (group) keep access; every Viewer loses
  it (the UI already hides the tab). Contributors cannot touch others' jobs; readers no longer see others'
  execution logs/output. Fusion compaction setup needs scheduler contributor.
- Flight: 20/min, 200/h per user is now real across the 3 replicas (was ~3x).
- Pods outside the allow-lists can no longer reach api:8000 or Valkey.
- Iceberg REST: creating/registering a table at the warehouse root or overlapping another table, and
  `set-location` commits, return 400 (re-using a renamed table's name at its old path too).
- With STS switched on later: external callers get 15–60 min table-scoped keys; appends get write
  creds on loadTable for catalog:write holders; flight-rust-catalog keeps static keys (phase 2).

## Deploy runbook (after approval)
1. Build api + flight-rust from the branch head; record rollback digests (current live: api `c75f13c1`,
   flight-rust `4bf33733`).
2. Roll api image: duckdb-query, api, scheduler-worker, compute together (worker must read header envelopes).
3. Apply `k8s/data/flight-rust.yaml` with the digest (adds VALKEY_URL).
4. Apply `k8s/data/valkey-networkpolicy.yaml`, then `k8s/system/api-networkpolicy.yaml`; run
   `scripts/verify-api-netpol.sh`; watch api/valkey client errors for 15 min.
5. Verify: in-pod scheduler canary, flight limit at 20/min across replicas, DuckDB suite, MCP/Iceberg/BFF smoke.
6. STS stays OFF. Enabling = owner runs docs/security-wave/sts-runbook.md on MinIO, creates
   `catalyst-sts-minio`, then flip `ICEBERG_STS_ENABLED` (separate approval).
Rollback: `kubectl set image` to the recorded digests; `kubectl delete networkpolicy api valkey -n catalyst`.

## Follow-ups (not in this wave)
- Enable STS (MinIO setup) and phase 2 for flight-rust-catalog; rotate the static bucket key after.
- Point Foundry runtimes at a Traefik-fronted api host, then drop the workload rule from the api policy.
- Valkey auth/ACL (7.2 has only the passwordless default user); RBAC on namespace labels.
- REVIEW-wave5 lows: job errors on the events:scheduler stream; client-supplied pre-encrypted header
  values accepted; one unreadable catalog row would fail every REST create; commits may reference data
  files outside the table location.

## Deployment record — final waves (2026-11-29)
Owner decision: "approve the deployment" (2026-11-29). Built from 9df4699.

| Deployment | New digest | Rollback digest |
|---|---|---|
| api, compute, scheduler-worker, duckdb-query | api `1637bbaa` | api `c75f13c1` |
| flight-rust (manifest applied: + `VALKEY_URL`) | `ae30c21d` | `4bf33733` |

Order used: api image `set image` on duckdb-query, api, scheduler-worker, compute (together) →
`k8s/data/flight-rust.yaml` with the digest pinned → `valkey-networkpolicy.yaml` →
`api-networkpolicy.yaml` → `scripts/verify-api-netpol.sh`. STS stays OFF
(`ICEBERG_STS_ENABLED` defaults false; `catalyst-sts-minio` not created).

Live verification:
- Scheduler/ingest/Iceberg/Views/Logs over HTTP against catalyst-api: 12/12 (claude@ cannot
  pause/update/delete another user's job; other users' executions without logs/output;
  /ingest/schedule* need ingestion access; loadTable unchanged with STS off).
- Flight: 4 queries 200, no token 401; limiter windows written to Valkey DB 2
  (`flightqrl:{<user>}:m|h:*`); `flight_query_rate_fallback_total` 0. Lake-read mode still Audit.
- NetworkPolicies: verify script 18/18 PASS (allowed callers OK, unlabelled / foreign-namespace /
  label-spoof / component-only namespaces BLOCKED, Foundry workload namespace OK, Valkey allows
  flight-rust and blocks unlabelled pods and workloads). Real callers re-checked: workspaces-bff,
  workspaces-app, flight-rust, terminal and a live Foundry workload reach api:8000; compute and
  serving are (correctly) denied — neither calls the api. Live Valkey clients after the policy:
  api, compute, flight-rust, serving, catalyst-serving-router.
- DuckDB suite 31/32: the one FAIL (CAT-95 "broken row-filter policy → POLICY_ERROR") is expected —
  the orders policy it relied on was rewritten to deny-all on 2026-11-29, so it now returns 0 rows.
- MCP tools/list, query_sql_readonly, file reads refused; Iceberg namespaces + loadTable 200;
  BFF 200 with JWT / 401 without. No error lines in any rolled service except the suite's
  deliberate refusals; all pods Ready.

Fix made during deploy: `scripts/verify-api-netpol.sh` probes retry for 25 s. k3s's policy
controller only admits a new pod a few seconds after start, and it rejects denied traffic
(connection refused) rather than dropping it, so the first run reported every probe as ERR.

## CAT-253 switched to enforce (2026-11-29 ~23:35Z)
Owner decision: enforce after the full 24h audit if nothing would have been denied.

Audit result (24h): flight `sum(increase(flight_lake_read_gbac_would_deny_total[24h]))` = 0 (3 series);
DuckDB `catalyst_lake_read_gbac_would_deny_total` never created in 25h (it is created on the first
would-deny; api and duckdb-query are scraped); "Lake read would be denied" log lines = 0 on the
pre-deploy api pod (24h) and on every current api/duckdb-query/scheduler-worker pod.

Switch: no `LAKE_READ_GBAC` / `LAKE_READ_GBAC_DEFAULT` pins on api, duckdb-query, scheduler-worker or
compute (incl. catalyst-compute-config) → flag `query_engine_gbac_enforced` enabled (PUT, admin) →
`kubectl set env deploy/flight-rust FLIGHT_LAKE_READ_GBAC=enforce` (all 3 pods log mode Enforce);
`k8s/data/flight-rust.yaml` now carries `FLIGHT_LAKE_READ_GBAC=enforce`.

Verification: claude@ (Viewer, query:reader) and admin both get 200 / 128598 rows from
mlb.lahman.batting on DuckDB, DataFusion and direct flight; flight without a token 401; no errors
or denials in api/duckdb-query/flight-rust logs after the switch.
Rollback: disable the flag and `kubectl set env deploy/flight-rust FLIGHT_LAKE_READ_GBAC=audit`.
