# Catalyst Perf — Run Ledger
Updated: a6860f1 @ Cycle 0 / harness built + reviews done; NEXT = ingest datasets

## NEXT ACTION
Build `scripts/bench-lake/load_tpch.py` (create bench_ namespace + tables via API from parquet schema, then append chunks via `POST /ingest/{ns}/{table}/parquet`, chunking lineitem/orders to ~5M rows to avoid API-pod OOM). Load TPC-H SF10 (already generated at ~/catalyst-bench-data/tpch_sf10, 2.36GB) into `bench.bench_tpch`. Then run the full baseline: k6 backend load, engine_suite on the real bench tables, UI CWV. Then freeze contract.md.

## Frozen contract
docs/perf-lake/contract.md — NOT YET WRITTEN (freeze at end of Cycle 0, after baseline measured).

## Baseline
docs/perf-lake/baseline.md — NOT YET WRITTEN. Component results landing under docs/perf-lake/results/cycle-0/.

## Footprint budget
- Local disk free at cold start: 39 GiB → cap ~19.5 GiB local transient (datasets land in MinIO). TPC-H SF10 used 2.36 GiB local. MinIO capacity: still TBD (probe via /storage endpoints next window).

## Datasets
| dataset | rows | on-disk | namespace.table | layout | status |
| TPC-H SF10 | lineitem 60M + 7 dims | 2.36 GB parquet @ ~/catalyst-bench-data/tpch_sf10 | bench.bench_tpch.* (planned) | zstd parquet, unpartitioned | GENERATED, NOT yet ingested |
- Generator: `.venv/bin/python scripts/bench-lake/gen-tpch.py <sf>`. Regenerate anytime (deterministic).
- Still to acquire (Workstream E spread): NYC TLC (time-partitioned), a wide-schema table, a nested/JSON table, small-files/compaction stress. Scale to budget.

## Harness (committed, scripts/bench-lake/)
- `config.sh` — endpoints, auth, BENCH_DATA_DIR=~/catalyst-bench-data, frozen run params, mint_token().
- `gen-tpch.py` — local TPC-H parquet generator (duckdb ext). WORKS.
- `engine_suite.py` — dual-engine runner (DuckDB `POST {API}/query/sql` vs DataFusion `POST {FLIGHT}/query`), cold+warm, parity fingerprint, 429 backoff. VALIDATED on smoke suite (all parity ✓).
- `suites/smoke.json` — 4-query smoke suite.
- STILL TO BUILD: load_tpch.py (ingestion), k6 backend script, UI CWV runner, run-all.sh, provision/teardown, more suites (tpch full, layouts).

## Engine paths (CONFIRMED, uniform envelope {schema,data,row_count,execution_time_ms})
- DuckDB engine  = `POST https://catalyst-api.atom.splittingatom.io/query/sql`  {"sql":...} + Bearer JWT. Rate-limited 20/min/user.
- DataFusion eng = `POST https://catalyst-flight.atom.splittingatom.io/query`   {"sql":...} + Bearer JWT. Separate service (rust), likely NOT rate-limited. Also `/explain`, `/cache/status`.
- gRPC Flight over :443 is NOT routed by Traefik (404) — use the HTTP /query path.
- Auth: `POST /auth/login {email,password}` → {access_token}. claude@splittingatom.com / catalyst123.

## Cycle log
- Cycle 0 baseline: IN PROGRESS. DONE: env probe, harness core, TPC-H gen, reviews A/C/D. PENDING: ingest datasets, k6 backend, engine-suite on real tables, UI CWV (B), engine matrix (E), freeze contract, master bottleneck list.
- Cycles 1–5: NOT STARTED
- Phase C (Foundry): NOT STARTED

## Reviews complete (do not re-run; read the file if needed)
- Workstream D (code+platform): results/cycle-0/review-code-platform.md — 5 Crit, ~20 High.
- Workstream C (admin scorecard): results/cycle-0/review-admin.md — 12-item ranked list.
- Workstream A (backend recon + k6 plan): results/cycle-0/backend-recon.md.
- MERGED synthesis + provisional Cycle-1 targets: results/cycle-0/bottlenecks-prelim.md  ← read THIS one first.

## Delta table (vs frozen baseline)
| metric | baseline | c1 | c2 | c3 | c4 | c5 | verdict |
| (pending baseline) | | | | | | | |

## Open tickets
- (none filed yet — file perf tickets in Cycle 1 after baseline frozen.)

## Decisions taken unattended
- Branch `perf/lake-cycle-0` off `main`. Prior Foundry run's `docs/perf/`+`perf/cycle-0..3` untouched (they live on demos/soak, not main). Our run: `docs/perf-lake/` + `scripts/bench-lake/`.
- Dual-engine suite runs THROUGH the platform (both engines over same Iceberg tables) via the two HTTP /query endpoints — realistic path, uniform envelope. Rationale: matches §6.E "same tables, both engines"; reversible (harness only).
- Ingest via the platform's own API (bulk/parquet endpoints), NOT pyiceberg side-door, per §6.E.2.

## Blocked
- (none)

## Key facts carried across clears
- Hadron: X-API-Key auth WORKS (catalyst key). agent id `lake-perf`. DO NOT promote/implement CAT-81 or CAT-82..93 (parked); file own `perf` tickets, link if overlapping (esp. CAT-85 = Rust write lock).
- rust-flight `executor.write().await` per query (server.rs:304, http/mod.rs:578) = data-plane concurrency 1. Confirmed at baseline.
- Ingestion parquet route reads whole file into memory (ingestion.py:407) → chunk large uploads.
- Namespaces strictly two-level. PyIceberg pinned >=0.11.1,<0.12. Columns snake_case.
- Table create: `POST /tables {catalog:{name},namespace:{name,quality},table:{name,fields:[FieldDefinition],partition_by:[]}}`. Ingest append: `POST /ingest/{ns}/{table}/parquet` (multipart file, mode=append) — requires table to already exist. `POST /ingest/bulk` creates tables from files but names them by filename.
