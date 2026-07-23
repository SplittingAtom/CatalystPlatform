# Catalyst Perf — Run Ledger
Updated: 939dae6 @ Cycle 0 / harnesses hardened+built; engine-tpch baseline RUNNING (bg)

## NEXT ACTION
Cycle-0 baseline in progress. Remaining order (do the next incomplete one):
1. [DONE @cfb8f5c] Harden engine_suite.py: `--engines duckdb|datafusion|both` + health-gate (wait GET /health==200 up to N s after any 5xx, re-mint token) + single-engine md. Committed.
2. [RUNNING] Dual-engine baseline over suites/tpch.json → results/cycle-0/engine-tpch.{json,md}. Launched via scripts/bench-lake/_run-engine-tpch.sh (nohup, health-gated start) with `--engines both --warm 1 --timeout 240 --health-timeout 180`. `both` runs datafusion-first per query (healthy api) then duckdb. Verify done: `ls -la docs/perf-lake/results/cycle-0/engine-tpch.json` exists + tail engine-tpch.log shows "wrote". If not present, `pgrep -fl engine_suite`; if dead mid-run, relaunch the script (idempotent, overwrites out).
   TUNING DECISION (unattended): warm 3→1, timeout 120→240. Reason: datafusion `count(*)` on 60M lineitem is >120s (full scan, no metadata count, executor-lock serialized) — a NEW finding (C0-F2). warm=3@120s timed out spuriously + would take hours. warm=1/240s = clean cold + one warm, caps pathological joins as recorded timeouts. Reversible (harness only, contract not frozen yet).
3. [READY, harness built @a9f2f23] k6 backend: `source scripts/bench-lake/config.sh && k6 run --summary-export docs/perf-lake/results/cycle-0/k6-backend.json scripts/bench-lake/k6-backend.js 2>&1 | tee docs/perf-lake/results/cycle-0/k6-backend.txt`. RUN ONLY AFTER step 2 finishes (both hammer the api pod; concurrent = OOM-cascade noise). Mix is mlb.lahman.* (NOT lineitem) so it won't OOM.
4. [READY, harness built @939dae6] UI CWV: `node scripts/bench-lake/ui_cwv.mjs 2>&1 | tee docs/perf-lake/results/cycle-0/ui-cwv.txt`. Uses system Chrome via Playwright, logs in via /login form. RUN AFTER step 2 (UI→api pod). ~few min.
5. Write baseline.md (all numbers by path+SHA), FREEZE contract.md (config.sh + suites/tpch.json + engine_suite.py + k6-backend.js + ui_cwv.mjs hashes; record warm=1/timeout=240 params), write master bottleneck list merging bottlenecks-prelim.md + C0-F1 + C0-F2. Then Cycle 0 DONE ▸ checkpoint → Cycle 1.
NOTE: api pod = 6Gi limit; each OOM restart ~60-90s. Bare `count(*)` per SMALL table (e.g. region=5) is the safe restart health check; NOT lineitem count (that's the C0-F2 pathology).

## Frozen contract
docs/perf-lake/contract.md — NOT YET WRITTEN (freeze at end of Cycle 0, after baseline measured).

## Baseline
docs/perf-lake/baseline.md — NOT YET WRITTEN. Component results landing under docs/perf-lake/results/cycle-0/.

## Footprint budget
- Local disk free at cold start: 39 GiB → cap ~19.5 GiB local transient (datasets land in MinIO). TPC-H SF10 used 2.36 GiB local. MinIO capacity: still TBD (probe via /storage endpoints next window).

## Datasets
| dataset | rows | on-disk | namespace.table | layout | status |
| TPC-H SF10 | lineitem 59,986,052 + orders 15M + partsupp 8M + part 2M + customer 1.5M + supplier 100k + nation 25 + region 5 | 2.36 GB parquet @ ~/catalyst-bench-data/tpch_sf10 | bench.bench_tpch.* | zstd parquet; multi-file (lineitem ~12, orders 3, partsupp 2 data files from chunked append) | INGESTED + VERIFIED (7/8 count-parity ✓; lineitem count=59,986,052 exact per loader) |
- Verify on restart: `SELECT count(*) FROM bench.bench_tpch.region` on both engines (small, safe). Full manifest: results/cycle-0/tpch-load-manifest.json. Ingest findings: results/cycle-0/ingest-notes.md.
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
- Cycle 0 baseline: IN PROGRESS. DONE: env probe, harness core, TPC-H gen, reviews A/C/D, TPC-H SF10 ingest+verify, load_tpch.py + suites/tpch.json committed. PENDING: pin OOM trigger, engine-suite baseline (both engines, tpch), k6 backend, UI CWV (B), freeze contract, master bottleneck list.
- FINDING C0-F1 (CRITICAL): DuckDB queries on lineitem (60M) OOMKill the 6Gi api pod (exit 137) via full double-materialization (query.py:799,803-807); count(*) fast-path exists but alias `AS n` appears to defeat it; api down cascades DataFusion→500. Full: results/cycle-0/ingest-notes.md.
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
