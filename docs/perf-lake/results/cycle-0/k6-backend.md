# Backend load test — k6 (Cycle 0 baseline)

Harness: `scripts/bench-lake/k6-backend.js` · 15 VUs · constant-vus · 60s · read-only mix over
`mlb.lahman.*` (small tables, deliberately NOT lineitem — see C0-F1). Single bench user
(`claude`). Raw: `k6-backend.txt` / `k6-backend.json`.

## Results

| metric | value |
|---|---|
| throughput | **5.14 req/s** (347 iterations / 60s) |
| endpoint errors (non-429) | **0.00%** (0/347) |
| rate-limited 429 | 5.47% (19/347) — `query_sql` path, single-user 20/min limiter |
| checks passed | 100% (347/347) |
| http_req_duration p50 | 267 ms |
| http_req_duration **p95** | **13.57 s** ❌ (threshold <1.5s) |
| http_req_duration **p99** | **14.36 s** ❌ (threshold <3s) |
| http_req_duration max | 14.56 s |

### Per-endpoint latency (request timings, excludes think-time)

| endpoint | median | p90 | p95 | max |
|---|---|---|---|---|
| namespaces (cheap catalog) | 24 ms | 2.42 s | 3.91 s | 14.0 s |
| describe | 76 ms | 2.27 s | 11.23 s | 14.4 s |
| iceberg_load | 40 ms | 14.0 s | 14.09 s | 14.12 s |
| table_get | 307 ms | 3.2 s | 13.45 s | 14.31 s |
| data_get | 355 ms | 13.27 s | 14.02 s | 14.56 s |
| query_sql | 266 ms | 4.76 s | 13.66 s | 14.32 s |

## Findings

- **C0-F4 (NEW) — periodic whole-pod stalls (~14s) under modest concurrent read load.**
  p50 is healthy (~270ms) but the tail explodes ~50× to a **uniform ~14s ceiling across every
  endpoint** — including trivially cheap catalog reads (`namespaces` 24ms median → 14s max,
  `describe` 76ms median → 11.2s p95). A per-endpoint cost model cannot explain a cheap
  `namespaces` list stalling 14s while its own median is 24ms. The uniform ceiling points to
  **the entire api pod periodically freezing for ~14s** — an event-loop-blocking (synchronous
  work in async handlers) and/or thread-pool-saturation signature (`QUERY_THREAD_POOL_SIZE`=4 +
  Python GIL). 15 VUs of mostly-cheap GETs should not do this. Prime Cycle-1 backend target.
  Caveat: measured on a freshly-restarted api pod (post-incident, 0 restarts, healthy) — cold
  caches may inflate early stalls, but the sustained bimodal pattern is structural.

- **Throughput is low (5.1 req/s at 15 VUs).** Consistent with C0-F4: VUs spend most wall-clock
  parked in the 14s stalls rather than completing requests.

- **Rate limiter works as documented** — 5.47% 429 on `query_sql` at ~15% weight, single user
  (the 20/min/user bucket keys on user id, so multiple tokens for one user don't help; multi-user
  or service-account identities would be needed to drive higher query load — noted for later cycles).

- **No errors, no OOM** — the small-table mix kept the api pod healthy (0 restarts), confirming the
  OOM is specific to large-table (lineitem) materialization, not read load per se.
