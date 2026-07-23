# Catalyst Perf — Run Ledger
Updated: perf/lake-cycle-0 @ Cycle 1 Part 1 — T1/CAT-104 DONE (disproven, reverted); T2/CAT-105 DONE (correct, kept, isolated effect within noise) ▸ NEXT = T3/CAT-106 (auth cache — the big lever)

## NEXT ACTION
**Cycle 1 Part 1 tickets FILED + T1 INVESTIGATED.** Tickets: **CAT-104 (T1), CAT-105 (T2), CAT-106 (T3), CAT-107 (T4)** — spec_id 0a0f336b, labels perf+cycle-1+area. CAT-104 linked `related` to parked CAT-84 (thread hygiene — do NOT promote).
**T1/CAT-104 RESULT = hypothesis DISPROVEN, config reverted, completed→in_review.** Right-sizing DUCKDB_THREADS/QUERY_THREAD_POOL_SIZE did NOT fix C0-F4. Decisive: Prometheus CFS-throttling on the api pod was **0.0% during the threads=0 baseline run that showed p95=14.39s** (≤6.5% throughout) — a 15s whole-pod freeze can't come from <7% throttling, so CPU oversubscription is RULED OUT. k6 was variance-dominated (namespaces p95 swung 0.11s↔15.2s at the *same* config). Full evidence: `results/cycle-1/T1-CAT-104-result.md`.
**ROOT CAUSE of C0-F4 (found this session): DB connection-pool saturation**, not CPU. `DB_POOL_MAX=10` + `DB_POOL_TIMEOUT=30s` (settings.py:293-294; api.yaml:174); every request makes several DB round-trips (auth 1-4 q + bcrypt; `_get_available_views` opens a fresh conn/query; `get_table` bucket-resolves per table) → 15 VUs exhaust 10 conns → requests queue on the acquisition timeout → uniform ~14-16s tail on EVERY endpoint incl cheap `namespaces` (30s ceiling in cold run = timeout hit). **This is exactly what T2/T3/T4 remove by caching** → they are the real levers.

**T2/CAT-105 DONE (commit 7a8be26, image digest sha256:ef5db7d9, api+scheduler-worker pinned; completed→in_review).** Cached `_get_available_views()` + `_get_fusion_identifiers()` behind a config-driven TTL (`QUERY_METADATA_CACHE_TTL`=30s) via new `core/ttl_cache.py`; 1697 unit tests green incl 10 new. **Result: mechanism CORRECT (unit-proven: per-query views/fusion DB fetches eliminated) but isolated k6 effect WITHIN NOISE** (AFTER-T2 warm p95 14.6-16.0s vs BEFORE-T2 13.2s; tput 3.5-5.25 vs 5.2). Reason: T2 only touches the `query_sql` path, but the p95 tail is pinned by `table_get`/`data_get` (~16s) which don't call it; the dominant per-request DB consumers — **auth (every request) + get_table (every table_get/data_get)** — remain uncached. **KEPT deployed** (correct + zero regression + prerequisite; unlike T1 which was disproven+reverted). Evidence: results/cycle-1/T2-CAT-105-result.md.

NEXT = **claim CAT-106 (T3): cache resolved JWT user + verified API keys** (api/middleware/auth.py) behind a short TTL. This is the HIGHEST-FREQUENCY DB consumer (runs on EVERY request in the mix) → expected to be the real lever. **AUTHZ CORRECTNESS NON-NEGOTIABLE**: never cache negative-as-positive; a revoked key must stop working within TTL (regression test). Reuse `core/ttl_cache.py` (keyed cache — may need a per-key variant). Then T4 (CAT-107, get_table cache), then measure **T2+T3+T4 cumulatively** (the pool-saturation fix needs all major per-request DB fetches gone). Clear between tickets.
Deploy runbook (VALIDATED this session): rsync to compute1:~/catalyst-src (exclude node_modules/.git/.next/__pycache__/.env/.venv/apps/deploy/docs/demos) → `sudo docker build --build-arg GIT_SHA=<sha> -t localhost:30500/catalyst/api:latest -f Dockerfile .` → `sudo docker push` (capture `latest: digest: sha256:…`) → `sudo kubectl set image deployment/api api=localhost:30500/catalyst/api@sha256:<digest> -n catalyst` AND same for `deployment/scheduler-worker worker=…` → `rollout status`. NOTE: first k6 run after a rollout is a COLD-START transient (30s timeouts, high errors) — always warm the pod + discard the first run; measure 2+ warm runs (cluster is noisy).
Part 2 (engines, spec later at §7 step 5): DuckDB double-copy (≈CAT-92), rust-flight SessionContext/write-lock (≈CAT-85), df metadata-count, flight mem+spill (≈CAT-87), q6 NULL correctness. LINK parked CAT-8x, never promote. Also candidate: raise `DB_POOL_MAX` (supply-side complement to T2-T4 demand-side caching).
GUARDRAIL: baseline before change; re-measure on FROZEN harness (contract.md hashes) unchanged; keep-best/revert; one lever at a time; **cluster is NOISY — replicate/interleave, don't trust a single k6 run** (T1 lesson). NEVER run the DuckDB lineitem suite live (cluster DoS — C0-F1). Recover api CrashLoop via `ssh claude@compute1 'sudo kubectl delete pod <api-pod> -n catalyst'`.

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
- Cycle 1 Part 1: spec DONE (0a0f336b); tickets CAT-104..107 FILED. **T1/CAT-104** → C0-F4 hypothesis (CPU oversubscription) DISPROVEN by CFS-throttling metric (0% during the p95=14.39s baseline run); reverted. Real root cause = **DB pool saturation (DB_POOL_MAX=10)**. **T2/CAT-105** (commit 7a8be26, deployed digest sha256:ef5db7d9) → cached views/fusion per-query DB fetches (correct, unit-proven, 1697 tests green); isolated k6 within noise (auth+get_table dominate); KEPT. NEXT = T3/CAT-106 (auth cache — every request). Evidence: results/cycle-1/T1-CAT-104-result.md, T2-CAT-105-result.md.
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
| backend p95 latency (15VU) | 13.57s | T1 reverted; T2=~14.6-16s (within noise, KEPT) | | | | | T1 disproven; T2 correct but needs T3/T4 |
| backend p50 latency (15VU) | 267ms | ~230-540ms (noisy) | | | | | |
| backend throughput | 5.14 req/s | T2=~5.2 (flat, within noise) | | | | | root cause=DB pool sat (10 conns); auth(T3)+get_table(T4) dominate |
| df count(*) lineitem cold | 101928ms | | | | | | |
| df tpch_q1 cold | 43827ms | | | | | | |
| df tpch_q3 cold | 47374ms | | | | | | |
| df tpch_q5 (6-way join) | OOM(1Gi) | | | | | | |
| duckdb lineitem (any) | OOM(6Gi) | | | | | | |
| UI admin_config LCP warm | 1520ms | | | | | | |

## Open tickets
- **CAT-104 (T1)** right-size DuckDB threads — DONE→in_review (hypothesis disproven, reverted). Linked related→CAT-84 (parked hygiene).
- **CAT-105 (T2)** cache `_get_available_views()` — DONE→in_review (correct, kept; isolated effect within noise). commit 7a8be26, digest sha256:ef5db7d9.
- **CAT-106 (T3)** cache auth (JWT user + verified keys) — ready to claim (NEXT). authz correctness non-negotiable. Highest-frequency DB consumer → the real lever.
- **CAT-107 (T4)** cache bucket + Iceberg metadata in `get_table()` — backlog.
- (Parked, LINK-only, never promote: CAT-81, CAT-82..93 incl CAT-84/85/87/92.)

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
