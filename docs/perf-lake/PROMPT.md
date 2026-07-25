---
type: implementation-prompt
project: Catalyst
entity: SplittingAtom
status: ready
date: 2026-07-23
tags: [catalyst, performance, benchmarking, duckdb, datafusion, admin, ui, notebooks, streamlit, foundry, orchestration, coding-agent, context-hygiene, loop]
---

# Catalyst — Platform, Engine & Data-App Optimization Prompt

> Hand this to the coding agent that will benchmark and iteratively optimize the **Catalyst data platform**, the **Catalyst UI**, and the **admin/system-config** surfaces — then prove the result end-to-end by building real data applications in **Catalyst Foundry**. It is a **re-entrant, unattended closed-loop optimization brief**: you WILL clear context between cycles, and re-running this prompt on a fresh context must resume exactly where it left off, from the **RUN-LEDGER**. Companion patterns: [[Foundry — Operability & Performance Optimization Prompt]], [[Event-Driven Agents — Demos & Soak Test Orchestration Prompt]].

---

## 0. Read this first — the resume contract (every start AND every restart)

You may be starting cold, or resuming after a context clear. **Assume nothing is in your context.** Reconstitute state in this exact order:

1. Read **`docs/perf-lake/RUN-LEDGER.md`** — the single source of truth for progress. It states the current phase/cycle, what is running, what is done, and the one **NEXT ACTION**.
2. Hadron ignite for the active project — `GET $BASE/ignite?agent=lake-perf` — for remembered notes, in-progress tickets, and the ready queue.
3. Read **only the current cycle's section** of this prompt and of the current cycle spec (`docs/perf-lake/cycle-N-spec.md`). Do not load all five cycles into context.
4. Confirm the **frozen benchmark contract** (`docs/perf-lake/contract.md`) is intact and the benchmark fixtures/datasets are still present (the ledger says how to check).
5. Execute the single **NEXT ACTION**. When it completes, update the ledger and continue — or checkpoint-and-clear per §1 if you are at a ▸ boundary.

If the ledger does not exist, you are at true cold start: create it (§2 format) and begin Cycle 0.

**This job runs without a human in the loop.** Never stop to ask for approval. If you hit a decision that would normally need Chris, pick the lowest-risk reversible option, record the decision + rationale in the ledger under `## Decisions taken unattended`, and keep going. If you hit a genuine hard blocker, record it under `## Blocked`, skip that item, and move to the next one — never idle.

## 1. Context-clearing protocol (why this prompt exists)

This is a long, data-heavy job that will exceed a single context window many times over. **Clear context at every ▸ boundary** — and at any long sub-step (a full code review, a dataset load, a benchmark sweep). Clear **safely**, only through this checkpoint:

**Before every `/clear`:**
1. **Write the ledger** — update `docs/perf-lake/RUN-LEDGER.md` so a zero-context agent could resume: current phase/cycle/step, what is running and how to verify it, metric numbers (or the file paths holding them), tickets filed + status, commits landed (SHAs), keep/revert decisions, and one imperative **NEXT ACTION** line.
2. **Commit + push** everything — code, harness, datasets manifest, docs, ledger. Uncommitted work does not survive a clear.
3. **Post a Hadron note** (`POST .../notes`) summarizing the checkpoint; `POST /memories` for any durable gotcha worth carrying into future sessions.
4. **Then `/clear`,** and re-enter via §0 with this same prompt.

**Context hygiene within a cycle (so you clear less often, not more):**
- **Delegate heavy reads to subagents.** Full code reviews, profiler output analysis, log triage, dataset schema exploration → spawn a subagent and have it return a short structured verdict. Its transcript must not live in your context.
- **Summarize, don't accumulate.** Distill tool output into files under `docs/perf-lake/`, then drop it. Never carry raw k6/EXPLAIN/py-spy/Lighthouse output in context — reference it by path.
- **Read narrowly.** Only the current workstream's files; only the routes you are changing.
- **Never `cat` a dataset.** Inspect with `DESCRIBE`/`SUMMARIZE`/`LIMIT 10`, and record only the schema summary.
- Long-running loads and query sweeps run **on the platform**, not in your session — clearing context does not stop them. The ledger records how to confirm they finished.

## 2. RUN-LEDGER format (`docs/perf-lake/RUN-LEDGER.md`)

Keep it small and current — it is read on every restart.

```md
# Catalyst Perf — Run Ledger
Updated: <sha> @ <phase/cycle/step>

## NEXT ACTION
<one imperative line — the very next thing to do>

## Frozen contract
docs/perf-lake/contract.md @ <sha> — DO NOT change mid-run.

## Baseline
docs/perf-lake/baseline.md @ <sha>

## Datasets loaded (verify each on restart)
| dataset | rows | on-disk | namespace.table | layout | loaded @ sha |

## Cycle log
- Cycle 0 baseline: DONE @ <sha>
- Cycle 1: part1 DONE · part2 IN PROGRESS · tickets CAT-#…(done) CAT-#…(open)
- Cycles 2–5: NOT STARTED
- Phase C (Foundry data apps): NOT STARTED

## Delta table (vs frozen baseline)
| metric | baseline | c1 | c2 | c3 | c4 | c5 | verdict |

## Open tickets
- CAT-# / WS-# <title> — <status>

## Decisions taken unattended
- <decision> — <why> — <how to reverse>

## Blocked
- <item> — <reason> — <skipped at sha>
```

---

## 3. Environment & ground truth

- **Repo:** `/Users/chris/Documents/Code/CatalystPlatform` (monorepo — data platform *and* Foundry). Branch per phase off `main`: `perf/lake-cycle-0`… `perf/lake-cycle-5`, `perf/foundry-dataapps`. Verify current `main` state first; a prior Foundry optimization used `perf/cycle-0..3` — **do not reuse those branch names or overwrite `docs/perf/`**; this run lives in `docs/perf-lake/`.
- **Data platform code layout:**
  - `api/` — FastAPI app (`main.py`, `middleware/`, `routes/`). Query path: `routes/query.py`, `routes/query_history.py`, `routes/arrow_export.py`, `routes/data.py`. Catalog/table path: `routes/tables.py`, `namespaces.py`, `databases.py`, `views.py`, `iceberg_rest.py`, `iceberg_oauth.py`, `table_maintenance.py`, `storage.py`. Ingestion: `routes/ingestion.py`.
  - **Admin / system config surfaces:** `routes/config.py`, `config_v2.py`, `config_backup.py`, `infrastructure.py`, `infrastructure_k8s.py`, `modules.py`, `endpoint_security.py`, `service_accounts.py`, `api_keys.py`, `users.py`, `groups.py`, `roles.py`, `data_policies.py`, `audit.py`, `catalog_health.py`, `health_monitor.py`, `scheduler.py`, `metrics.py`, `compute_admin.py`.
  - `core/` — engine + domain logic: `query.py`, `catalog.py`, `ingestion.py`, `db_pool.py`, `permissions.py`, `circuit_breaker.py`, `fusion_*.py` (hot tier / compaction), `catalog_health*.py`, `event_hub*.py`, `metrics.py`, `*_repository.py`.
  - `ui/` — Next.js **Catalyst UI** (`src/`, Playwright + Vitest configured).
  - `shield/` — Go policy engine on the query hot path (`engine/`: masking, row filters, matcher, and their caches). Its cache behavior is a first-class perf target.
  - `rust-flight/` — **DataFusion 43** query engine behind Arrow Flight (`iceberg-datafusion 0.4`). Gated by `config/settings.py` → `RustFlightConfig` / `is_rust_flight_enabled()`; URL via `flight_url`.
  - DuckDB is the incumbent engine on the Python query path; Polars is present. `docs/OptimizingDuckDBforCatalyst-p0.md` is prior art — read it in Cycle 0.
  - `scripts/` — `start.sh`, `start-api.sh`, `start-ui.sh`, `profile_catalog.py`, `bench/` (existing Foundry harness — **extend a sibling, don't repurpose**).
  - `k8s/`, `deploy/`, `docker/` — deployment; `tests/` — unit + integration + conformance (`tests/conformance/` runs hermetically and is in CI).
- **Stack:** FastAPI · Next.js · DuckDB · DataFusion (Arrow Flight) · Polars · PostgreSQL · Redis · S3/MinIO · Apache Iceberg on k3s.
- **Work tracking — Hadron.** Cycles 0–5 file against project **`catalyst`** (CAT-N); Phase C files against project **`WS`** (Foundry).
  ```bash
  export HADRON_API_URL=http://192.168.1.30:18881
  # Data platform (Cycles 0–5)
  export HADRON_PROJECT=catalyst
  export HADRON_API_KEY=hdn_proj_nVmKTM_Rb05VTdM1_xtJKxqG0PhQCDau_61
  # Foundry (Phase C)
  # export HADRON_PROJECT=WS
  # export HADRON_API_KEY=hdn_proj_QMslm-Kk6HRBKnuUCI7OaygshwxPgVVa_bb
  BASE="$HADRON_API_URL/api/v1/projects/$HADRON_PROJECT"; AUTH="X-API-Key: $HADRON_API_KEY"
  ```
  Start each session with `GET $BASE/ignite?agent=lake-perf`. Responses use a `{"data": ...}` envelope. Endpoint reference: `GET $HADRON_API_URL/api/v1/agent-api`. **Use `curl`, never python urllib** (macOS blocks urllib's local-network access to 192.168.1.30).
  Ticket flow: `POST /tickets` (with `Idempotency-Key`; `acceptance_criteria` = `[{id, description}]` objects) → `POST /tickets/{id}/transition {"status":"ready"}` → `claim` → `log`/`notes`/`criteria` → `complete` with `summary` + `commit_sha` + `verification` → `POST cost` (numeric fields). Completion lands in `in_review` — that is the correct unattended end state; do **not** force to `done`. Search before filing (`GET $BASE/tickets/search?q=`).
  Spec flow: `POST /specs` (requires `author`) → `POST /specs/{id}/transition {"status":"review"}`. `PATCH` silently ignores `status`. You may implement against a `draft`/`review` spec in this exercise — note that in the ticket.
- **Pre-existing Hadron state you must not disturb** (verify via ignite; notes are from 2026-07-14): **CAT-81** (credential vending v2) is deliberately parked in backlog by Chris. **CAT-82..93** (query-engine hardening phases 0–2, spec `1bb23f4a`) are in backlog pending unresolved design decisions Q1–Q8. **Do not promote either set to ready** and do not implement them. File your own new `perf` tickets instead; if your work overlaps one of those, link it (`POST .../links`) and say so.
- **Known gotchas:** PyIceberg has no 1.x — pin `>=0.11.1,<0.12` with `constraints.txt`. Catalyst namespaces are strictly two-level (`catalog.namespace`); single-level namespaces created via the Iceberg REST API are invisible to list/exists checks.

## 4. Non-negotiable guardrails

1. **Baseline before change.** Nothing counts as an improvement unless it beats a recorded baseline on the identical benchmark. **Cycle 0 changes nothing.**
2. **Reproducible or it didn't happen.** Every number records: git SHA, dataset/fixture identity, engine + version, tool + version, concurrency, and raw output path. Numbers are copied from tool output — never estimated, never rounded in your favor.
3. **Functionality is sacred.** All existing unit/integration/conformance tests and acceptance criteria stay green. A perf win that breaks a test, an acceptance gate, or user-visible behavior — including **policy correctness in `shield` (masking/row filters) and authz** — is **reverted**, not shipped. Add regression tests for anything you touch.
4. **Keep the best.** After each cycle compare against baseline *and* the previous cycle. Carry forward only changes that measurably improve a target metric with no regression elsewhere; revert the rest. The final branch is the best-performing configuration found.
5. **One lever at a time** where feasible, so each change's contribution is attributable. Batch only trivially independent changes.
6. **House style.** Immutable patterns (new objects, no in-place mutation), small focused files (200–400 lines, 800 max), explicit error handling, validation at boundaries, no hardcoded secrets, conventional commits (`perf:`/`fix:`/`refactor:`), attribution disabled.
7. **Footprint budget.** Before downloading anything, check free disk and object-store capacity and record both in the ledger. Cap total benchmark data at **the smaller of 50% of free disk or 250 GB**; scale dataset sizes down to fit rather than skipping the large-data workstream. All benchmark data lives in dedicated namespaces (`bench_*`) — **never** mutate existing production namespaces, tables, users, roles, or config. Snapshot any shared state you must touch and restore it.
8. **Safety on admin surfaces.** Exercise config/RBAC/policy endpoints against throwaway `bench_*` entities. Never rotate real credentials, never disable auth or policy enforcement "for the benchmark" — measure with enforcement **on**, and separately measure enforcement overhead via a scoped flag rather than a global bypass.
9. **Cleanup contract.** Each cycle ends with the platform in a working, restartable state. Datasets stay (they are part of the frozen contract) but are recorded in the ledger's dataset table so they can be dropped later in one step.

---

## 5. The loop

```
Cycle 0 (baseline): ANALYZE + CODE REVIEW + BUILD HARNESS + LOAD DATA + MEASURE   → freeze contract, rank bottlenecks
Cycle N (N = 1..5):
   Part 1  platform / UI / admin-config : SPEC → TICKETS → IMPLEMENT → RE-MEASURE
   Part 2  data & engines (DuckDB + DataFusion) : SPEC → TICKETS → IMPLEMENT → RE-MEASURE
   → delta table, keep-best / revert-regressions, re-rank → Cycle N+1 targets
Phase C: Foundry data apps — load → notebook → query → visualize → deploy Streamlit app
   (itself measured, ticketed in WS, improved, re-measured)
```

▸ = checkpoint-and-clear boundary (§1). Clear at every ▸ and between substantial tickets.

---

## 6. Cycle 0 — Baseline (no changes) ▸

Produce a **Baseline Report** across five workstreams. Delegate each workstream's deep read to a subagent that returns a ranked, structured verdict.

### Workstream A — Data-platform backend
Load-test the hot API paths with a fixed harness (`k6`/`hey`/`locust`) at defined concurrency; record **p50/p95/p99 + throughput + error rate**:
- Query submit + result fetch (`/query`), query history, Arrow export, `/data` paths.
- Catalog: namespace/table list + describe, schema/snapshot reads, Iceberg REST endpoints (incl. the conformance-covered surface), view resolution.
- Ingestion: file/stream ingest, schema inference, commit path.
- Table maintenance: compaction, snapshot expiry, orphan cleanup, `fusion_*` hot-tier/compaction paths.
- Event hub publish/consume + drain lag; scheduler tick cost.
Profile hot paths (py-spy/cProfile): CPU, allocations, blocking I/O in async handlers, event-loop stalls, thread-pool saturation. Data layer: Postgres timings + `EXPLAIN` on heavy queries, index coverage, `db_pool` sizing/contention, transaction scope, Redis throughput, S3/MinIO request counts + payload sizes per operation, circuit-breaker behavior under fault injection.
**Output:** endpoint latency/throughput table + profiler findings + ranked backend bottleneck list.

### Workstream B — Catalyst UI (`ui/`)
- **Core Web Vitals** (LCP, INP, CLS) + FCP/TBT on the key pages — catalog/table browser, table detail, the query editor + results grid (including a **large result set**), ingestion, dashboards/health, and the admin/config pages. Desktop + mobile, cold + warm, via Lighthouse/Chrome DevTools against a running instance.
- **Bundle analysis:** total and per-route JS, largest modules, duplicate deps, dead code, SSR vs CSR boundaries, hydration cost.
- **Data & liveness:** request waterfalls, over-fetching, N+1 to the API, polling vs SSE/WebSocket efficiency (`compute_ws`, terminal, event streams), result-grid virtualization, render/re-render hotspots, time-to-first-row for a big query.
**Output:** CWV table per page + ranked UI bottleneck list with estimated headroom.

### Workstream C — Admin & system configuration
Assess what an operator can actually do, and how fast:
- **Config:** `config.py` / `config_v2.py` / `config_backup.py` — read/write latency, cache/invalidation behavior, hot-reload vs restart, validation quality, backup/restore correctness and timing, migration path (`scripts/migrate_config_to_db.py`).
- **Identity & access:** users/groups/roles/service accounts/API keys — list and evaluate latency at scale (seed `bench_*` entities: 1k users, 100 groups, 50 roles), permission-check cost on the query hot path (`core/permissions.py`), `shield` masking/row-filter evaluation + cache hit rates under load.
- **Infrastructure & modules:** `infrastructure.py`, `infrastructure_k8s.py`, `modules.py`, `endpoint_security.py`, `compute_admin.py` — k8s API call volume/patterns, error recovery, what an admin cannot currently see or do.
- **Observability & health:** `catalog_health*`, `health_monitor*`, `metrics.py`, `audit.py`, scheduler jobs — cost of the health/metrics collection itself, retention, alerting gaps. Can an operator diagnose a slow query or a stuck ingest end-to-end?
- **Failure modes:** Postgres slow/down, Redis down, MinIO/S3 unavailable, catalog contention, disk pressure. Rate blast radius and recoverability.
**Output:** an **admin/operability scorecard** (surface-by-surface: works / gaps / risk, with measured latencies) + a prioritized improvement list.

### Workstream D — Complete code + platform review
Correctness, concurrency/races, error handling, boundary validation, immutability adherence, security (authz enforcement, policy bypass paths, secret handling, SQL injection on the query path, SSRF, path traversal on storage), dead code, oversized files, missing tests. Platform: k8s manifests/Helm (requests/limits, probes, securityContext), container image hygiene, connection-pool and worker sizing, storage class/PVC choices, Iceberg table layout defaults.
**Output:** severity-ranked findings (Critical/High/Medium/Low), each with `file:line` and a concrete fix.

### Workstream E — Large datasets & the two engines
1. **Acquire real, large, public datasets** and record provenance + license in `docs/perf-lake/datasets.md`. Target a spread of shapes within the §4.7 footprint budget — e.g. **NYC TLC trip records** (multi-year Parquet, wide/numeric, natural time partitioning), **ClickBench `hits`** (~100M rows, 100+ columns, string-heavy — the scan/filter torture test), **GH Archive** (nested JSON → semi-structured), **Backblaze drive stats** (many small files → small-file/compaction stress), and **TPC-H + TPC-DS at the largest scale factor that fits** (generated locally via the DuckDB extension — no download, gives standard join/aggregation queries). Scale factors down, never workstreams out.
2. **Exercise ingestion for real:** bulk upload through the platform's own ingestion path (not a side-door copy) — measure throughput (MB/s and rows/s), schema inference correctness, commit latency, memory ceiling, and failure behavior on malformed rows.
3. **Create data structures deliberately** and record each in the ledger: unpartitioned vs partitioned (and partition-spec choices), sort orders, target file sizes, compaction states (fragmented vs compacted), snapshot depth, views, and at least one wide-schema and one nested-schema table.
4. **Run a fixed query suite on both engines — DuckDB and DataFusion (`rust-flight`)** — over the *same* tables: point lookups, selective filters (predicate/partition pruning), full scans, wide projections vs narrow, large joins (TPC-H/DS), grouped aggregations, window functions, `ORDER BY … LIMIT`, string/regex filters, semi-structured extraction, and a large-result export via Arrow Flight/Arrow export. For each: **cold and warm, p50/p95, rows/s, peak memory, bytes scanned, files opened, result correctness parity between engines** (a row-level diff — an engine that is fast and wrong is a bug ticket, not a win).
5. Also measure **concurrent** query behavior (N simultaneous queries), queueing, and the metadata/planning overhead (catalog round-trips per query).
**Output:** an engine comparison matrix (query × engine × table layout), a correctness-parity report, and a ranked list of data-path bottlenecks — including which engine should be the default for which shape.

### Baseline deliverables
- **`docs/perf-lake/baseline.md`** — the five reports; raw results under `docs/perf-lake/results/cycle-0/`.
- A **committed, reproducible harness** (`scripts/bench-lake/`) runnable with one command, provisioning and tearing down its own fixtures deterministically, covering API load, UI CWV, admin-surface timings, and the dual-engine query suite.
- **`docs/perf-lake/contract.md` — the frozen benchmark contract:** exact datasets + table layouts, the exact query suite, endpoints and pages measured, concurrency levels, run duration/iterations, warm-up policy, tool + engine versions, and the **target metric set**. Re-measuring on a changed contract is invalid; if it must change, re-baseline and say so explicitly.
- A **ranked master bottleneck list** merging all five workstreams (impact × effort) → Cycle 1's targets.
- Mirror headline findings into Hadron (`POST $BASE/memories`); keep full reports in-repo and link the SHA in notes.

---

## 7. Cycles 1–5 — Improve, ticket, implement, re-measure

Each cycle is a **complete** pass with **two parts**, in this order. Checkpoint-and-clear at every ▸.

**Part 1 — Platform / UI / admin-config**
1. **Spec** this cycle's targets: problem, measured baseline, proposed change, expected delta, objective acceptance criteria, risks, out-of-scope → `docs/perf-lake/cycle-N-spec.md` **and** `POST $BASE/specs` (author `Catalyst Perf Agent`) → transition to `review`. ▸
2. **File tickets** — one per discrete change, labels `perf` + `cycle-N` + area (`backend`/`ui`/`admin`/`platform`), linked to the cycle spec, each carrying its target metric + baseline number. Search first; `Idempotency-Key` on create; encode ordering in the description (no `blocked_by` field). Promote to `ready`, then claim.
3. **Implement** — TDD where practical (failing test → fix → green); `log`/`notes`/`criteria` as you go; `complete` with summary + SHA + verification; `POST cost`. ▸ *(clear between substantial tickets)*
4. **Re-measure** Workstreams A–D on the **frozen harness, unchanged** → `docs/perf-lake/results/cycle-N/`. ▸

**Part 2 — Data & engines**
5. **Spec + ticket + implement** this cycle's data-path targets (labels `perf` + `cycle-N` + `engine`/`ingest`/`layout`), same mechanics. Legitimate levers include: engine selection/routing between DuckDB and DataFusion, predicate/projection pushdown, partition pruning and manifest/metadata caching, file sizing and compaction policy, `fusion_*` hot-tier behavior, Arrow zero-copy paths, result streaming vs materialization, connection/statement reuse, memory limits and spill config, `shield` policy-cache hit rates on the hot path. ▸
6. **Re-measure** Workstream E on the frozen suite — both engines, all layouts — including the **correctness-parity diff**. ▸
7. **Delta table** for the whole cycle: `metric | baseline | prev cycle | this cycle | Δ% | verdict (keep/revert)`. Revert anything that regressed a target metric or broke a test/criterion. Re-run the code review on the changed surface. Re-rank remaining bottlenecks → Cycle N+1's targets.
8. **Cycle report** `docs/perf-lake/cycle-N.md`; mirror headline deltas into Hadron completions + a memory. ▸ *(clear)*

If a cycle yields < ~3% across all target metrics **and** the review surfaces no material remaining issues, record diminishing returns in the ledger, finish the cycle for completeness, and say so — then **continue to the next cycle anyway**; the run is five cycles.

---

## 8. Phase C — Foundry data applications (after Cycle 5) ▸

Switch Hadron to project **WS** (§3). Prove the optimized platform end-to-end from a user's seat, and optimize what you find. Work on `perf/foundry-dataapps`.

1. **Load data into the lake from Foundry.** Create a Foundry Workspace + Project, and load a substantial dataset into the datalake *through the Foundry path a real user would use* (project credentials, env-var injection, the platform's own APIs). Measure: setup time, throughput, failure modes, how discoverable the flow is.
2. **Notebooks.** Create notebooks in the Foundry project and exercise the full arc against the loaded data: connect → query (both DuckDB and DataFusion paths) → transform (Polars/pandas/Arrow) → **build data visualizations** in-notebook. Measure notebook startup, kernel memory, time-to-first-result, large-result rendering, and whether results are reproducible on restart.
3. **Data-driven applications.** Build and **deploy at least two apps in Foundry** — a **Streamlit** app plus one other type (e.g. a FastAPI + chart service, a Dash/Gradio app, or a static dashboard served from a Runtime) — reading live lake data. Measure: build/deploy time, cold-start, request latency under light load, resource footprint, credential/permission ergonomics, and what breaks when the underlying table changes (schema evolution, new snapshot, compaction).
4. **Same closed loop.** Baseline each of the three surfaces on a frozen contract (`docs/perf-lake/foundry-apps-contract.md`), review across correctness / performance / ergonomics / operability / security, file WS tickets against the relevant spec, implement the high-value ones keep-best, and **re-measure**. Run this loop until improvements are marginal or the ledger's remaining list is empty — minimum two passes.
5. **Deliverable:** `docs/perf-lake/foundry-dataapps.md` — what was built, the measured numbers, what was fixed, what remains — plus the notebooks and app source committed in the repo, and a short "here's how a user does this" walkthrough in `docs/workspaces/`.

---

## 9. Final deliverables & definition of done

1. **`docs/perf-lake/final-report.md`** — every target metric tracked Cycle 0 → 5 (baseline → best), the admin/operability scorecard before/after, the DuckDB-vs-DataFusion recommendation per query shape backed by the matrix, total measured improvement per area, changes kept vs reverted, and honest notes on diminishing returns and what was left on the table.
2. **A clean branch** reflecting the best-performing, fully-green configuration, with all cycle commits, the committed harness, and the dataset manifest.
3. **Hadron:** in `catalyst` — six cycle specs (Cycle 0 baseline + 1–5) and all tickets completed with evidence + cost; in `WS` — Phase C tickets likewise. Durable learnings posted as memories. Nothing forced to `done`; nothing of Chris's parked work promoted.
4. **Operator/user docs updated** for any new admin capability, diagnostic, or user-facing flow added.

**Done means:** Cycle 0 baseline + frozen contract + committed harness exist and reproduce; **five complete improvement cycles** ran, each with spec, tickets (claimed *and* completed with evidence), implementation, and re-benchmark on the identical harness across **both** parts; large real datasets are loaded, structured, and queried on **both engines** with correctness parity verified; Phase C's notebooks and deployed data apps work against live lake data and their own improvement loop ran; every metric has a baseline→final delta backed by raw tool output; all regressions reverted; all tests and acceptance criteria green; the ledger's NEXT ACTION reads `RUN COMPLETE`.
