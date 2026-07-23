# Catalyst Perf — Run Ledger
Updated: e92f766 @ Cycle 0 DONE (baseline measured + frozen) ▸ NEXT = Cycle 1 spec

## NEXT ACTION
**Cycle 1 Part 1 SPEC DONE.** Spec: `docs/perf-lake/cycle-1-spec.md`; Hadron spec `0a0f336b-e134-4455-8a65-146664c476f8` (status=review, author "Catalyst Perf Agent"). ▸ checkpoint boundary.
NEXT = **Cycle 1 Part 1, step 2 (§7): FILE TICKETS** — one per T1-T4 in cycle-1-spec.md, labels `perf`+`cycle-1`+area(`platform`/`backend`/`admin`), `spec_id=0a0f336b-...`, each carrying its target metric + baseline number, ordered T1→T4 in description. `POST /tickets` needs {title*, description*, ticket_type, priority, spec_id, acceptance_criteria:[{id,description}], effort, labels} + Idempotency-Key. SEARCH first (`GET $BASE/tickets/search?q=`). Promote each to `ready` (transition) → claim T1 → implement (§7 step 3, TDD) → complete w/ evidence → re-measure on FROZEN harness. Clear between substantial tickets.
Ordered tickets:
  T1 [do first, config-only] Right-size DUCKDB_THREADS + QUERY_THREAD_POOL_SIZE vs 2-CPU pod limit (k8s/system/api.yaml). Target: backend p95 13.57s→<5s. Highest-confidence C0-F4 fix (DUCKDB_THREADS=0 auto-detects node cores → oversubscription).
  T2 Cache _get_available_views() per-request DB fetch (core/query.py:424,677), short TTL.
  T3 Cache resolved JWT user + verified API keys short-TTL (api/middleware/auth.py). AUTHZ CORRECTNESS NON-NEGOTIABLE.
  T4 Cache bucket resolution + Iceberg table metadata in get_table (core/catalog.py:696,339), TTL+invalidation.
Part 2 (engines, spec later at §7 step 5): DuckDB double-copy (≈CAT-92), rust-flight SessionContext/write-lock (≈CAT-85), df metadata-count, flight mem+spill (≈CAT-87), q6 NULL correctness. LINK parked CAT-8x, never promote.
GUARDRAIL: baseline before change; re-measure on FROZEN harness (contract.md hashes) unchanged; keep-best/revert; one lever at a time. NEVER run the DuckDB lineitem suite live (cluster DoS — C0-F1). Recover api CrashLoop via `ssh claude@compute1 'sudo kubectl delete pod <api-pod> -n catalyst'`. Deploy = rebuild+digest-pin (api digest-pinned; see [[k8s-api-image-digest-pinned]]).

## Frozen contract
docs/perf-lake/contract.md @ e92f766 — FROZEN. Harness sha256:16 — config.sh 5f8a0230, tpch.json 76d4085e, engine_suite.py 66f06a9b, k6-backend.js 23ea8ff3, ui_cwv.mjs 9d6c0fb1. Params: engine warm=1/timeout=240; k6 15VU/60s; CWV settle 4500ms. DO NOT change mid-run.

## Baseline
docs/perf-lake/baseline.md @ e92f766 — WRITTEN. Master ranked bottlenecks: results/cycle-0/bottlenecks.md. Findings C0-F1..F5 + q6-bug.
Component results (results/cycle-0/): engine-tpch.md (+ -df.json/.md, -duckdb-oom.log), k6-backend.md/.txt/.json, ui-cwv.md/.json/.txt, bottlenecks.md, review-{code-platform,admin}.md, backend-recon.md.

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
- Cycle 0 baseline: **DONE @ e92f766**. All 5 workstreams measured + frozen. baseline.md + contract.md + bottlenecks.md written. Findings C0-F1..F5 + q6-bug (all in Hadron memories). Incident (api CrashLoop from DuckDB OOM storm) recovered + runbooked.
- Cycle 1: NOT STARTED — NEXT = spec (Part 1). Targets from bottlenecks.md ranking.
- Cycles 2–5: NOT STARTED
- Phase C (Foundry): NOT STARTED

## Reviews complete (do not re-run; read the file if needed)
- Workstream D (code+platform): results/cycle-0/review-code-platform.md — 5 Crit, ~20 High.
- Workstream C (admin scorecard): results/cycle-0/review-admin.md — 12-item ranked list.
- Workstream A (backend recon): results/cycle-0/backend-recon.md. k6 result: k6-backend.md (C0-F4).
- Workstream B (UI CWV): results/cycle-0/ui-cwv.md (C0-F5, UI healthy). Workstream E: engine-tpch.md.
- MASTER merged ranked bottlenecks (FROZEN): results/cycle-0/bottlenecks.md  ← read THIS first for Cycle 1.

## Delta table (vs frozen baseline @ e92f766)
| metric | baseline | c1 | c2 | c3 | c4 | c5 | verdict |
| backend p95 latency (15VU) | 13.57s | | | | | | |
| backend p50 latency (15VU) | 267ms | | | | | | |
| backend throughput | 5.14 req/s | | | | | | |
| df count(*) lineitem cold | 101928ms | | | | | | |
| df tpch_q1 cold | 43827ms | | | | | | |
| df tpch_q3 cold | 47374ms | | | | | | |
| df tpch_q5 (6-way join) | OOM(1Gi) | | | | | | |
| duckdb lineitem (any) | OOM(6Gi) | | | | | | |
| UI admin_config LCP warm | 1520ms | | | | | | |

## Open tickets
- (none filed yet — file perf `cycle-1` tickets after the Cycle-1 spec, per §7 step 2.)

## Decisions taken unattended
- Branch `perf/lake-cycle-0` off `main`. Prior Foundry run's `docs/perf/`+`perf/cycle-0..3` untouched (they live on demos/soak, not main). Our run: `docs/perf-lake/` + `scripts/bench-lake/`.
- Dual-engine suite runs THROUGH the platform (both engines over same Iceberg tables) via the two HTTP /query endpoints — realistic path, uniform envelope. Rationale: matches §6.E "same tables, both engines"; reversible (harness only).
- Ingest via the platform's own API (bulk/parquet endpoints), NOT pyiceberg side-door, per §6.E.2.

## Blocked
- (none)

## Key facts carried across clears
- Hadron: X-API-Key auth WORKS (catalyst key). agent id `lake-perf`. DO NOT promote/implement CAT-81 or CAT-82..93 (parked); file own `perf` tickets, link if overlapping (esp. CAT-85 = Rust write lock).
- rust-flight `executor.write().await` per query (server.rs:304, http/mod.rs:578) = data-plane concurrency 1. Confirmed at baseline.
- flight-rust pod = **1Gi mem limit** (256Mi req) — OOMs on 6-way join over 60M lineitem (C0-F3). api pod = 6Gi. Both under-provisioned for SF10.
- C0-F4: api shows ~14s whole-pod stalls under 15-VU read load (p95 13.6s vs p50 0.27s), uniform across cheap+expensive endpoints. UI page-load CWV is healthy (C0-F5) — bottleneck is backend, not frontend.
- Memory [[api-oom-lineitem-crashloop]]: NEVER run DuckDB lineitem load live (cluster DoS). Recover api CrashLoop via kubectl delete pod.
- Ingestion parquet route reads whole file into memory (ingestion.py:407) → chunk large uploads.
- Namespaces strictly two-level. PyIceberg pinned >=0.11.1,<0.12. Columns snake_case.
- Table create: `POST /tables {catalog:{name},namespace:{name,quality},table:{name,fields:[FieldDefinition],partition_by:[]}}`. Ingest append: `POST /ingest/{ns}/{table}/parquet` (multipart file, mode=append) — requires table to already exist. `POST /ingest/bulk` creates tables from files but names them by filename.
