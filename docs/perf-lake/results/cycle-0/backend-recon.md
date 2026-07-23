# Workstream A — Backend Load-Test Recon (cycle-0)

Branch: `perf/lake-cycle-0` · Date: 2026-07-23 · Read-only recon (code) + live authenticated probes.

- **API base:** `https://catalyst-api.atom.splittingatom.io`
- **Flight HTTP:** `https://catalyst-flight.atom.splittingatom.io` (health `GET /health` → `OK`, ~15ms)
- **auth_enabled:** `true` (CONFIRMED via `GET /config/v2/flags/auth_enabled`). Every non-public endpoint requires `Authorization: Bearer <JWT>`.
- **Login:** `POST /auth/login` `{"email","password"}` → `{"access_token": "<JWT>"}`. Token used for all probes below (`claude@splittingatom.com`, role `user`, not super_admin).

## Auth / rate-limit facts that shape the harness

- Auth is a global middleware; JWT in `Authorization: Bearer`. Public (no-auth) endpoints: `/health`, `/docs`, `/openapi.json`, `/redoc`, `/auth/status`, `/auth/login`, `/auth/refresh`, `/metrics`.
- **Per-user query rate limit (IMPORTANT):** `/query/sql`, `/query/sql/paginated`, `/query/sql/column-stats`, and `/export/arrow` call `_check_query_rate_limit` = **20 req/min, 200 req/hour PER USER** (sliding window, Valkey-backed). A single JWT will get **HTTP 429** above 20 req/min. To sustain load you MUST either (a) stay under 20 rpm on the query endpoints with one token, or (b) mint multiple tokens / service-account API keys so each VU has its own identity. GET data/table/catalog endpoints are NOT under this per-user query limiter (only the global middleware).
- Query thread pool: `QUERY_THREAD_POOL_SIZE` env, default **4** workers. Concurrency beyond ~4 in-flight heavy SQL queries will queue in-process — expect latency to rise, not errors. Keep heavy-SQL VUs modest.
- Result cap: `_get_max_result_rows()` rejects oversized results (400). Always use `LIMIT`.
- Non-admin users are DDL/DML-blocked (`_enforce_ddl_block`): only `SELECT` allowed. `claude` is non-admin → safe, read-only by construction.
- `MAX_QUERY_LENGTH` = 100_000 bytes.

## Endpoint table

| Endpoint | Method | Path | Body / params | Auth | Safe to load-test? | Confirmed 200? |
|---|---|---|---|---|---|---|
| SQL query | POST | `/query/sql` | `{"sql":"SELECT ... LIMIT n"}` | Bearer | YES (read-only SELECT; **rate-limited 20/min/user**) | YES |
| Paginated SQL | POST | `/query/sql/paginated` | `{"sql","limit","offset","sort_column","sort_direction"}` | Bearer | YES (rate-limited) | YES |
| Column stats | POST | `/query/sql/column-stats` | `{"sql","column"}` | Bearer | YES (rate-limited) | not probed (route present) |
| Table query (GET) | GET | `/query/{namespace}/{table}` | `?columns=&limit=` (1..10000) | Bearer | YES (read-only, NOT query-rate-limited) | YES |
| Row count | GET | `/query/{namespace}/{table}/count` | — | Bearer | AVOID — **shadowed** by greedy `{namespace:path}` route, returns 404. Use `SELECT COUNT(*)` via `/query/sql` instead | NO (404 — route bug) |
| List namespaces | GET | `/namespaces` | — | Bearer | YES (cheap ~95ms) | YES |
| List all tables | GET | `/tables` | — | Bearer | YES (single big list) | YES |
| Catalog tree | GET | `/tables/catalog/tree` | — | Bearer | CAUTION — can be slow on large catalog; low weight | not probed |
| Namespace tables | GET | `/tables/catalog/{cat}/{ns}` | — | Bearer | YES | YES |
| Table describe | GET | `/tables/catalog/{cat}/{ns}/{table}` | — | Bearer | YES | YES |
| Table schema | GET | `/tables/{namespace}/{table}/schema` | — | Bearer | YES | not probed |
| Data explore (GET) | GET | `/data/{cat}/{ns}/{table}` | `?columns=&filter=col:op:val&sort=&limit=&offset=&snapshot_id=&as_of=` | Bearer | YES (read-only) | YES |
| Data schema | GET | `/data/{cat}/{ns}/{table}/schema` | — | Bearer | YES | YES |
| Data stats | GET | `/data/{cat}/{ns}/{table}/stats` | — | Bearer | YES (may be heavier) | not probed |
| Iceberg config | GET | `/v1/config` | — | Bearer | YES | YES |
| Iceberg list ns | GET | `/v1/catalyst/namespaces` | — | Bearer | YES | YES |
| Iceberg list tables | GET | `/v1/catalyst/namespaces/{ns}/tables` | ns dotted, e.g. `mlb.lahman` | Bearer | YES | YES |
| Iceberg load table | GET | `/v1/catalyst/namespaces/{ns}/tables/{table}` | — (returns metadata + **S3 creds** in `config`) | Bearer | YES read-only, but returns secrets — do not log bodies | YES |
| Arrow export | GET | `/export/arrow` | `?type=table|view&identifier=cat.ns.name&limit=` | Bearer | YES read-only, but **rate-limited 20/min/user** + returns full result bytes; keep `limit` small & weight low | YES (100 rows → 21KB, ~475ms) |
| Query history list | GET | `/query-history?limit=` | filters + `page`,`limit`(≤200) | Bearer | SKIP — returned **500** on probe (repo error); mutates on POST anyway | NO (500) |
| Query history analytics | GET | `/query-history/analytics?days=` | — | Bearer | SKIP (same module unhealthy) | not ok |
| Views list | GET | `/views` | — | Bearer | SKIP — Views feature **disabled** (404 "Views feature is not enabled") | NO (404 by design) |
| **MUTATING — DO NOT hammer** | | | | | | |
| Record query history | POST | `/query-history` | body | Bearer | NO (writes) | — |
| Create table / CTAS | POST | `/tables`, `/query/ctas` | body | Bearer | NO (writes) | — |
| Create namespace | POST | `/namespaces` | body | Bearer | NO (writes) | — |
| Ingestion | POST | `/ingest/*` | body | Bearer | NO (writes; also `ingestion.py` schema-inference 500 known bug) | — |

## Confirmed tables / namespaces (queryable)

27 namespaces exist. **Best load-test target: `mlb.lahman.*`** (gold tier, adopted, 27 tables, warm & fast). `baseball.mlb.*` is an identical 27-table Lahman copy (silver tier) — good as a second target to spread cache.

Key facts:
- **Columns are snake_case** (`player_id`, `year_id`, `team_id`, `hr`, `rbi`, `g`, `ab`, …) — NOT `playerid`/`yearid`. Wrong casing → 500/400. Confirmed via `GET /data/mlb/lahman/batting/schema`.
- `mlb.lahman.batting`: full HR history through year 2025; `COUNT(*) WHERE year_id>=2010` = 24,276 rows → table is large enough to be a meaningful scan.
- Other populated namespaces: `nyc.taxi`, `test.imported.*` (full Lahman set), `sports.lahman_mlb`, `baseball.mlb_raw`, `baseball.mlbhistorical`.
- **AVOID `sales.raw.orders`** — known broken for keyed users (Shield policy references a missing column). Do not put it in the mix.
- Recommended tables for the mix: `mlb.lahman.batting`, `mlb.lahman.pitching`, `mlb.lahman.fielding`, `mlb.lahman.people`, `mlb.lahman.teams` (spreads DuckDB table-load cost).

## Representative working SQL (all CONFIRMED 200)

1. **Point lookup / filter** (~250ms cold):
   `SELECT player_id, year_id, hr, rbi FROM mlb.lahman.batting WHERE year_id = 2001 LIMIT 10`
2. **Filtered COUNT** (~200ms): use this instead of the broken `/count` route:
   `SELECT COUNT(*) AS n FROM mlb.lahman.batting WHERE year_id >= 2010`
3. **Group-by aggregation** (~250-300ms):
   `SELECT year_id, SUM(hr) AS hrs FROM mlb.lahman.batting GROUP BY year_id ORDER BY year_id DESC LIMIT 10`
4. **Full-scan aggregation (career leaders)** — heaviest, exercises whole table:
   `SELECT player_id, SUM(hr) AS career_hr FROM mlb.lahman.batting GROUP BY player_id ORDER BY career_hr DESC LIMIT 10`
5. **Warm point count** (~100-165ms warm): `SELECT COUNT(*) FROM mlb.lahman.batting`

Observed informal latencies (single client, warm): `/query/sql` COUNT 105-165ms; agg 250-300ms; GET table (limit 10) ~60ms; arrow export 100 rows ~475ms; namespace list ~95ms.

## Recommended k6 scenario (modest, shared-cluster-safe)

Two-token strategy to respect the 20 req/min/user query limiter while still driving load.

```
Setup: mint N JWTs (loop POST /auth/login, or N personal API keys) so query VUs
       don't share one rate-limit bucket. Reuse tokens across iterations.

Scenario "backend_read_mix":
  executor: constant-vus
  vus: 15
  duration: 60s
  (optional 10s ramp via ramping-vus 0->15)

Endpoint mix (weights) — split so per-token query rate stays < 20/min:
  40%  GET  /query/mlb.lahman/batting?limit=100          (NOT query-rate-limited)
  20%  GET  /data/mlb/lahman/batting?limit=100&offset=<rand>
  15%  GET  /tables/catalog/mlb/lahman/batting           (describe, cheap)
  10%  GET  /namespaces                                  (cheap catalog read)
  10%  POST /query/sql   { rotate queries #1..#4 above } (rate-limited: cap ~15/min/token)
   5%  GET  /v1/catalyst/namespaces/mlb.lahman/tables/batting (iceberg load)

Pacing: sleep(0.5-1.0s) between iterations so 15 VUs ≈ 15-30 rps aggregate.
Keep POST /query/sql to <=20/min PER TOKEN (429 guard) — with 3+ tokens and the
10% weight this stays safe.

Thresholds:
  http_req_failed: rate < 0.02   (allow small noise; 429 counts as fail signal)
  http_req_duration: p95 < 1500ms, p99 < 3000ms
  checks: rate > 0.98

DO NOT include in the mix: any POST/PUT/DELETE mutators, /ingest/*, /query-history
(500), /views (disabled), /export/arrow at high weight (rate-limited + heavy bytes),
sales.raw.orders (Shield-broken), /tables/catalog/tree (slow).
```

Rationale for 15 VUs / 60s: query thread pool default = 4 workers, so keep concurrent
heavy SQL low; the bulk of the mix is cheap GET reads that don't touch the query
limiter, giving useful throughput data without risking the shared cluster or tripping
429s. Scale up only after a clean baseline at this level.
