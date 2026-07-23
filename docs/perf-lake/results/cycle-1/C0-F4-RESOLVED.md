# C0-F4 RESOLVED — root cause found & fixed (Cycle 1 Part 1)

**Result: backend p95 13.57s → ~1.0s (~93% ↓), throughput 5.14 → ~14 req/s (~2.7×), 0 errors.**
Meets the spec's Part-1 success criterion (p95 < 2s; throughput near the >15 target, capped only by
the per-user query rate-limiter). Final build `f09c77c`.

## Root cause
`GET /metrics` (scraped by Prometheus every ~15s) called `_update_catalog_metrics()` **synchronously
on the asyncio event loop**. That function:
- ran `CatalogMetricsCollector.collect_metrics()` → `_collect_table_metrics()`, which sweeps **every
  table** calling `catalog.get_table()` (2 DB queries + a pyiceberg `load_table` that reads
  `metadata.json` from S3/MinIO) plus `list(table.snapshots())`; and
- re-listed every namespace/table for legacy total gauges.

Loaded for dozens of tables, this sweep takes ~15s, and running it **on the event loop froze the
entire pod** for its duration — on the ~15s scrape cadence. That is the C0-F4 signature exactly: a
**uniform ~14–16s tail on every endpoint** (cheap catalog reads *and* `/health` — hence the readiness
flaps), **intermittent** (scrape-timed), and **immune to every per-request lever** because it was a
periodic background sweep blocking the loop, not per-request work.

This is why the earlier hypotheses all failed to move p95 (all correctly falsified):
- **CPU oversubscription (T1)** — 0% CFS throttling; reverted.
- **DB-pool saturation (T2/T3 + DB_POOL_MAX 10→30)** — caching DB queries and 3× pool: no effect.
- The bottleneck was `/metrics`, not the request path.

## Fix
1. **`api/routes/metrics.py`** — run `_update_catalog_metrics` in a thread executor
   (`await loop.run_in_executor(None, ...)`), so the event loop and all request handling stay free
   during the sweep. *(commit `9f50791` — the decisive fix.)*
2. **`core/catalog_metrics.py`** — the sweep loads tables via `get_table(use_cache=True)` (T4 cache),
   and the rate-limit interval is raised 10s → **300s** so the expensive full sweep runs at most once
   per 5 min; `collect_metrics()` returns whether it ran and `/metrics` gates the legacy gauge loop on
   it, so the vast majority of scrapes return the last gauge values in ~30ms. *(commit `f09c77c`.)*
3. Supporting: **T4/CAT-107** (`get_table(use_cache=True)` read cache) makes the sweep cheap and also
   removes repeated S3 metadata reads from the request read paths.

`/metrics` latency after the fix: 1st scrape ~15s (the ≤once/5-min sweep, off the event loop), the
next 4 scrapes ~30ms each.

## Measurements (frozen k6 harness, 15 VU / 60s, mlb.lahman.*)

| run (build) | throughput | overall p95 | namespaces p95 | query_sql p95 | table_get p95 | max | errors |
|---|---|---|---|---|---|---|---|
| BASELINE (frozen) | 5.14 | 13.57s | 9.98s | 14.79s | 14.38s | ~15.4s | 0% |
| after fix r1 (9f50791) | 12.79 | 1.41s | 599ms | 1.27s | 1.59s | 2.49s | 0% |
| after fix r2 | 14.60 | 0.92s | 398ms | 867ms | 1.06s | 3.35s | 0% |
| after fix r3 | 13.04 | 1.43s | 444ms | 1.44s | 1.68s | 3.53s | 0% |
| FINAL confirm (f09c77c) | 14.10 | 0.91s | 331ms | 1.22s | 1.18s | 4.33s | 0% |

Raw JSON: `k6-after-metricsfix-r{1,2,3}.json`, `k6-final-confirm.json`. Correctness/authz verified on
the final build: valid token → 200, invalid/none → 401, query returns correct data (max HR 2001 = 73).

## Kept from the investigation (correct, tested, zero regression — defense-in-depth)
- **T2** (views/fusion per-query cache), **T3** (auth user/key/enabled-flag cache, security-reviewed
  SHIP, froze `CurrentUser`), **T4** (get_table read cache). None fixed C0-F4 alone, but each removes
  real per-request DB/S3 work and T4 is what makes the metrics sweep cheap.
- **Reverted:** T1 (DuckDB threads — inert), DB_POOL_MAX (back to 10).

## Remaining / follow-up
- The one-per-5-min `/metrics` sweep still takes ~15s when it runs (off the loop). A future
  improvement: collect catalog metrics in a true background daemon and have `/metrics` only serve
  current gauge values, or make the sweep incremental. Not blocking — it never affects request latency.
