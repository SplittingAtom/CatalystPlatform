# Cycle 0 — Master Bottleneck List (FROZEN)

Merges all five workstreams: A (backend recon + k6), B (UI CWV), C (admin scorecard),
D (code+platform review), E (dual-engine suite). Supersedes `bottlenecks-prelim.md`.
Ranking = impact × (1/effort), measurement-backed where a Cycle-0 number exists.

## Measured Cycle-0 findings (with numbers)

| id | finding | measurement | root cause | fix lever |
|---|---|---|---|---|
| **C0-F1** | DuckDB OOMs api pod on every lineitem query | 9/9 exit 137; CrashLoopBackOff | `core/query.py:799-807` double-materializes tables (`to_arrow`+`CTAS *`) in 6Gi pod | stop double-copy; query registered Arrow view directly (≈CAT-92) |
| **C0-F4** | ~14s whole-pod stalls under 15-VU read load | p95 13.6s / p99 14.4s vs p50 0.27s; uniform ceiling across all endpoints; 5.1 req/s | event-loop blocking (sync work in async handlers) + per-request DB re-work, no caching; thread pool=4 + GIL | cache Iceberg metadata + CurrentUser/API-key; move sync work off loop; right-size workers |
| **C0-F2** | DataFusion `count(*)` on lineitem ~102s | cold 102s / warm 90s | full scan, no Iceberg metadata-count fast-path; executor write-lock serializes | metadata count path; per-request SessionContext (kills lock, ≈CAT-85) |
| **C0-F3** | DataFusion OOMs on 6-way join (q5) | flight-rust exit 137 @ 1Gi | no DataFusion memory-pool/spill; in-mem hash joins >1Gi | raise flight mem + configure spill (≈CAT-87) |
| **C0-F5** | UI page-load CWV healthy (NOT a bottleneck) | LCP 48-676ms (admin warm 1520ms), CLS ~0, TBT 0ms | — | none; user-perceived slowness is backend, not frontend |
| **q6-bug** | DataFusion q6 returns NULL/zero-rows | should match ~11M rows | suspected decimal→double + `BETWEEN` predicate | triage; correctness gate |

## Cross-cutting themes (from A/C/D review, several now measurement-confirmed)

1. **Per-request re-work with zero caching on the query hot path** — `get_table()` reloads Iceberg
   metadata+creds every query; auth re-resolves CurrentUser (~5 DB queries/JWT, 30+ for API keys,
   bcrypt per call) against a 10-conn pool; views SQL / fusion ids / feature flags hit DB per query.
   **→ measurement-confirmed by C0-F4** (cheap endpoints stall 14s under light load).
2. **rust-flight global write lock** — `executor.write().await` per `/query` serializes DataFusion to
   concurrency=1 (server.rs:304, http/mod.rs:578). **→ compounds C0-F2** (slow serialized scans).
   Links parked CAT-85 (do not promote).
3. **Full-table materialization** — `/data/*`, `count_rows`, DuckDB double-copy, and ingestion parquet
   (`ingestion.py:407` reads whole file) load whole tables into memory. **→ root of C0-F1.**
4. **Sizing mismatch** — uvicorn workers vs DUCKDB_MEMORY_LIMIT (4GB) vs DB pool (10) in 6Gi pod;
   flight-rust only 1Gi. **→ root of C0-F1 & C0-F3.**

## Correctness / security (functionality-is-sacred — track, some become tickets)

- **Shield fails OPEN** on error/timeout — silently drops masking/row-filters (query.py:266-270). Data-exposure.
- **Shield may not enforce on the Rust data plane** — authz/parity gap; verify before routing more load to DataFusion.
- SSRF DNS-rebind bypass; shared-singleton audit-context contamination; non-thread-safe catalog caches under the thread pool.
- `/metrics` public + walks entire catalog + all S3 snapshots per scrape — unauth DoS + load hazard (may itself contribute to C0-F4 stalls).
- Unauth'd ingestion/backup/restore endpoints.
- Known-broken endpoints: `/query/{ns}/{table}/count` (404, route shadow), `/query-history` (500), `/views` (404 disabled), `sales.raw.orders` (Shield policy refs missing column).
- Positives: no SQL injection, no hardcoded secrets, non-root multi-stage images, Flight JWT enforced, permission resolution pure + TTL-cached.

## Cycle-1 target ranking (impact × effort) — DRIVES Cycle 1

1. **Cache loaded Iceberg Table metadata in `get_table()`** (high / low) — directly attacks C0-F4.
2. **Cache resolved CurrentUser + verified API keys, short TTL** (high / med) — attacks C0-F4.
3. **Stop DuckDB double-materialization; query the registered Arrow view** (high / low) — fixes C0-F1, re-enables DuckDB on large tables.
4. **Push filter/limit/projection into Iceberg scans** for `/data`, count, stats (high / low-med).
5. **Per-request SessionContext in rust-flight** to kill the global write lock (very high / med) — attacks C0-F2; links CAT-85.
6. **Right-size api workers vs DUCKDB_MEMORY_LIMIT vs pool; raise flight-rust mem + DataFusion spill** (high / low-med) — fixes C0-F3, mitigates C0-F1.
7. **DataFusion Iceberg metadata-count fast-path** (med-high / med) — fixes C0-F2 count pathology.
8. **Make `/metrics` cheap + authenticated; background the catalog walk** (high / med) — may relieve C0-F4.
9. **Cache views SQL + fusion ids + feature flags per query** (med / low).
10. **Triage q6 DataFusion NULL correctness** (correctness gate, med / ?).

Ticketing note: file NEW `perf`+`cycle-1` tickets; where overlapping the parked query-engine plan
(CAT-82..93) or CAT-81, LINK don't promote. Levers 5/6/7 overlap CAT-85/CAT-87/CAT-92 — link them.
