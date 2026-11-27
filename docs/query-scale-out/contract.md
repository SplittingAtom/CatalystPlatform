# Query scale-out — concurrency benchmark contract (CAT-263)

The concurrency ladder every query scale-out ticket (CAT-258..262) is measured against.
Separate from the frozen lake-perf contract (`docs/perf-lake/contract.md`), whose files are
untouched. If anything below changes, re-baseline and say so in the affected ticket.

## Harness

| file | role |
|---|---|
| `scripts/bench-lake/k6-concurrency.js` | closed-model ladder, one engine × one mix per run, per-step JSON summary |
| `scripts/bench-lake/collect-cluster.sh` | samples api / flight-rust / duckdb-query pods every 15s: CPU, memory, restarts, last termination reason (OOMKilled), node |
| `scripts/bench-lake/summarize-concurrency.py` | renders a results dir as markdown tables (`--compare <dir>` adds ×-ratios) |
| `scripts/bench-lake/run-concurrency.sh` | runs all 4 engine × mix ladders with the collector, writes `docs/query-scale-out/results/<label>/` |

sha256 of each file is recorded in each results directory's `harness.sha256`.

## Parameters

| param | value |
|---|---|
| ladder | 1, 4, 8, 16, 32 VUs (closed model, no think time) |
| step length | 180 s, 15 s gap between steps |
| request timeout | 120 s |
| engines | DuckDB `POST https://catalyst-api…/query/sql`; DataFusion `POST https://catalyst-flight…/query` (HTTP 8817 via Traefik) |
| light mix | 4 Lahman queries on `mlb.lahman.batting` (128k rows): filter+order, group-by, count by year, top-N |
| heavy mix | 4 TPC-DS sf1 queries over `tpcds.sf1.store_sales` (2.88M rows): group-by, join `date_dim`, join `item`, top-N customers |
| abort | run aborts when >50% of requests fail after 60 s (protects the shared cluster) |
| client | MacBook on the LAN → Traefik (`*.atom.splittingatom.io`) |

Lineitem (60M rows) is deliberately NOT in the mix: DuckDB filtered scans of it OOM the api
pod (memory `api-oom-lineitem-crashloop`) and would take the shared cluster down mid-ladder.

## Auth and the query rate limit

Auth stays ON. The load runs as `claude@splittingatom.com` (AI/automated testing account,
role `user`, platform user id `public.users.id = 6d306325-7d24-4b53-ab92-da6020b64765` — NOT the GoTrue `sub` 7b216730…; overrides key on the platform id). The DuckDB query endpoints are
limited per user (default 20/min, 200/hour — `api/middleware/query_rate_limit.py`).
The bench principal has an explicit override on the api deployment:

    QUERY_RATE_LIMIT_OVERRIDES=6d306325-7d24-4b53-ab92-da6020b64765=60000/1000000

Every other principal keeps the defaults. DataFusion (rust-flight) has no per-user query
limit; its introspection results are cached 30 s per credential.

## Metrics reported per engine × mix × step

req/s (successful), p50 / p95 / p99 latency of successful requests, failure rate, errors split
into 429 / 5xx / timeout(status 0) / other, plus from the collector: max CPU and memory per pod,
restarts and OOMKilled during the run.

**Comparison metric** = peak req/s and req/s at each step ≥ 4 VUs. Repeat runs agree within ±10% at
those steps (baseline.md). The 1-VU step is jitter-dominated (up to ±22%), so it is reported but not gated on.

**Saturation point** (descriptive) = the lowest step where p95 ≥ 2× the 1-VU p95, or failures > 1%.
