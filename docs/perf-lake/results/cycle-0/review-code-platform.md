# Workstream D — Code + Platform Review (Cycle 0)

Branch: `perf/lake-cycle-0` · Scope: query, catalog/table, ingestion, engine/repositories, platform (k8s/Docker/rust-flight), security. READ-ONLY review — no code modified.

Focus: performance-relevant and correctness-critical findings for the perf optimization run. Every finding cites a real `file:line`.

> NOTE: `auth_enabled` is disabled by default (per CLAUDE.md). Authz findings below become live when the flag is on; the Shield data-policy (masking/row-filter) bypasses are exploitable whenever `data_policies` is enabled regardless of `auth_enabled`.

---

## Critical

### C1. SSRF via DNS-name bypass in API/server ingestion
`api/routes/ingestion.py:761,818,1188` → validator `core/scheduler/executors.py:70-106`.
`validate_source_url` only blocks URLs whose hostname is a **literal** internal IP. A hostname (`evil.com`) that resolves to `127.0.0.1` / `169.254.169.254` (cloud metadata) passes, then httpx connects to the resolved internal address (TOCTOU). Full SSRF of internal services / metadata.
**Fix:** resolve the hostname, validate every returned A/AAAA record against `BLOCKED_NETWORKS`, and connect to the validated IP (pinned-IP transport) to close the TOCTOU.

---

## High

### H1. `/data/*` exploration endpoints bypass Shield data policies (masking + row filters)
`api/routes/data.py` (all handlers: `:137, :302, :429, :457`) — grep confirms only `query.py` and `arrow_export.py` call `_check_data_policies*`/`apply_masking`/`apply_row_filters`.
A user with `catalog` READER access reads **raw, unmasked** data and bypasses row-level filters through `/data/{catalog}/{ns}/{table}` (GET/POST), `/schema`, and `/stats` — the exact policies `/query` enforces.
**Fix:** apply `_check_table_policies_with_masking` + `apply_masking` in all `data.py` handlers, mirroring `query.py`.

### H2. Blocking policy + catalog + Shield I/O runs on the async event loop (query handlers)
`api/routes/query.py:513, 674, 750, 851, 1173` call `_check_data_policies_with_masking(...)` **synchronously** inside `async def` handlers. That function does `catalog.list_namespaces()` + `catalog.list_tables()` (DB round-trips, `core/query.py:224-226`) **and** a blocking Shield HTTP call (`client.evaluate_with_masking`). This stalls the whole event loop before the query is even dispatched to the thread pool.
**Fix:** run the policy check inside the executor (or `await asyncio.to_thread(...)`), and use an async Shield client.

### H3. `get_table()` has no metadata cache — per-query S3/catalog metadata reload
`core/catalog.py:696-724`. Every `get_table` does `get_namespace_properties` + `resolve_bucket_for_tier` + `target_catalog.load_table()` (reads table metadata JSON from S3/PG) with **no caching**. `_setup_duckdb_with_tables` (`core/query.py:735`) calls it per referenced table on every query; the COUNT(*) fast path and policy check add more. Redundant catalog round-trips dominate small-query latency.
**Fix:** cache loaded `Table` objects with a short TTL keyed by identifier; invalidate on write (create/drop/append already call `_cache_invalidate`).

### H4. `/data/*` and `/data/*/stats|schema` materialize the ENTIRE table into memory
`api/routes/data.py:212-214, 360-362, 438, 471`. `iceberg_table.scan().to_arrow()` loads the full table, then filters/sorts/paginates in-memory with PyArrow to return ~1000 rows. No predicate/limit pushdown. `get_data_schema` (`:438`) materializes the whole table just to read a schema; `/stats` → `core/query.py:1258` does the same.
**Fix:** push filters+limit into the Iceberg scan (`row_filter`, `selected_fields`, `limit`); for schema use `iceberg_table.schema()`; for stats scan only needed columns.

### H5. `count_rows` materializes the whole table to count
`core/query.py:1238` (`scan.to_arrow().num_rows`), used by `GET /query/{ns}/{table}/count` (`api/routes/query.py:975`). A metadata-only count helper already exists (`_try_count_star_fast_path`, `scan.count()`) but is not used here.
**Fix:** use `table.scan(row_filter=...).count()` (manifest stats) instead of materializing.

### H6. DuckDB table loading double-materializes into native storage
`core/query.py:799-807`. For each referenced table: `scan.to_arrow()` (full copy in RAM) → `con.register(temp)` → `CREATE TABLE AS SELECT * FROM temp` (second full copy into DuckDB) → `DROP VIEW`. Peak memory ≈ 2× table size; also no reuse across queries (fresh `duckdb.connect()` per query at `:684`).
**Fix:** query directly against the registered Arrow view (skip `CREATE TABLE AS SELECT`), and/or cache the Arrow table alongside H3.

### H7. `_get_available_views()` + `_get_fusion_identifiers()` run a fresh DB query per query
`core/query.py:677→444` and `:712→461`. Each query constructs a new repository object and issues a JOIN/list query against the catalog DB on every execution — pure per-request overhead even when no views/fusion tables are referenced.
**Fix:** cache view SQL + fusion identifiers with short TTL; skip entirely when the SQL has no 3-part identifiers.

### H8. `logger` undefined in ingestion routes → NameError masks real errors
`api/routes/ingestion.py:342,352,380,390,418,428` — no `import logging`/`logger =`. In the failure `except` paths, `logger.warning(...)` raises `NameError`, replacing the original ingestion exception.
**Fix:** add module-level `logger = logging.getLogger(__name__)`.

### H9. Uploads + external API responses fully buffered in RAM, no size cap
`api/routes/ingestion.py:287,330,369,407,477,613,728` (`await file.read()`) and `:769,829,1194` (`response.json()`). Multi-GB upload/response OOMs the pod; PyArrow/Polars then parse a second full copy.
**Fix:** enforce max Content-Length; stream to a size-capped temp file; reject oversized external responses.

### H10. Blocking sync I/O in async ingestion handlers
`api/routes/ingestion.py:332,370,408,480-505,616-694,885-886,1086` + `core/ingestion.py:81-83,117,144,166`; sync `httpx.Client` at `:1190-1192`. PyArrow `read_csv/read_json/read_table` (CPU) and Iceberg `append/overwrite` (blocking S3 writes) run inline in `async def`, stalling all requests for the ingest duration.
**Fix:** wrap heavy calls in `run_in_threadpool`/`asyncio.to_thread`; use `httpx.AsyncClient` in async paths.

### H11. Mutating ingestion endpoints have no authorization
`api/routes/ingestion.py:317,357,395,433,533,810,996` — no authz dependency; `bulk/merge` (`:664`) can drop tables, and server-side-source endpoints read local files + drive SSRF. Open when the global auth flag is off.
**Fix:** gate mutating + server-side-source endpoints behind an explicit permission check.

---

## Medium

### M1. Shield policy check fails **open**
`api/routes/query.py:267-270, 328-330` — any Shield exception returns `[], []` and allows the query (documented). A Shield outage/DoS silently disables masking + row filtering platform-wide.
**Fix:** make fail-closed configurable (default closed for masking/row-filter directives); at minimum alert on fail-open.

### M2. `query_sql_paginated` runs the user query up to 3×
`core/query.py:943, 950, 968` — COUNT(*) wrap, schema probe, then the page. Cheap once tables are in DuckDB but still executes the full query plan 2-3 times.
**Fix:** derive schema from `result.schema` after the page fetch; use a windowed count or accept approximate totals for large results.

### M3. Schema-inference 500 on mixed-type API ingest (known ticket 9034af05)
`api/routes/ingestion.py:1221` (`pl.DataFrame(flattened)`) — unlike route handlers at `:791/:851` there's no 400 guard, so heterogeneous records surface as a raw 500.
**Fix:** wrap conversion, raise 400 with a clear message.

### M4. N+1 job fetch when filtering schedules
`api/routes/ingestion.py:1359-1361` — `repo.get_job(...)` once per summary to read config fields.
**Fix:** filter on `source_type`/`target_table` in the repo/SQL layer.

### M5. `bulk/merge` holds the entire multi-file dataset in RAM
`api/routes/ingestion.py:605-638` — reads every file fully, appends all Arrow tables, then `pa.concat_tables`.
**Fix:** stream/append per file or batch-write.

### M6. DuckDB per-connection memory budget can oversubscribe the pod
`config/settings.py:266` (`DUCKDB_MEMORY_LIMIT=4GB` per connection) × `QUERY_THREAD_POOL_SIZE=4` (`:304`) × `--workers 2` (`Dockerfile:57`) = up to ~32 GB of DuckDB memory admission if the pod ever runs that many concurrent queries.
**Fix:** size `DUCKDB_MEMORY_LIMIT` against the pod memory limit ÷ (workers × thread pool); verify pod limits (see platform section).

### M7. Silent swallow of per-file read errors (data loss)
`api/routes/ingestion.py:1163-1166` — `_read_directory_to_polars` bare `except: continue` drops unreadable files silently (violates coding-style "never silently swallow").
**Fix:** log file path + error before continuing.

### M8. Unbounded `mode` string → silent wrong write semantics
`api/routes/ingestion.py:323,362,400` + `core/ingestion.py:80-83` — any value other than `"overwrite"` falls through to `append`; a typo like `"replace"` appends instead of overwriting.
**Fix:** type as `Literal["append","overwrite"]`.

---

## Low

### L1. Duplicate time-travel validation block
`api/routes/data.py:163-167` and `:174-178` — the same "both snapshot_id and as_of" check appears twice in `explore_data_get`. Dead/redundant.

### L2. Unused import / index errors in ingestion
`api/routes/ingestion.py:5` (`import os` unused); `:474,725` (`table_name[0]` IndexError on filenames like `.csv`).

### L3. Unsynchronized lazy global singletons
`api/routes/query.py:168-173, 148-157` (`_catalog`, `_query_executor`), `data.py:19-24`, `ingestion.py:67-75,1229-1252`. Concurrent first requests can each construct a `Catalog`. Init at startup or guard with a lock.

### L4. DDL block only inspects the first token
`api/routes/query.py:52` — `_enforce_ddl_block` checks `sql.split()[0]`. Writes only hit in-memory DuckDB (no Iceberg persistence) so impact is low, but `EXPLAIN ANALYZE` and CTE-prefixed statements slip past.

### L5. Oversized files (> 800-line coding-style cap)
`core/catalog.py` (2009), `api/routes/ingestion.py` (1483), `core/query.py` (1307), `api/routes/iceberg_rest.py` (1250), `api/routes/query.py` (1211), `api/routes/tables.py` (990). Split by concern.

---

---

## Catalog / Table path

### Critical
- **CAT-C1. Per-request audit context on the shared `Catalog` singleton → cross-request attribution.** `core/catalog.py:136-154` (`set_audit_context`) mutates `self._audit_context` on the process-wide singleton (`tables.py:36-44`, `namespaces.py:14-22`) served by a 4-thread pool. Concurrent request B overwrites A's `user_id`/`email`/`ip` before A's `_audit_log`/`_publish_event` (`catalog.py:201-256`) fires → audit + Event Hub events attributed to the wrong user. **Fix:** thread audit context per-call via `contextvars.ContextVar` or an argument.
- **CAT-C2. Blocking PyIceberg/S3/DB I/O directly in `async def` handlers across `iceberg_rest.py`.** The whole REST router is `async` but calls sync adapter methods with no executor: `load_table`/`resolve_s3_credentials` (`:621,:613`), `create_table` (`:485`), `register_table` (`:543`), `commit_table_update` (`:850`), `commit_transaction` (`:778`), `plan_table_scan` (`:936`), list/get namespace, load_view. Each round-trip blocks the loop, serializing all API traffic. **Fix:** offload to `run_in_executor` (as `tables.py` does) or make handlers `def`.
- **CAT-C3. Non-thread-safe caches mutated from the catalog thread pool.** `core/catalog.py:160-182` (`_listing_cache`/`_cache_invalidate` iterate+`del` a plain dict), `_bucket_catalogs` (`:310-337`), and `_catalog`/`load_catalog` lazy init all use check-then-act under the 4-worker executor. Risk: `RuntimeError: dictionary changed size during iteration`, `KeyError`, duplicate `load_catalog`. Code itself notes "PyIceberg isn't thread-safe" (`:1138`). **Fix:** guard with `threading.Lock` or per-thread instances.

### High
- **CAT-H1. Destructive DB backup/restore/delete endpoints have no authorization.** `api/routes/databases.py:335` (`create_backup`), `:459` (`restore_backup` runs `DROP SCHEMA public CASCADE`), `:613` (`delete_backup`). No auth dependency; rely on globally-disabled middleware. **Fix:** add `Depends(require_admin)`.
- **CAT-H2. `/catalog/{catalog}/storage` = N+1 full metadata load + unbounded S3 listing per request.** `tables.py:247-357`: `catalog.get_table()` full metadata load for every table just to read `.location()` (`:266`), then lists **every** object under each prefix with no cap (`:348-354`), building a fresh `StorageRepository` + `boto3.client` per bucket (`:303,:338`). Latency/DoS risk. **Fix:** cap/paginate listings, cache bucket clients, read locations from listing metadata.
- **CAT-H3. Iceberg REST endpoints authenticate but never authorize; `load_table` returns live S3 creds to any authenticated caller.** `iceberg_rest.py:127-170` (`verify_iceberg_auth`) only checks JWT validity — no permission check before drop (`:676`), commit (`:813`), rename (`:706`), or returning S3 credentials in the `config` field (`:575-642`). Fully open when `auth_enabled=false`. (Ties to ticket c2685565.) **Fix:** add per-resource GBAC/Shield authorization, especially before returning credentials.

### Medium
- **CAT-M1.** `get_table` adds an uncached `resolve_bucket_for_tier`→`storage_repo.resolve_bucket` DB round-trip on every load (`catalog.py:696-724,339-351`); multiplied by `list_all_tables` (`:824-830`) and `_calculate_catalog_storage`. **Fix:** cache tier→bucket resolution with the namespace-properties TTL cache.
- **CAT-M2.** `table_exists` uses only the default catalog (`catalog.py:1016-1022`) → false negatives for bronze/silver buckets with different creds; backs REST `HEAD .../tables/{table}` (`iceberg_rest.py:649-669`) so existing tables can 404. **Fix:** resolve the tier-aware catalog first.
- **CAT-M3.** Per-request `ConfigRepository` + uncached `get_flag("views_enabled")` DB query on nearly every Views request (`views.py:53-74`). **Fix:** singleton config repo + short-TTL flag cache.
- **CAT-M4.** Non-thread-safe lazy `_repository` singleton in `views.py:32-50`. **Fix:** lock.
- **CAT-M5.** Broad `except Exception` reported as 404 hides 500-class faults: `tables.py:410,431,502,523,544,578,873,968`. **Fix:** catch specific not-found; let unexpected errors 500.
- **CAT-M6.** Restore/delete build+`stat` the filesystem path before the filename whitelist check (`databases.py:485-497,624-637`). **Fix:** `_parse_backup_filename` first + `resolve()`/`is_relative_to(BACKUP_DIR)`.

### Low
- **CAT-L1.** Oversized: `core/catalog.py` (2009), `iceberg_rest.py` (1250), `tables.py` (990).
- **CAT-L2.** Dead code: duplicate request models in `tables.py:118-162` shadowed by validated defs at `:599-651`.
- **CAT-L3.** Silent `except: pass` hides errors: `tables.py:273-275,317-318,355-357` (silently-wrong storage totals).
- **CAT-L4.** Deprecated `asyncio.get_event_loop()` in coroutines throughout `tables.py`.
- **CAT-L5.** `get_catalog_tree` builds a new `FusionRepository` every call (`catalog.py:1050`); per-call re-imports in `_publish_event`/`verify_iceberg_auth`.
- **CAT-L6.** Doc drift: `databases.py:198` says app DB "port 5433" (actually 5432).

---

## Engine / Repositories

### Positive — no SQL injection found
Every dynamic SQL uses `%s` binds or whitelisted identifiers: `query_history_repository.py:102-104`, `views_repository.py:647-654`, `scheduler_repository.py:223-229`, `gists_repository.py:255-261`, `workload_log_repository.py:113-116` (ORDER BY via dict/set whitelist + forced ASC/DESC); `auth_repository.py:539` (`{where_clause}` is a hardcoded constant); dynamic `IN (...)` clauses build `%s` placeholders. `permissions.py` resolution is pure/immutable and reads through a 60s TTL cache (no per-request DB hit).

### High
- **ENG-H1.** Synchronous psycopg2 repo calls invoked directly in `async def` handlers block the event loop — `core/auth_repository.py:67` via `api/routes/api_keys.py:45,67,77,116`, etc. **Fix:** `run_in_executor` or make handlers `def`.
- **ENG-H2.** S3 bucket credentials stored/returned in **plaintext** when `STORAGE_ENCRYPTION_KEY` is unset (the default) — `core/storage_repository.py:84-85,105-106` (`_encrypt_secret` returns raw secret). **Fix:** fail closed at startup when the key is missing outside dev.

### Medium
- **ENG-M1.** `_is_connection_healthy` runs `SELECT 1` on **every** checkout (`db_pool.py:170,210-212`), a full round-trip per acquire; `health_check_interval` is configured but unused. **Fix:** gate the probe on the interval.
- **ENG-M2.** N+1: `views_repository.py:684` (`_get_view_tags` per view) and `gists_repository.py:293` (`_get_gist_tags` per gist) inside paginated list loops. **Fix:** batch with `WHERE ..._id IN (...)`.
- **ENG-M3.** `InMemoryCircuitBreaker.allow_request` returns `True` unconditionally in HALF_OPEN (`circuit_breaker.py:123-125`) → thundering herd on a recovering dependency. **Fix:** cap probe requests.
- **ENG-M4.** `ValkeyCircuitBreaker` has no `failure_window` reset (`circuit_breaker.py:299-310`), diverging from the in-memory variant (`:150`). **Fix:** windowed failures with TTL.
- **ENG-M5.** Oversized: `storage_repository.py` (1552), `scheduler_repository.py` (1451), `auth_repository.py` (1429), `views_repository.py` (1264), `gists_repository.py` (829), `config_repository.py` (810).

### Low
- **ENG-L1.** Cursors in `app_db_cursor`/`catalog_db_cursor` never explicitly closed (`db_pool.py:257,294`). **Fix:** `with conn.cursor() as ...`.
- **ENG-L2.** Non-atomic check-then-transition in `ValkeyCircuitBreaker.state` (`:248-254`); `hincrby` without TTL in CLOSED (`:307-310`).
- **ENG-L3.** `ModuleRegistry` TTL cache mutated without a lock (`module_registry.py:164-224`).
- **ENG-L4.** N+1 writes: membership/permission inserts one-per-item in loops (`auth_repository.py:610-614,665-669,879-883,946-953,961-965`). **Fix:** `execute_values`.

---

## Platform (k8s / Docker / rust-flight)

### Critical
- **PLat-C1. The Rust data plane serializes ALL queries behind one global write lock.** `rust-flight/src/http/mod.rs:578,675` and `flight/server.rs:304` do `state.executor.write().await` for the entire query (Shield eval + S3 reads + `df.collect()`), because `QueryExecutor::execute_sql_with_token` takes `&mut self` (`query/executor.rs:91`). Effective data-plane concurrency = 1; one slow query blocks every client. **Fix:** per-request `SessionContext` so execution takes `&self`; keep only the registration cache behind a short-lived lock.

### High
- **PLat-H1.** `df.collect().await` (`query/executor.rs:209`) fully materializes the result in memory (copied again to JSON at `http/mod.rs:616`) while holding the global lock — contradicts "streaming", OOM risk under `1Gi` limit (`flight-rust.yaml:87`). **Fix:** `execute_stream()` batches.
- **PLat-H2. Shield is disabled on the Rust data plane → masking/row-filter/access-control bypass.** `SHIELD_ENABLED` is never set on `flight-rust.yaml`, defaulting to `false` (`config.rs:237`). Users read masked/denied columns via the Rust engine. (Ticket c2685565.) **Fix:** set `SHIELD_ENABLED=true`, `SHIELD_URL=http://shield:8818`, `PYTHON_API_URL=http://api:8000`.
- **PLat-H3. Worker/pool/memory sizing.** `Dockerfile:57` runs only `--workers 2` for the entire blocking-psycopg2+DuckDB API — low concurrency ceiling. `DB_POOL_MAX=10` is **per-process** (`db_pool.py:42,424`), so `api.yaml:174`'s `DB_POOL_MAX=10` reads as a global cap but is ~20-40 backend conns across workers. **Fix:** size workers to CPU limit, document pool as per-worker.
- **PLat-H4. DuckDB memory can OOMKill the pod.** `DUCKDB_MEMORY_LIMIT=4GB` (`api.yaml:91-98,225`) × 2 workers = up to 8GB vs `limits.memory: 6Gi`. **Fix:** set DuckDB limit ≈2GB or reduce workers so `workers × duckdb_limit < memory limit` with headroom.

### Medium
- **PLat-M1.** No HPA anywhere; every workload `replicas: 1` (`api.yaml:28`, `ui.yaml`, `flight-rust.yaml:31`, `shield.yaml:28`, `scheduler-worker.yaml:11`, `supabase-auth.yaml:28`) — SPOFs. **Fix:** HPA + raise replicas for stateless api/ui/shield (note: flight-rust's in-process table cache must be externalized before scaling).
- **PLat-M2.** `scheduler-worker.yaml` has no liveness/readiness probe and no securityContext — a wedged worker never restarts.
- **PLat-M3.** `SCHEDULER_ENABLED=true` on the API (`api.yaml:178`) while a dedicated `scheduler-worker` also runs → risk of double-executing jobs. **Fix:** `SCHEDULER_ENABLED=false` on the API.
- **PLat-M4.** Missing `securityContext` (`runAsNonRoot`, `readOnlyRootFilesystem`, `allowPrivilegeEscalation:false`, `drop:[ALL]`) on almost every workload (api, flight-rust, shield, ui, scheduler-worker, supabase-auth, postgres, supabase-db, valkey, exporters).
- **PLat-M5.** Naive `transformed_sql.replace(table_ref, safe_name)` table rewriting (`query/executor.rs:186-191`) corrupts queries where the identifier appears as a substring (literal/alias). **Fix:** rewrite via parsed AST.
- **PLat-M6.** `GOTRUE_URI_ALLOW_LIST: "*"` (`supabase-auth.yaml:63-64`) — open-redirect surface. **Fix:** restrict to known callback URLs.
- **PLat-M7.** Rust `validate_sql` only checks the first word (`http/mod.rs:499-524`) — leading CTE / multi-statement bypasses the DDL gate. **Fix:** reject non-`SELECT`/`EXPLAIN` via AST.

### Low
- **PLat-L1.** `registered_tables` HashMap + object-store registrations grow unbounded (`executor.rs:46,271`); `invalidate_table` recreates the whole `SessionContext` (`:518`). **Fix:** bounded/selective cache.
- **PLat-L2.** `rust-flight/Dockerfile:7` uses unpinned `nightly-bookworm` — non-reproducible builds.
- **PLat-L3.** `api.yaml:234-240` liveness hits `/health` (may touch DB pool → restart storms); no `startupProbe` for heavy Iceberg init.

### Positives (no action)
No hardcoded secrets in any YAML (all via `secretKeyRef`); all three Dockerfiles multi-stage + non-root `USER` + no build-arg secret leak; DB pooling has health checks + rollback-on-error; Flight JWT auth enforced by default (`FLIGHT_REQUIRE_AUTH=true`, `config.rs:269`); DB pods have anti-affinity + Longhorn replicas.

---

## Top perf levers for Cycle 1 (ranked by impact × effort)

1. **Cache loaded Iceberg `Table` metadata in `get_table()` (H3 / CAT-M1)** — eliminates per-query namespace-props + bucket-resolve + S3 `load_table` round-trips on the hottest path; short TTL + invalidate on write. *High impact, low effort.*
2. **Give the Rust data plane per-request `SessionContext` (PLat-C1)** — removes the global write lock that caps data-plane concurrency at 1; the single biggest data-plane throughput win. *Very high impact, medium effort.*
3. **Push filters/limit/columns into Iceberg scans on `/data/*`, `count_rows`, and stats (H4/H5)** — stop materializing whole tables to return 1000 rows / a count / a schema; use `scan.count()` and `iceberg_table.schema()`. *High impact, low-medium effort.*
4. **Move policy/catalog/Shield checks off the event loop + async Shield client (H2 / CAT-C2 / ENG-H1)** — blocking I/O in `async` handlers serializes the whole API; offload to executor or make handlers `def`. *High impact, low effort.*
5. **Stop double-materializing tables into DuckDB + reuse loaded Arrow (H6)** — query the registered Arrow view directly instead of `CREATE TABLE AS SELECT`; ~2× memory + copy saved per referenced table. *Medium-high impact, low effort.*
6. **Cache views SQL + fusion identifiers + feature flags (H7 / CAT-M3)** — kill the fresh per-query DB round-trips for view/fusion/flag lookups. *Medium impact, low effort.*
7. **Right-size workers vs DuckDB memory vs DB pool (PLat-H3/H4/M6)** — raise uvicorn workers to CPU, set `DUCKDB_MEMORY_LIMIT` so `workers × limit < pod memory`, document pool as per-worker; prevents OOMKills and lifts the concurrency ceiling. *High impact, low effort.*
8. **Gate `SELECT 1`-per-checkout on the health interval + fix list N+1s (ENG-M1/M2)** — removes a round-trip per pool acquire and one-query-per-row tag fetches in views/gists lists. *Medium impact, low effort.*

