# Cycle 0 — Preliminary Master Bottleneck List
Merged from Workstreams A (recon), C (admin scorecard), D (code+platform review).
PRELIMINARY — UI (B) and engine-suite (E) measurements still pending before the final ranked list is frozen.
Full source reports: `review-code-platform.md`, `review-admin.md`, `backend-recon.md` (same dir).

## Cross-cutting themes (appear in multiple workstreams)
1. **Per-request re-work with zero caching** on the query hot path:
   - `get_table()` reloads Iceberg metadata (namespace + bucket + S3 creds) every query (D#1 lever).
   - Auth re-resolves CurrentUser per request: ~5 DB queries/JWT, 30+ for personal API keys, bcrypt per API-key call, against a 10-conn pool (C#1).
   - Views SQL, fusion identifiers, feature flags all hit the DB per query (D#6).
2. **rust-flight global write lock** — `executor.write().await` on every `/query` (and Flight `do_get`) serializes the DataFusion data plane to concurrency=1 (D#2; confirmed in code at server.rs:304, http/mod.rs:578). This is the parked CAT-85 concern — file own perf ticket, LINK to CAT-85, do not promote CAT-85.
3. **Full-table materialization** — `/data/*`, `count_rows`, and DuckDB double-copy load whole tables into memory instead of pushing down filter/limit/columns (D#3, D#5). Ingestion parquet path also reads whole file into memory (`await file.read()` → `pq.read_table`, ingestion.py:407) → OOM risk on large uploads → CHUNK big tables.
4. **Sizing mismatch** — uvicorn workers vs DUCKDB_MEMORY_LIMIT (4GB) vs DB pool (10) in a 6Gi pod → OOMKills + pool saturation (D#7). Query thread pool default = 4 workers.

## Correctness / security (NOT perf, but §4.3 "functionality is sacred" — track, some may become tickets)
- **Shield fails OPEN** on error/timeout — silently drops masking/row-filters (C#2, query.py:266-270). Data-exposure bug. Any perf change near Shield must keep enforcement correct.
- **Shield disabled on the Rust data plane** (D High) — DataFusion path may not enforce policy → parity/authz gap to verify in Workstream E.
- SSRF DNS-rebind bypass; shared-singleton audit-context contamination; non-thread-safe catalog caches under the thread pool (D Critical).
- `/metrics` public + walks entire catalog + all S3 snapshots per scrape (C#3) — unauth DoS + load hazard.
- Unauth'd ingestion/backup/restore endpoints (D High).
- Positives: no SQL injection (whitelisted ORDER BY + parametrized binds), no hardcoded secrets, multi-stage non-root Dockerfiles, Flight JWT enforced, permission resolution pure + TTL-cached.

## Known broken endpoints (baseline bugs, candidate tickets)
- `/query/{ns}/{table}/count` → 404 (shadowed by greedy `{table}` path).
- `/query-history` → 500.
- `/views` list → 404 (disabled).
- `sales.raw.orders` → broken (Shield policy refs missing column).

## Harness constraints discovered
- `/query/sql` + `/export/arrow` rate-limited **20 req/min/user** → engine_suite has 429 backoff; k6 keeps POST-query weight low and prefers GET `/query/{ns}/{table}` (not query-rate-limited).
- Columns are snake_case; wrong casing → 500.
- Good queryable tables: `mlb.lahman.*` (27 gold tables), `baseball.mlb.*` (silver copy), `nyc.taxi` (already populated).

## Provisional Cycle-1 target ranking (impact × effort) — REFINE after B+E measured
1. Cache loaded Iceberg Table metadata in `get_table()` (high / low).
2. Cache resolved CurrentUser + verified API keys, short TTL (high / med).
3. Push filter/limit/column projection into Iceberg scans for `/data`, count, stats (high / low-med).
4. Per-request SessionContext in rust-flight to kill the global write lock (very high / med) — links CAT-85.
5. Right-size workers vs DUCKDB_MEMORY_LIMIT vs pool (high / low).
6. Make `/metrics` cheap + authenticated; background the catalog walk (high / med).
7. Stop DuckDB double-materialization; query the registered Arrow view directly (med-high / low).
8. Cache views SQL + fusion ids + feature flags per query (med / low).
