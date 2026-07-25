# T1 (CAT-104) — BEFORE measurement (frozen k6 harness)

Run @ 2026-07-23 16:02:55Z, branch perf/lake-cycle-0, api image digest sha256:826676a8…
Harness: k6-backend.js sha256:16 = 23ea8ff30b6ef103 (matches frozen contract). 15 VUs / 60s, read-mix on mlb.lahman.*.
Config at time of run: DUCKDB_THREADS=0 (auto-detect node cores), QUERY_THREAD_POOL_SIZE unset (default 4).

## Result — reproduces C0-F4 (~14s whole-pod tail)

| metric | value |
|---|---|
| http_req_duration p50 | 298.57 ms |
| http_req_duration p90 | 14.34 s |
| http_req_duration **p95** | **14.39 s** |
| http_req_duration p99 (from run) | 15.26 s |
| http_req_duration max | 15.43 s |
| throughput (http_reqs) | 3.98 req/s |
| iterations | 262 (3.97/s) |
| endpoint_errors | 0.00% (0/262) |
| rate_limited_429 | 1.52% (4/262) |
| checks | 100.00% (262/262) |

Per-endpoint p95 (uniform ~14s ceiling across cheap + expensive):
- lat_namespaces: med 36ms → p95 9.98s → max 14.37s
- lat_describe: med 72ms → p95 14.43s → max 15.05s
- lat_iceberg_load: med 70ms → p95 14.98s
- lat_data_get: med 290ms → p95 13.9s
- lat_query_sql: med 404ms → p95 14.79s
- lat_table_get: med 351ms → p95 14.38s

Consistent with the frozen cycle-0 baseline (p95 13.57s, results/cycle-0/k6-backend.md).
The ~14s uniform stall is present on the current cluster pre-T1 — a clean before-state for the T1 delta.

_(k6 --summary-export JSON failed to write on this run due to a cwd/path quirk; numbers transcribed
from the k6 end-of-test summary. AFTER run captures both JSON + text.)_
