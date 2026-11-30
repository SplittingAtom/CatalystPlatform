# Query scale-out — concurrency baseline (CAT-263)

Measured 2026-11-27 05:01–06:08 UTC (repeat light runs 06:10–06:44) on the topology **before** any
scale-out work, with the harness and parameters in [contract.md](contract.md).

| component | state during baseline |
|---|---|
| api (DuckDB in-process) | 1 replica, 2 uvicorn workers, 6Gi / 2 CPU, GIT_SHA 33f8736, `api@sha256:d798222d` |
| flight-rust (DataFusion) | 1 replica on compute7, 4Gi / 2 CPU, native Iceberg reads (after CAT-264), `flight-rust@sha256:a95c82f2` |
| auth | ON; load as claude@splittingatom.com with a query rate-limit override (contract.md) |

## Targets for CAT-258..262

The comparison metric is **peak req/s**, plus req/s at each step from 4 VUs up. Two runs of the light ladders
agree within ±10% at every step from 4 to 32 VUs (0.94–1.00×). The 1-VU step is noisier (DataFusion
1.22×, DuckDB 0.89×) because single-stream latency is dominated by network jitter. That also moves the
"p95 doubled" saturation rule between 8 and 16 VUs, so don't use the 1-VU step as a gate.

| engine / mix | peak req/s | saturates at | p95 at 32 VU | failures |
|---|---:|---|---:|---|
| DataFusion light | **50.5** | 8–16 VU (flat from 8) | 0.98 s | none |
| DataFusion heavy | **5.1** | 4–8 VU (flat from 8) | 8.5 s | none |
| DuckDB light | **16.4** | 4–8 VU, *declines* past 8 | 5.1 s | none |
| DuckDB heavy | **1.0** | 4 VU, *collapses* to 0.3–0.65 req/s at 16–32 | 111 s | 120 s timeouts (1.7% @16, 4.1% @32) |

## Observations

- **DataFusion is 3× (light) to 5× (heavy) DuckDB's concurrent throughput** on identical queries and data.
- **DataFusion light is not CPU-bound**: flight-rust peaked at 786m of its 2-CPU limit while capped at
  ~50 req/s. Each query is a fresh S3 read of `mlb.lahman.batting` (1.6 MB, 1 file); latency and
  per-pod request handling cap it, not cores. More replicas should help directly.
- **DataFusion heavy is mostly CPU-bound**: flight-rust hit 1.5 of 2 CPUs; compute7 received ~60 MB/s
  (≈½ of its 1 Gbps NIC). Spreading replicas across nodes splits both CPU and NIC load.
- **DuckDB degrades past its saturation point** instead of plateauing: light drops from 16.4 to 14 req/s,
  heavy from 1.0 to 0.3 req/s with p95 approaching the 120 s timeout. All work shares one api pod
  (2 CPUs, 2 workers) with auth, catalog and UI traffic.
- **Known DuckDB failure, not in the ladder:** `SELECT count(*) FROM bench.bench_tpch.lineitem` (60M rows)
  through DuckDB kills a uvicorn worker (OOM). The client sees a 502 after ~23 s; the container survives
  and the worker respawns. Excluded from the mix on purpose (contract.md); CAT-84 / CAT-260 address it.
- No pod restarts or OOMKilled in any ladder (collector CSVs).

## Results: `baseline`

### datafusion-light

| VUs | req/s | p50 ms | p95 ms | p99 ms | fail % | 429 | 5xx | timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 10.06 | 98 | 143 | 198 | 0.0 | 0 | 0 | 0 |
| 4 | 40.22 | 101 | 140 | 168 | 0.0 | 0 | 0 | 0 |
| 8 | 50.17 | 158 | 237 | 281 | 0.0 | 0 | 0 | 0 |
| 16 | 50.47 | 313 | 473 | 549 | 0.0 | 0 | 0 | 0 |
| 32 | 49.19 | 642 | 982 | 1,129 | 0.0 | 0 | 0 | 0 |

Saturation: **16 VUs @ 50.47 req/s** (p95 473 ms). Peak: 50.47 req/s.

| pod | node | max CPU m | max mem Mi | restarts | last termination |
|---|---|---:|---:|---|---|
| api-5894758f69-q6qqg | compute6 | 1347 | 952 | 0→0 | - |
| flight-rust-6bb48f685c-jrfls | compute7 | 786 | 909 | 0→0 | - |

### datafusion-heavy

| VUs | req/s | p50 ms | p95 ms | p99 ms | fail % | 429 | 5xx | timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1.82 | 563 | 700 | 737 | 0.0 | 0 | 0 | 0 |
| 4 | 4.41 | 911 | 1,221 | 1,355 | 0.0 | 0 | 0 | 0 |
| 8 | 4.83 | 1,634 | 2,304 | 3,591 | 0.0 | 0 | 0 | 0 |
| 16 | 5.12 | 3,136 | 4,253 | 4,870 | 0.0 | 0 | 0 | 0 |
| 32 | 5.13 | 6,346 | 8,487 | 9,312 | 0.0 | 0 | 0 | 0 |

Saturation: **8 VUs @ 4.83 req/s** (p95 2,304 ms). Peak: 5.13 req/s.

| pod | node | max CPU m | max mem Mi | restarts | last termination |
|---|---|---:|---:|---|---|
| api-5894758f69-q6qqg | compute6 | 234 | 948 | 0→0 | - |
| flight-rust-6bb48f685c-jrfls | compute7 | 1495 | 1767 | 0→0 | - |

### duckdb-light

| VUs | req/s | p50 ms | p95 ms | p99 ms | fail % | 429 | 5xx | timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 4.20 | 205 | 357 | 1,232 | 0.0 | 0 | 0 | 0 |
| 4 | 16.34 | 202 | 397 | 1,365 | 0.0 | 0 | 0 | 0 |
| 8 | 16.44 | 390 | 1,071 | 2,476 | 0.0 | 0 | 0 | 0 |
| 16 | 14.28 | 882 | 3,023 | 4,844 | 0.0 | 0 | 0 | 0 |
| 32 | 14.90 | 1,775 | 5,110 | 9,300 | 0.0 | 0 | 0 | 0 |

Saturation: **8 VUs @ 16.44 req/s** (p95 1,071 ms). Peak: 16.44 req/s.

| pod | node | max CPU m | max mem Mi | restarts | last termination |
|---|---|---:|---:|---|---|
| api-5894758f69-q6qqg | compute6 | 2001 | 1699 | 0→0 | - |
| flight-rust-6bb48f685c-jrfls | compute7 | 2 | 1342 | 0→0 | - |

### duckdb-heavy

| VUs | req/s | p50 ms | p95 ms | p99 ms | fail % | 429 | 5xx | timeout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.48 | 1,989 | 3,771 | 6,479 | 0.0 | 0 | 0 | 0 |
| 4 | 1.01 | 3,590 | 7,881 | 10,000 | 0.0 | 0 | 0 | 0 |
| 8 | 0.98 | 7,612 | 17,831 | 24,905 | 0.0 | 0 | 0 | 0 |
| 16 | 0.32 | 57,074 | 95,790 | 101,976 | 1.7 | 0 | 0 | 1 |
| 32 | 0.65 | 43,863 | 111,421 | 118,761 | 4.1 | 0 | 0 | 5 |

Saturation: **4 VUs @ 1.01 req/s** (p95 7,881 ms). Peak: 1.01 req/s.

| pod | node | max CPU m | max mem Mi | restarts | last termination |
|---|---|---:|---:|---|---|
| api-5894758f69-q6qqg | compute6 | 1648 | 2689 | 0→0 | - |
| flight-rust-6bb48f685c-jrfls | compute7 | 1 | 1341 | 0→0 | - |


## Repeatability (light ladders, second run vs first)

### Results: `baseline-r2`

### datafusion-light

| VUs | req/s | p50 ms | p95 ms | p99 ms | fail % | 429 | 5xx | timeout | req/s vs baseline |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 12.23 | 83 | 111 | 141 | 0.0 | 0 | 0 | 0 | 1.22× |
| 4 | 40.04 | 101 | 143 | 168 | 0.0 | 0 | 0 | 0 | 1.00× |
| 8 | 47.88 | 163 | 251 | 362 | 0.0 | 0 | 0 | 0 | 0.95× |
| 16 | 49.93 | 315 | 485 | 599 | 0.0 | 0 | 0 | 0 | 0.99× |
| 32 | 47.30 | 648 | 1,010 | 1,206 | 0.0 | 0 | 0 | 0 | 0.96× |

Saturation: **8 VUs @ 47.88 req/s** (p95 251 ms). Peak: 49.93 req/s.

| pod | node | max CPU m | max mem Mi | restarts | last termination |
|---|---|---:|---:|---|---|
| api-5894758f69-q6qqg | compute6 | 281 | 2119 | 0→0 | - |
| flight-rust-6bb48f685c-jrfls | compute7 | 784 | 1341 | 0→0 | - |

### duckdb-light

| VUs | req/s | p50 ms | p95 ms | p99 ms | fail % | 429 | 5xx | timeout | req/s vs baseline |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 3.74 | 220 | 692 | 1,358 | 0.0 | 0 | 0 | 0 | 0.89× |
| 4 | 16.32 | 201 | 389 | 1,410 | 0.0 | 0 | 0 | 0 | 1.00× |
| 8 | 16.12 | 393 | 1,024 | 2,612 | 0.0 | 0 | 0 | 0 | 0.98× |
| 16 | 14.32 | 879 | 3,145 | 5,009 | 0.0 | 0 | 0 | 0 | 1.00× |
| 32 | 14.01 | 1,804 | 6,871 | 9,411 | 0.0 | 0 | 0 | 0 | 0.94× |

Saturation: **16 VUs @ 14.32 req/s** (p95 3,145 ms). Peak: 16.32 req/s.

| pod | node | max CPU m | max mem Mi | restarts | last termination |
|---|---|---:|---:|---|---|
| api-5894758f69-q6qqg | compute6 | 2001 | 2118 | 0→0 | - |
| flight-rust-6bb48f685c-jrfls | compute7 | 1 | 1111 | 0→0 | - |

