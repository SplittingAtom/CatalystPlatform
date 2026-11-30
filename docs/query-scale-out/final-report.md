# Query scale-out — final report (2026-11-27)

Goal: use the 7-node cluster to serve more concurrent queries on both engines.
Branch `feat/query-scale-out` (not pushed). Harness/contract: [contract.md](contract.md);
baseline: [baseline.md](baseline.md); raw results under `results/`.

## Before → after (peak req/s, CAT-263 harness, auth on)

| engine / mix | baseline | final | gain | what got it there |
|---|---:|---:|---:|---|
| DataFusion light | 50.5 | **1,421** | 28× | 3–6 replicas (CAT-258) + per-pod Iceberg read cache (CAT-266) |
| DataFusion heavy | 5.1 | **42** | 8× | same |
| DuckDB light | 16.4 | **202** | 12× | scaled query workers (CAT-260) + pyiceberg read cache (CAT-270) + direct ingress (CAT-271) |
| DuckDB heavy | 1.0 | **1.9** on DuckDB; **18.6** with auto routing | 2× / 19× | workers + cache; heavy scans auto-routed to DataFusion (CAT-261) |
| Mixed 8 light + 8 heavy | 6.9 / 1.7 | **97.7 / 18.6** | 14× / 11× | auto routing (CAT-261) |

No request timeouts in the final ladders; overload now sheds with 429 + Retry-After
(UI retries automatically). The api no longer executes queries and stayed healthy
under worker OOM and heavy load.

## Tickets

Planned: CAT-263 (harness + baseline), CAT-258 (flight scale-out), CAT-259 (admission
control + deadline), CAT-84 (DuckDB memory math), CAT-260 (DuckDB workers), CAT-261
(routing), CAT-262 (async queue — **no-go**, data-backed).

Found and fixed along the way:

| ticket | issue |
|---|---|
| CAT-264 | DataFusion read every Parquet file in `data/` (iceberg-rust 0.10 builder change) — duplicate/stale rows |
| CAT-265 | DataFusion froze each table at its first-query snapshot (regression from CAT-264's fix) |
| CAT-266 | Single MinIO box capped DataFusion regardless of replicas → per-pod read cache |
| CAT-267 | Intermittent fail-closed 5xx: introspection reused stale keep-alive sockets |
| CAT-269 | DuckDB "streaming" loaded whole tables (pyiceberg executor.map) → api OOM on lineitem |
| CAT-270 | DuckDB workers MinIO-bound → pyiceberg-path read cache |
| CAT-271 | api proxy became a ~100 req/s ceiling → Traefik routes /query/* to workers |
| CAT-272 | Event-log drain committed an Iceberg snapshot per 1,000 query events |

## Needs an owner decision (not done — destructive or cross-project)

- **CAT-268** — compute2 disk 85%: Kobe/Kaiju Docker build cache (38.7 GB reclaimable) blocks kubelet GC.
- **CAT-272 ac-3** — delete ~200k benchmark events from `catalyst.system.events`; expire/compact its ~9.3k snapshots (see CAT-146).
- `query_auto_routing` and `duckdb_query_workers_enabled` flags were **enabled** live after verification; both roll back with `PUT /config/v2/flags/<key> {"enabled": false}`.

## Known limits / follow-ups

- Forcing a huge multi-table join onto DuckDB (`engine=duckdb`) can still OOM one worker (contained; auto routing avoids it).
- kube-proxy balances DuckDB workers randomly; long heavy queries can queue behind each other on one pod.
- `rust-flight/src/query/executor.rs` is ~1,200 lines (pre-existing, >800 guideline) — split candidate.
- Freshness bound for both engines ≈ api `CATALOG_TABLE_CACHE_TTL` (30 s) + flight refresh (10 s).
