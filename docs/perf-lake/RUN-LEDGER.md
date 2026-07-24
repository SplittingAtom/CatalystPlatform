# Catalyst Perf — Run Ledger
Updated: perf/lake-cycle-0 @ 15cccdb — ✅ **ALL 5 IMPROVEMENT CYCLES COMPLETE** (Cycle 5 deployed api sha256:de0796aa + flight-rust sha256:4507a811). Cycle 5 = Shield-parity completion: CAT-130 /data Shield masking (parity now across all 3 planes — /query, Flight, /data — byte-identical), CAT-131 config_backup list 500 fixed, CAT-129 Rust-plane Shield fail-closed (SHIELD_FAIL_OPEN default closed). k6 warm p95 547ms, 0% real errors, NO regression. Reports cycle-5.md + final-report.md (Cycles 0-5). ▸ NEXT = **Phase C (Foundry data apps)**.

## NEXT ACTION
**▸ NEXT = PHASE C — Foundry data applications (PROMPT §8).** Switch Hadron to project **WS** (key hdn_proj_QMslm-Kk6HRBKnuUCI7OaygshwxPgVVa_bb). Work on branch `perf/foundry-dataapps` (off current). (1) Load data into the lake through the Foundry path a real user uses (Workspace+Project, project creds, env-var injection); (2) Notebooks: connect→query (both engines)→transform→visualize; (3) Deploy ≥2 apps (Streamlit + one other) reading live lake data; (4) baseline each on docs/perf-lake/foundry-apps-contract.md, review, file WS tickets, improve keep-best, re-measure (≥2 passes); (5) deliverable docs/perf-lake/foundry-dataapps.md + docs/workspaces/ walkthrough. Then §9 final: verify final-report.md complete, set ledger NEXT ACTION = RUN COMPLETE. NOTE: Foundry/compute pods were CrashLooping earlier (compute_workspaces table missing — see cluster snapshot); Phase C may need that resolved first or may be blocked — record under Blocked if so and proceed with what's possible.
- **Optional follow-up to fully close q6:** bench lineitem money cols are still `double` (widened at load, before the Target-1 fix). To make q6 correct on DataFusion, drop the `decimal→double` widening in `scripts/bench-lake/load_tpch.py::_normalize_type` (return `decimal(p,s)`, no cast) and re-ingest lineitem (60M-row re-ingest; ingestion API, not a DuckDB query — but heavy). Deferred; mechanism already proven on the fixture.
- Deploy runbook validated 6× total (2 more this session: sha256:a3b76815 then sha256:865f0f5b). GIT_SHA build-arg = short sha of the commit.
- **Deployed images now: api/scheduler-worker `sha256:dc25fe7f` (L2+L3+L4 + D-review fixes), flight-rust cpu=2 (`:latest`=C1 build, L1).**
- **Part 1 report: docs/perf-lake/cycle-2-part1.md.** A–D re-measured (results/cycle-2/remeasure-ABC.md + review-code.md): no regression, 0% k6 errors, D review = SHIP (1 Medium + 2 Low all FIXED @ a674c12).
- **Spec `ff05ecd7` (review) + docs/perf-lake/cycle-2-spec.md.** Tickets all DONE→in_review: CAT-116 (L1) @ 1eeee04; CAT-109 (L2) @ 7f2b342; CAT-117 (L3) @ dfb50f4; CAT-118 (L4) @ e83aa68. Follow-up **CAT-119** (Shield cached-fallback) filed backlog — do NOT promote. **CAT-115** (decimal bug) is Part 2.
- **L1/CAT-116** flight-rust cpu 1->2 live. Frozen 60M groupby: single-q 11.1->6.6s (-41%), concurrent 4x wall 15.9->10.95s (-31%), tput +46%. KEPT (cpu=4 deferred). results/cycle-2/L1-flight-cpu.md.
- **L2/CAT-109** /metrics true background daemon; route = pure generate_latest. Live: 20 scrapes 11-111ms (zero 15s outliers), gauges fresh. KEPT. results/cycle-2/L2-metrics-daemon.md.
- **L3/CAT-117** auth_enabled cache: async off-loop miss read + enable-only invalidation (fail-safe). Live auth enforced (401), normal query works. KEPT. results/cycle-2/L3-L4-admin.md.
- **L4/CAT-118** Shield now FAILS CLOSED on the query path (was FAIL-OPEN silent data leak; data_policies enabled live). Default 503 on Shield failure; SHIELD_FAIL_OPEN=true opt-out. Steady-state unchanged (Shield-healthy query works live). KEPT. results/cycle-2/L3-L4-admin.md.

## CYCLE 1 PART 2 COMPLETE (@ HEAD, deployed api sha256:6c2f62a0 + flight-rust sha256:1338dd9b)
Spec f03c0ee3; tickets CAT-110..114. All 5 levers implemented + deployed + measured (results/cycle-1/engine-tpch.md, cycle-1.md):
- **P2-A CAT-110 (C0-F3)** 9ea133f: FairSpillPool + flight 1Gi→4Gi. **q5 6-way join OOM→completes (41.6s, 5 rows), pod healthy.** ✅
- **P2-B CAT-111 (C0-F2 lock, ↔CAT-85)** 9ea133f: read-lock execute. **concurrency 1.0×→2.80×** (bound now = flight 1-CPU). ✅
- **P2-C CAT-112 (C0-F2 count)** 6a83b86: count(*) metadata fast-path. **101928ms→41ms warm (~2000×)**, cross-validated vs DuckDB (both 1.5M). ✅
- **P2-D CAT-113 (C0-F1, ↔CAT-92)** 85ea890: DuckDB zero-copy VIEW. **medium tables ≤8M run, no OOM** (full 60M still needs streaming — follow-up). ✅
- **P2-E CAT-114 (q6)**: **root-caused DataFusion decimal-predicate bug** — decimal-vs-float comparison matches 0 rows; minimal repro + CAST workaround; filed, NOT hacked. engine-q6-decimal-bug.md.
Parity ESTABLISHED on customer 1.5M (count/groupby/sum agree DuckDB↔DataFusion). Complete CAT-110..114 in Hadron + file the q6 bug ticket.

## PART 1 WRAP-UP (DONE @ 811d23a)
Re-measured A–D on the FROZEN harness (all 4 harness hashes verified unchanged). A=k6 (C0-F4 confirm, 4 warm runs). B=UI CWV (results/cycle-1/ui-cwv.md — UI healthy, admin_config warm LCP 1520→200ms). C=admin (results/cycle-1/review-admin.md — /metrics 15s→~22ms; delivered baseline P1+P3; no regression). D=code review (results/cycle-1/review-code.md).
**Workstream D found 2 regressions from the caching work — both FIXED + deployed (commit 811d23a, digest sha256:3d8c5e2b):** (1) HIGH — `iceberg_rest_adapter.commit_table()` loaded its commit BASE table with use_cache=True (violates get_table write-safety contract) → now use_cache=False + regression test; (2) MEDIUM — only create_view invalidated the query metadata cache, update/delete didn't → extracted `_invalidate_view_metadata_cache()`, called from all three. 1727 unit tests green; verified live (/metrics cheap, /health responsive during sweep). Report: docs/perf-lake/cycle-1-part1.md.

## (prior) NEXT ACTION — Part 1 tickets
**Cycle 1 Part 1 tickets FILED + T1 INVESTIGATED.** Tickets: **CAT-104 (T1), CAT-105 (T2), CAT-106 (T3), CAT-107 (T4)** — spec_id 0a0f336b, labels perf+cycle-1+area. CAT-104 linked `related` to parked CAT-84 (thread hygiene — do NOT promote).
**T1/CAT-104 RESULT = hypothesis DISPROVEN, config reverted, completed→in_review.** Right-sizing DUCKDB_THREADS/QUERY_THREAD_POOL_SIZE did NOT fix C0-F4. Decisive: Prometheus CFS-throttling on the api pod was **0.0% during the threads=0 baseline run that showed p95=14.39s** (≤6.5% throughout) — a 15s whole-pod freeze can't come from <7% throttling, so CPU oversubscription is RULED OUT. k6 was variance-dominated (namespaces p95 swung 0.11s↔15.2s at the *same* config). Full evidence: `results/cycle-1/T1-CAT-104-result.md`.
**ROOT CAUSE of C0-F4 (found this session): DB connection-pool saturation**, not CPU. `DB_POOL_MAX=10` + `DB_POOL_TIMEOUT=30s` (settings.py:293-294; api.yaml:174); every request makes several DB round-trips (auth 1-4 q + bcrypt; `_get_available_views` opens a fresh conn/query; `get_table` bucket-resolves per table) → 15 VUs exhaust 10 conns → requests queue on the acquisition timeout → uniform ~14-16s tail on EVERY endpoint incl cheap `namespaces` (30s ceiling in cold run = timeout hit). **This is exactly what T2/T3/T4 remove by caching** → they are the real levers.

**T2/CAT-105 DONE (commit 7a8be26, image digest sha256:ef5db7d9, api+scheduler-worker pinned; completed→in_review).** Cached `_get_available_views()` + `_get_fusion_identifiers()` behind a config-driven TTL (`QUERY_METADATA_CACHE_TTL`=30s) via new `core/ttl_cache.py`; 1697 unit tests green incl 10 new. **Result: mechanism CORRECT (unit-proven: per-query views/fusion DB fetches eliminated) but isolated k6 effect WITHIN NOISE** (AFTER-T2 warm p95 14.6-16.0s vs BEFORE-T2 13.2s; tput 3.5-5.25 vs 5.2). Reason: T2 only touches the `query_sql` path, but the p95 tail is pinned by `table_get`/`data_get` (~16s) which don't call it; the dominant per-request DB consumers — **auth (every request) + get_table (every table_get/data_get)** — remain uncached. **KEPT deployed** (correct + zero regression + prerequisite; unlike T1 which was disproven+reverted). Evidence: results/cycle-1/T2-CAT-105-result.md.

**T3/CAT-106 DONE+KEPT (commits d6ff03c→65cf84a→3301597, deployed digest sha256:d3a1a7c3; completed→in_review).** Cached positive auth resolutions (JWT users + verified API keys, keyed by sha256(secret)) + the every-request `is_auth_enabled` flag (fail-safe: only enabled cached). New `KeyedTTLCache`; froze `CurrentUser`. **Independent security review verdict = SHIP** (expired JWT never served from cache; negatives never cached; no collision; bounded; secrets hashed; no bypass-path leak). 1717 unit tests green; auth enforcement verified live (invalid/none→401). **Result: within noise (p95 ~15-18s).**

✅ **C0-F4 SOLVED (root cause FOUND + FIXED).** ROOT CAUSE = `GET /metrics` (Prometheus scrape every ~15s) ran `_update_catalog_metrics()` **synchronously on the event loop**; it sweeps EVERY table (get_table = DB + S3 metadata.json read + snapshot list) → ~15s → **froze the whole pod on the scrape cadence** → the uniform ~15s tail on every endpoint incl /health (readiness flaps). Immune to all per-request levers because it was a periodic background sweep on the loop, not per-request work. This is why T1 (CPU, 0% throttling), T2/T3 (DB caching), and DB_POOL_MAX 10→30 all correctly failed to move p95.
FIX: (1) **commit 9f50791** — run the sweep in a thread executor (`run_in_executor`) so the loop stays free (decisive); (2) **T4/CAT-107 (commit 71537ec)** — `get_table(use_cache=True)` read cache makes the sweep cheap + removes S3 metadata reads from request read paths; (3) **commit f09c77c** — raise sweep interval 10s→300s + gate the legacy gauge loop so ~19/20 scrapes return in ~30ms. Deployed digest for f09c77c is live. RESULT: **p95 13.57s→~0.9-1.4s, throughput 5.14→~14 req/s, p50 ~200ms, 0 errors** across 4 runs. Evidence: results/cycle-1/C0-F4-RESOLVED.md + k6-after-metricsfix-*/k6-final-confirm.json.

NEXT = **Cycle 1 Part 1 wrap-up (§7 step 4)**: re-measure Workstreams A–D on the frozen harness → results/cycle-1/ (A=k6 done; B=UI CWV; C=admin; D=code review of the changed surface). Then the cycle-1 Part-1 report + delta table, then **Cycle 1 Part 2** (engines: DuckDB double-copy ≈CAT-92, rust-flight write-lock ≈CAT-85, df metadata-count, flight mem+spill ≈CAT-87, q6 NULL). Also file a follow-up for the once/5-min ~15s /metrics sweep (make it a true background daemon). Clear between tickets.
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
- Cycle 1 Part 1: spec DONE (0a0f336b); tickets CAT-104..107 FILED. **T1/CAT-104** → CPU-oversubscription hypothesis DISPROVEN (0% CFS throttling); reverted. **T2/CAT-105** (7a8be26, digest ef5db7d9) → cached views/fusion (correct, unit-proven); within noise; KEPT. **T3/CAT-106** (3301597, digest d3a1a7c3) → cached auth users/keys/enabled-flag (correct, security-reviewed SHIP, 1717 tests, froze CurrentUser); within noise; KEPT. **DB_POOL_MAX 10→30 experiment: no help → DB-pool root-cause DISPROVEN.** C0-F4 reframed = event-loop-blocking sync work (suspect: get_table S3 metadata reads). NEXT = T4/CAT-107. Evidence: results/cycle-1/T{1,2,3}-*.md.
- Cycle 1 Part 1: **COMPLETE @ 811d23a.** A–D re-measured on frozen harness; C0-F4 resolved (p95 −93%, tput +2.7×); report docs/perf-lake/cycle-1-part1.md. Workstream-D review fixed 2 caching regressions (commit_table use_cache + view-cache invalidation), deployed digest sha256:3d8c5e2b, 1727 tests green.
- Cycle 1 Part 2 (engines): **COMPLETE.** CAT-110..114; deployed api sha256:6c2f62a0 + flight-rust sha256:1338dd9b. count(*) −99.95%, q5 OOM→fixed, concurrency 2.80×, DuckDB re-enabled on medium tables, q6 decimal bug root-caused. Report cycle-1.md + results/cycle-1/engine-tpch.md.
- **Cycle 2 Part 1: COMPLETE (@ a674c12, deployed api sha256:dc25fe7f + flight-rust cpu=2).** Spec ff05ecd7; report cycle-2-part1.md. CAT-116 (flight cpu 1->2: single-q −41%, concurrent wall −31%), CAT-109 (/metrics true daemon: no in-request sweep, scrapes <120ms), CAT-117 (auth cache off-loop + enable-invalidation), CAT-118 (Shield FAIL-OPEN→CLOSED, security). Re-measure A–D: no regression, 0% k6 errors; D review SHIP (Medium daemon-executor + 2 Low all FIXED). Follow-up CAT-119 (Shield cached-fallback, backlog). NEXT = **Part 2 (engines)**.
- **Cycle 2 Part 2 Target 1: COMPLETE (@ 1c84df9, deployed api sha256:865f0f5b).** CAT-115 "DataFusion decimal-predicate bug" REDIAGNOSED as a platform inference bug (not the engine). Live EXPLAIN + arrow_typeof showed TPC-H money cols are Float64 (not decimal); `arrow_type_to_iceberg` + `arrow_to_iceberg_type` mapped decimal→string, so the loader widened decimals→double, breaking exact float equality. Fixed both to emit decimal(p,s) (commits 26e0a06 catalog + 1c84df9 ingestion). Decisive fixture proof: real Iceberg decimal(15,2) reads as Decimal128 on DataFusion; `=0.05`/BETWEEN/sum all correct + exact DuckDB parity. Verified live through the bulk auto-infer path. 28 new unit tests + 159 catalog/iceberg/ingestion green. Report cycle-2.md + cycle-2-part2-spec.md + results/cycle-2/part2-decimal.md. q6 on bench lineitem still NULL (money cols still double — data follow-up, not engine).
- **Cycle 2 Part 2 Target 2 (DuckDB streaming ↔CAT-92): COMPLETE (CAT-120, @ 7de1811, deployed api sha256:64e2e45d).** `_setup_duckdb_with_tables` streams `scan.to_arrow_batch_reader()` for single non-fusion table referenced once (else materializes); `query_sql` opts in w/ materialization-fallback retry; gated `DUCKDB_STREAMING`. Live: 60M lineitem q1 aggregate OOM→completes 21.8s, exact count 59,986,052, RESTARTS=0, exact DataFusion parity. 10 new unit tests. results/cycle-2/part2-target2-streaming.md. **Cycle 2 DONE.**
- **Cycle 3: COMPLETE (both parts)** (spec c6556106, deployed api sha256:c606a447, report cycle-3.md). Operability/correctness/security cycle (measured perf headroom spent by C1+C2; levers from a live-verified re-audit of the D-review). **Part 1 (admin/platform):** CAT-121 /query-history 500→200 (applied missing `query_history` migration to live app DB); CAT-124 backup/restore gated with require_super_admin (user→403, admin passes; no-op when auth off); CAT-125 ingestion.py missing module logger (NameError in 6 except paths). **Part 2 (data/engine):** CAT-122 /count route-shadow 404→works + `count_rows` scan.count() fast-path (lineitem count=59,986,052 no OOM); CAT-123 /data GET+POST push offset+limit into the Iceberg scan (no filter/no sort) + total_count via scan.count() + /schema via batch-reader schema. Re-measure: k6 warm **p95 415ms, endpoint_errors 0%** (7% http_req_failed = expected 429 rate-limiting), NO regression (results/cycle-3/k6-remeasure.md). 15 new unit tests; 1786 unit green (1 pre-existing unrelated flake). All KEEP. **Deferred to C4/5:** Rust-plane Shield parity, /data Shield enforcement, SSRF resolve-validate, catalog-cache locks (still-real audit findings).
- **Cycle 4: COMPLETE (both parts)** (deployed api sha256:f1cd28c4 + flight-rust Shield env, report cycle-4.md). Security/concurrency. **Part 1:** CAT-126 SSRF resolve-and-validate (getaddrinfo → reject internal-resolving hosts; live: api→10.43.175.45 blocked, was SSRF); CAT-127 catalog cache thread-safety (locks + double-checked locking on _listing_cache/_bucket_catalogs/lazy init). **Part 2:** CAT-128 Shield enforcement parity on the DataFusion plane (was disabled by deploy = masking bypass on :8816/:8817; enabled via env SHIELD_ENABLED/SHIELD_URL/PYTHON_API_URL, no rebuild; Flight masks byte-identical to /query — proven on bench_sec.customers; fail-open preserved). k6 warm p95 555ms, 0% real errors, no regression. 11 new unit tests. Follow-up CAT-129 (Rust fail-closed, needs rebuild, backlog). All KEEP.
- **Cycle 5: COMPLETE (both parts)** (deployed api sha256:de0796aa + flight-rust sha256:4507a811, report cycle-5.md). Shield-parity completion. **Part 1:** CAT-130 /data Shield masking enforcement (masking now byte-identical across /query, Flight, /data — proven on bench_sec.customers; C3 pushdown preserved); CAT-131 config_backup list 500 fixed (eager mkdir on read-only FS → lazy; super-admin 200). **Part 2:** CAT-129 Rust-plane Shield fail-closed (ShieldConfig.fail_open + SHIELD_FAIL_OPEN env, default closed; flight-rust rebuilt; steady-state verified, deny-on-outage code-verified only). k6 warm p95 547ms, 0% real errors, no regression. All KEEP. **5 improvement cycles DONE.**
- **Phase C (Foundry): NEXT** — see NEXT ACTION. Switches to Hadron WS project.

## Reviews complete (do not re-run; read the file if needed)
- Workstream D (code+platform): results/cycle-0/review-code-platform.md — 5 Crit, ~20 High.
- Workstream C (admin scorecard): results/cycle-0/review-admin.md — 12-item ranked list.
- Workstream A (backend recon): results/cycle-0/backend-recon.md. k6 result: k6-backend.md (C0-F4).
- Workstream B (UI CWV): results/cycle-0/ui-cwv.md (C0-F5, UI healthy). Workstream E: engine-tpch.md.
- MASTER merged ranked bottlenecks (FROZEN): results/cycle-0/bottlenecks.md  ← read THIS first for Cycle 1.

## Delta table (vs frozen baseline @ e92f766)
| metric | baseline | c1 | c2 | c3 | c4 | c5 | verdict |
| backend p95 latency (15VU) | 13.57s | **~1.0s ✅ (−93%)** | **~0.66-1.14s ✅** | | | | C2: no regression (0% err, 2 warm runs); Shield fail-closed no 503s under load |
| backend p50 latency (15VU) | 267ms | **~200ms ✅** | **~174ms ✅** | | | | C2 slightly better |
| backend throughput | 5.14 req/s | **~14 req/s ✅ (+2.7×)** | **~14.8 req/s ✅** | | | | held/improved |
| /metrics scrape latency | ~15s | **~22ms ✅ (−99.8%)** | | | | | typical; rare 5-min sweep ~15s off-loop (daemon follow-up) |
| UI admin_config warm LCP | 1520ms | **200ms ✅ (−87%)** | | | | | page no longer overlaps the pod-freeze window |
| df count(*) lineitem warm | 90506ms | **41ms ✅ (−99.95%)** | | | | | P2-C metadata fast-path (~2000×) |
| df tpch_q1 cold | 43827ms | 41784ms | | | | | ~flat (runtime) |
| df tpch_q3 cold | 47374ms | 43276ms | | | | | −9% |
| df tpch_q5 (6-way join) | OOM(1Gi) | **41.6s, 5 rows ✅** | | | | | P2-A 4Gi + FairSpillPool — no OOM |
| df concurrency (4× groupby) | 1.0× (write-lock) | **2.80× ✅** | **wall −31%** | | | | C2-L1 cpu 1→2: single-q 11.1→6.6s (−41%), 4× wall 15.9→10.95s |
| /metrics scrape max (in-request sweep) | ~15s (1/5min) | ~15s off-loop (1/5min) | **<120ms always ✅** | | | | C2-L2 CAT-109 true daemon — no in-request sweep at all |
| duckdb medium tables (≤8M) | OOM(6Gi) | **runs ✅** | | | | | P2-D zero-copy view (full 60M lineitem still needs streaming) |
| duckdb full 60M lineitem aggregate | OOM(6Gi) | | **completes 21.8s ✅** | | | | C2-P2-T2 streaming batch reader (CAT-120): exact count 59,986,052 + DataFusion parity, RESTARTS=0 |
| df q6 revenue (correctness) | NULL ✗ | NULL ✗ (root-caused) | NULL (data still double) | | | | C2-P2: NOT a df bug — bench lineitem money cols stored as double; close via decimal re-ingest |
| decimal predicate on Iceberg decimal col | decimal→string (corrupted) | — | **Decimal128; =0.05/BETWEEN/sum correct + DuckDB parity ✓** | | | | C2-P2-T1 CAT-115 fixed at platform inference (26e0a06+1c84df9) |
| UI admin_config LCP warm | 1520ms | | | | | | |

## Open tickets
- **CAT-104 (T1)** right-size DuckDB threads — DONE→in_review (hypothesis disproven, reverted). Linked related→CAT-84 (parked hygiene).
- **CAT-105 (T2)** cache `_get_available_views()` — DONE→in_review (correct, kept; isolated effect within noise). commit 7a8be26, digest sha256:ef5db7d9.
- **CAT-106 (T3)** cache auth (JWT user + verified keys + enabled-flag) — DONE→in_review (correct, security-reviewed SHIP, kept; within noise). commits d6ff03c/65cf84a/3301597, digest sha256:d3a1a7c3.
- **CAT-107 (T4)** cache bucket + Iceberg metadata in `get_table()` — DONE (commit 71537ec, opt-in read cache; enables the cheap metrics sweep). Complete in Hadron.
- **CAT-108** FIX C0-F4 — /metrics sweep off the event loop (commits 9f50791 + f09c77c). DONE→in_review, the −93% p95 win. Evidence: results/cycle-1/C0-F4-RESOLVED.md.
- **C1-D review fixes** commit 811d23a (deployed digest sha256:3d8c5e2b): commit_table use_cache=False (HIGH, +regression test) + view-cache invalidation on update/delete (MEDIUM). Not a new Hadron ticket — logged as review findings against CAT-105/CAT-107 (fold into their in_review notes).
- **/metrics-daemon follow-up FILED** (backlog, id 1e45b280-b305-434d-afdd-3185fc2b9b38, perf+cycle-1+backend): make the once/5-min ~15s catalog sweep a true background daemon (one scrape still blocks ~15s off-loop). Do NOT promote yet — Part-2+ work.
- **CAT-115** (was "DataFusion decimal-predicate bug") — RESOLVED at the platform (not the engine). Root cause = auto-infer create path dropped decimal→string (`core/catalog.py::arrow_type_to_iceberg`, `core/ingestion.py::arrow_to_iceberg_type`), forcing the loader to widen decimals→double → broken exact float-equality. Fixed: both emit decimal(p,s); commits 26e0a06 + 1c84df9, deployed api sha256:865f0f5b. Proven live: Iceberg decimal col reads Decimal128, predicates correct + DuckDB parity. Complete in Hadron (in_review).
- **CAT-120 (C2-P2-T2)** DuckDB single-table streaming via Arrow batch reader — DONE→in_review (commit 7de1811, deployed api sha256:64e2e45d). Linked related→CAT-92 (parked). 60M lineitem aggregate OOM→21.8s, exact count + DataFusion parity, RESTARTS=0.
- **CAT-121 (C3-P1-A)** /query-history 500→200 (missing table migration applied live) — DONE→in_review.
- **CAT-122 (C3-P1-B)** /count 404 route-shadow + count_rows scan.count() fast-path — DONE→in_review (91904be, api sha256:c606a447). lineitem count 59,986,052 no OOM.
- **CAT-123 (C3-P1-C)** /data scan pushdown (offset+limit) + schema via batch-reader — DONE→in_review (91904be).
- **CAT-124 (C3-P1-D)** backup/restore require_super_admin gate — DONE→in_review (91904be). user→403, admin passes.
- **CAT-125 (C3-P1-E)** ingestion.py missing module logger — DONE→in_review (91904be).
- **CAT-126 (C4-P1-A)** SSRF resolve-and-validate — DONE→in_review (61c438f, api sha256:f1cd28c4). Live: internal hostname blocked.
- **CAT-127 (C4-P1-B)** catalog cache thread-safety locks — DONE→in_review (61c438f).
- **CAT-128 (C4-P2-A)** Shield enforcement parity on DataFusion plane — DONE→in_review (130ba69, flight-rust env). Masking bypass closed, byte-identical parity.
- **CAT-129 (C5-P2)** Rust-plane Shield fail-closed (SHIELD_FAIL_OPEN default closed) — DONE→in_review (b9905b0, flight-rust sha256:4507a811).
- **CAT-130 (C5-P1-A)** /data Shield masking enforcement — DONE→in_review (15cccdb, api sha256:de0796aa). Parity across all 3 planes.
- **CAT-131 (C5-P1-B)** config_backup list 500 fixed (lazy dir) — DONE→in_review (15cccdb).
- Bench security fixture: `bench.bench_sec.customers` (id/name/email/phone, 3 rows) — matches `*.*.customers` mask policy; used to prove CAT-128. Drop with the rest of bench_* at teardown.
- (Parked, LINK-only, never promote: CAT-81, CAT-82..93 incl CAT-84/85/87/92.)

## Decisions taken unattended
- **C2-P2-T1: pivoted from the planned rust-flight AnalyzerRule to a platform inference fix.** The scoped fix (rewrite Float literal→Decimal literal when column is Decimal) was based on a false premise: live EXPLAIN + arrow_typeof proved the money columns are Float64, not Decimal — the AnalyzerRule would never have fired. Measure-before-change caught it. Real root cause = platform auto-infer dropping decimal→string. Lowest-risk correct fix = two contained Python edits (emit decimal(p,s)) + tests, proven live with parity. Reversible (revert 26e0a06 + 1c84df9). No rust-flight change needed.
- **Deferred the 60M lineitem decimal re-ingest** (would close q6 fully). It's a heavy data op; the correctness mechanism is already proven on a fixture. Recorded as the follow-up with the exact one-line loader change. Reverse = just do the re-ingest.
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
