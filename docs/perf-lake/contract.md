# Catalyst Perf — Frozen Benchmark Contract (Cycle 0)

Frozen at: `e92f766` on `perf/lake-cycle-0`, 2026-07-23.

Re-measuring on a changed contract is invalid. If any line here must change, **re-baseline**
and say so explicitly in the ledger and the affected cycle report. Cycles 1–5 re-run this exact
harness unchanged.

## Harness files (sha256, first 16 hex)

| file | sha256:16 | role |
|---|---|---|
| `scripts/bench-lake/config.sh` | `5f8a02306f2fd697` | endpoints, auth, frozen run params |
| `scripts/bench-lake/suites/tpch.json` | `76d4085ebf876165` | 9-query TPC-H engine suite |
| `scripts/bench-lake/engine_suite.py` | `66f06a9bcb1d0793` | dual-engine runner (Workstream E) |
| `scripts/bench-lake/k6-backend.js` | `23ea8ff30b6ef103` | backend load test (Workstream A) |
| `scripts/bench-lake/ui_cwv.mjs` | `9d6c0fb1d1ad4098` | UI Core Web Vitals (Workstream B) |

## Datasets (frozen)

| dataset | table | rows | layout | notes |
|---|---|---|---|---|
| TPC-H SF10 | `bench.bench_tpch.lineitem` | 59,986,052 | zstd parquet, ~12 data files | decimal→double normalized |
| TPC-H SF10 | `bench.bench_tpch.{orders,partsupp,part,customer,supplier,nation,region}` | 15M/8M/2M/1.5M/100k/25/5 | zstd parquet | multi-file from chunked append |
| Lahman MLB | `mlb.lahman.*` (27 tables, gold) | small | — | k6 read-mix target (NOT lineitem) |

Restart verification: `SELECT count(*) FROM bench.bench_tpch.region` (=5) on both engines.
Full manifest: `results/cycle-0/tpch-load-manifest.json`.

## Endpoints & pages measured

- **DuckDB engine:** `POST https://catalyst-api.atom.splittingatom.io/query/sql` `{"sql":…}` + Bearer JWT (rate-limited 20/min/user).
- **DataFusion engine:** `POST https://catalyst-flight.atom.splittingatom.io/query` `{"sql":…}` + Bearer JWT.
- **Backend load mix (k6):** GET `/query/{ns}/{table}`, `/data/{c}/{ns}/{t}`, `/tables/catalog/{c}/{ns}/{t}`, `/namespaces`, `/v1/catalyst/…/tables/{t}`, POST `/query/sql` — weights in `k6-backend.js`.
- **UI routes (CWV):** `/login`, `/`, `/admin`, `/user-management`, `/compute`, `/gists`, `/settings` on `https://catalyst.atom.splittingatom.io`.
- **Auth:** `POST /auth/login {email,password}` → `{access_token}`, user `claude@splittingatom.com` (role `user`).

## Run parameters (frozen)

| param | value | rationale |
|---|---|---|
| engine suite warm runs | **1** | df `count(*)` on 60M lineitem >120s (C0-F2); warm=3 intractable |
| engine suite per-query timeout | **240s** | caps pathological queries as recorded timeouts |
| engine suite health-gate | poll `GET {api}/health`==200, ≤180s after any 5xx, re-mint token | one OOM must not fail later queries |
| k6 VUs / duration | **15 / 60s** constant-vus | query thread pool = 4; keeps shared cluster safe |
| k6 mix | mlb.lahman.* only | large-table (lineitem) load OOMs the shared api pod (C0-F1) |
| CWV | cold=first visit, warm=reload, settle 4500ms | LCP/CLS/FCP + TBT (INP lab proxy) |
| tool versions | k6 v2.1.0 · Playwright 1.61.1 / system Chrome · Python 3.12 duckdb ext · rust-flight DataFusion 43 (1Gi pod) · api 6Gi pod | — |

## Target metric set

- **Engine:** per query×engine — cold/warm `execution_time_ms`, rows, correctness (parity where both run).
- **Backend:** p50/p95/p99 latency, throughput (req/s), error rate, 429 rate.
- **UI:** LCP (cold/warm), FCP, CLS, TBT, TTFB, load, per-route.

## Known contract limitations (fill in later cycles, do not silently change contract)

- **Cross-engine parity not establishable on lineitem** — DuckDB OOMs every lineitem query, so no
  row-diff is possible on the large table. Parity needs a smaller/non-lineitem fixture.
- **DuckDB engine suite is documented, not live-run each cycle** — it 100%-OOMs the shared api pod
  and CrashLoopBackOffs it (cluster DoS). Re-running it every cycle is unsafe; treat C0-F1 as a
  fixed baseline until the double-materialization fix lands, then re-enable a bounded DuckDB pass.
- **UI query time-to-first-row not captured** — SPA tab selector (`.cm-content`) not resolved; the
  per-route page-load CWV is captured. Add when the query-editor interaction selector is pinned.
- **UI JS-transfer-size unreliable** (resource-timing `transferSize`=0 for cached/HTTP2). Use a
  dedicated bundle analyzer for per-route JS if that becomes a target.
