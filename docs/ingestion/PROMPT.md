# Data Ingestion — Operating Brief (re-read on every resume)

You are a coding agent working in the **CatalystPlatform repo** (`~/Documents/Code/CatalystPlatform` — FastAPI `api/` + `core/`, Rust Flight server `rust-flight/`, schema/migrations `docker/supabase/`, deploy manifests `k8s/`). Implement the Data Ingestion plan end-to-end per spec `ca722af2` (full UUID `ca722af2-9b18-4387-b627-a2606a893f1d`, local copy: `docs/ingestion/SPEC.md`):

- **One write path**: every ingest funnels through `core/ingestion.write_dataframe()` — cache invalidation, events, metrics, rejects live there once;
- **Upsert** (`mode=upsert`, Iceberg identifier fields as key authority) and **opt-in schema evolution**;
- **Bounded memory** (size limits + batched reads, one commit per request), **Excel/gzip**, and **dead-letter `{table}__rejects`**;
- **Incremental schedule state** (watermark / file-ledger / time-window) with a **real single-runner guarantee**, plus encrypted connector tokens;
- **Arrow Flight DoPut** append-v1 on the Rust data plane via iceberg-rust;
- **S3 drop-zone auto-ingest** (MinIO webhook + reconciliation sweep, queue-semantics bucket);
- **dlt as the connector engine**, with Catalyst owning the destination.

**You are done only when the Landing Gate (final section) passes end-to-end on the live deployment**, including its 48-hour soak. Work phase by phase; verify each phase's gate before advancing; file a Hadron ticket for every defect you discover and **work every issue ticket to completion** — never leave a red gate behind you.

## Operating loop (Hadron `catalyst` + ledger)

- **Session start:** `GET $BASE/ignite?agent=ingestion-builder`. `BASE=https://hadron.atom.splittingatom.io/api/v1/projects/catalyst`, auth header `X-API-Key` (key in your environment / CLAUDE.md). Prefer curl for all Hadron calls. Ticket display IDs (`CAT-152`) work everywhere a UUID does — **except specs, which need the full UUID**.
- **Work loop per ticket:** claim (`POST $BASE/tickets/CAT-N/claim`) → log/notes/criteria as you go → `complete` with `summary` + `commit_sha` + `verification` → `POST .../cost` (numbers, not strings). Completion lands `in_review` — that is the correct end state; a human moves it to done.
- **Promotion is yours, gated:** when a phase's gate passes, transition the next phase's tickets to `ready` (`POST .../transition {"status":"ready"}`). Hard blocks you may not override: **CAT-170 stays blocked until CAT-169's go/no-go is recorded on the ticket**; **CAT-165/166 don't start until CAT-164 is complete**. Touch nothing outside CAT-152..172 — other backlog tickets (e.g. CAT-81, deliberately parked) are DO-NOT-TOUCH.
- **Issue protocol:** any bug, blocker, or spec-gap you find (in new code *or* existing platform code it depends on) → file a ticket immediately (labels `ingestion` + `issue`, `spec_id: ca722af2-9b18-4387-b627-a2606a893f1d`, `Idempotency-Key` header, description = symptom/repro/suspected cause), then fix now if it blocks the current gate or queue it. **All `issue` tickets must be complete before the Landing Gate counts as passed.** Never silently work around a defect.
- **Context-clearing loop:** maintain `docs/ingestion/RUN-LEDGER.md` — current phase, ticket in flight, last commit, gate-status table, open issues, decisions taken unattended. Before every `/clear` or session end: update ledger → commit/push → `POST /tickets/{id}/notes` checkpoint. On resume: ledger → ignite → continue. The ledger is the single source of truth for "where was I."
- Durable gotchas → `POST $BASE/memories` (field is **`body`**, not `content`).

## Ground truth (agreed decisions — do not re-litigate)

The spec's Decision Log (D1–D17) is binding. The load-bearing ones:

- **D1 — keys live on the table.** Iceberg identifier fields are the upsert-key authority (new set/clear endpoints on the schema API in `api/routes/tables.py`); per-request `key_columns` overrides; neither declared → 422. Schedules, drop-zone, and dlt resolve keys from the table — never from job/rule config.
- **D2/D3** — non-partition-aligned upsert keys: warn in the response (once per job on schedules) and proceed. NULL key → 422 whole-request fail in Phase 1; Phase 2.3 relaxes to reject-capture. Never silently drop rows.
- **D4 — no implicit modes.** Phase 0.5 migration stamps `write_mode` into every job config (logged per job); create/update then requires explicit mode; the executor's `.get("write_mode", "overwrite")` fallback is deleted.
- **D5 — limits:** 512 MB/file, `INGESTION_MAX_REQUEST_MB=2048` bulk aggregate, hardcoded 64 MB for non-streamable formats (Excel, single-doc JSON). One Iceberg commit per request.
- **D6/D7 — rejects:** Shield-policied parent → metadata-only (no `raw_record`; counts/reasons/`row_locator` kept). Cap overflow aborts everything pre-commit. Main table commits before rejects; rejects-commit failure = loud warning + flagged event, never request failure.
- **D8 — single-runner is built, not assumed:** `pg_try_advisory_lock(job_id)` per run (skip-if-held; session scope handles zombie threads) + `state_version` CAS on state writes. State advances only after successful Iceberg commit.
- **D9 — one encryption key:** `STORAGE_ENCRYPTION_KEY` via `core/compute/env_crypto.py` (AES-GCM), `v1:` version-prefixed ciphertext. No dedicated ingestion key.
- **D10 — DoPut is strict-schema append-only v1.** No `evolve_schema` over Flight; descriptor rejects unknown fields; mismatch → `FAILED_PRECONDITION` carrying the same structured column diff as the Python 422. Upsert-over-Flight is v2 — do not build it.
- **D11 — Rust→platform over HTTP:** events + cache invalidation via REST with the forwarded bearer, fire-and-forget + quick retries; **never** write Valkey from Rust (the `EventHub.publish()` single-XADD invariant is load-bearing). The ~60 s table-cache TTL (CAT-164) is the freshness backstop.
- **D12/D13 — drop-zone:** one shared bucket, prefix-routed, unknown catalog = unknown prefix; queue semantics — post-ingest `mv` to `processed/`/`failed/` with outcome in object metadata; sweep lists `landing/` only and is the guarantee (webhook is a latency optimization); retry = move the object back.
- **D14 — dlt in the main image**, lazy-imported (a split image would make connectors Reactor-only — single-node parity is an acceptance criterion). CAT-169's spike gates the phase; its named fallback (dedicated scheduler-worker Deployment) needs owner sign-off — if the spike fails, record it and stop Phase 6, don't improvise.
- **D15 — HA hard cutover**, parity-gated (equivalent tables under `(entity_id, last_changed)`, one observed scheduled cycle in `catalyst.system.events`), old executor deleted same release.
- **D16 — track split:** after Phase 3 + CAT-164, `track-rust` tickets (CAT-165/166) may run as a parallel track. Solo default: 0→1→2→3→4.0→4→5→6. If a second agent instance takes `track-rust`, each track keeps its **own** RUN-LEDGER (`RUN-LEDGER.md` / `RUN-LEDGER-RUST.md`); the Python track proceeds to 5→6.

**Verified code facts you build on** (spec's Verified Ground Truth section has the full list; grounded @ `0bda30e` — if HEAD has moved, re-verify the cited file:lines before relying on them): PyIceberg **0.11.1 is already pinned** — `table.upsert()`/`delete()`/`add_files()` exist, no upgrade ticket. The Event Hub Evolution stack (firehose, `catalyst.system.events` Iceberg log, MCP server) is live — ingestion events are **call sites only**. Three duplicate write paths exist today; the scheduler one (`core/scheduler/executors.py:_write_results_to_table`) skips cache invalidation — a real bug CAT-152 fixes. Seven `await file.read()` sites, zero size limits anywhere. The `logger` NameError from the July analysis is already fixed — don't go looking for it.

## Ticket order & phase map

| Phase | Tickets | Gate |
|---|---|---|
| 0 — choke point & observability | CAT-152, 153, 154, 155, 156 (all `ready` now) | Gate 0 |
| 1 — upsert & evolution | CAT-157, 158 | Gate 1 |
| 2 — memory, formats, rejects | CAT-159, 160, 161 | Gate 2 |
| 3 — incremental state & tokens | CAT-162, 163 | Gate 3 |
| 4 — Flight DoPut (`track-rust` after 4.0) | CAT-164 (first, Python), then 165, 166 | Gate 4 |
| 5 — drop-zone | CAT-167, 168 | Gate 5 |
| 6 — dlt connectors | CAT-169 (spike gate), then 170, 171, 172 | Gate 6 |

Within a phase, ticket order is as listed (dependencies are stated in each ticket's description). TDD per repo convention: tests first, then implementation; extend the existing pytest suites and keep the hermetic conformance suite (`tests/conformance/`) green — it runs in CI (`.github/workflows/tests.yml`).

## Per-phase verification gates (test before advancing)

**Gate 0 (after CAT-152..156):**
- All three former write paths (HTTP, scheduler, fusion compaction) commit through `write_dataframe()`; a scheduled ingest invalidates the table cache (regression test proving the stale-snapshot bug is dead).
- Run one ingest per path (single-file, bulk, merge, api, server, scheduled, fusion) → `SELECT event_type, count(*) FROM catalyst.system.events WHERE event_type LIKE 'ingestion.%' GROUP BY 1` shows completed/failed from **every** path.
- A directory ingest with one unreadable file returns `skipped_files` with a reason; nothing silent. A schema-mismatched file is skipped-and-reported, not null-filled.
- `fusion_enabled` seeded; `IngestionConfig` env overrides verified; every pre-existing scheduled job carries an explicit stamped `write_mode` (migration log cites each), and job create without a mode → 422.
- Suite + conformance green.

**Gate 1 (after CAT-157, 158):**
- Set identifier fields on a table via the schema API → upsert with no `key_columns` uses them; a table with neither → 422; explicit `key_columns` overrides.
- Run the same scheduled upsert twice over overlapping data → **zero duplicates** (the plan's headline behavior).
- NULL-key batch → 422 naming columns; non-aligned keys → warning present in the response body.
- New-column append: 422 with structured diff without `evolve_schema`; succeeds with it; `schema.evolved` event carries the diff; type conflicts still fail structurally.

**Gate 2 (after CAT-159..161):**
- Synthetic 1 GB CSV: RSS stays bounded (spool + batches), exactly **one snapshot** committed, result identical to a whole-file reference run. 413 both with and without `Content-Length`; 64 MB cap enforced for xlsx/JSON.
- A `.csv.gz` with a wrong extension ingests via magic-byte sniffing; Excel with sheet selection works; all three former dispatch sites share `core/ingestion_formats.py`.
- Partial-bad file: good rows committed, bad rows in `{table}__rejects` with reasons + locators; Shield-policied parent → rejects rows carry NULL `raw_record`; cap overflow aborts pre-commit (nothing in either table); `ingestion.rejected` event fires.

**Gate 3 (after CAT-162, 163):**
- Watermark advances on success and holds on failure; file ledger skips processed and re-processes on mtime change; overlapping `time_window` + upsert across runs → zero duplicates.
- Zombie test: hold the advisory lock from a second connection → the scheduled run **skips** with `job.skipped_concurrent`; drop the connection → next run proceeds. Stale `state_version` write is rejected (CAS).
- Live HA: two consecutive windowed pulls send explicit `start_time`/`end_time` and produce no duplicate `(entity_id, last_changed)` pairs.
- Tokens: API responses show `***` (never ciphertext); migration encrypts existing plaintext idempotently; startup fails when encrypted tokens exist without the key.

**Gate 4 (after CAT-164..166):**
- CAT-164 first: cache entries expire ≤ the ceiling; a deliberately-missed invalidation self-heals within TTL.
- DoPut E2E against MinIO + Neutron: happy path = one snapshot, Python reads what Rust wrote; auth failure, schema mismatch (structured diff in `FAILED_PRECONDITION`), and mid-stream disconnect leave **no partial commit**; unknown descriptor field rejected.
- `ingestion.completed` with `source_type: "flight"` visible in `catalyst.system.events` after a put.
- Benchmark recorded in the perf ledger: DoPut vs `POST /ingest/{ns}/{t}/parquet`, ≥5× target evaluated and reported either way.

**Gate 5 (after CAT-167, 168):**
- `mc cp` a CSV into `landing/{catalog}/{ns}/{table}/` → table updated; object lands in `processed/` with `x-amz-meta-catalyst-rows`/`-snapshot` metadata.
- Garbage file → `failed/` with reason metadata; moving it back to `landing/` re-triggers ingest. Unknown prefix/catalog → failed event, object untouched. Bad webhook secret → 401. Duplicate notification → 200, no double-ingest.
- Kill the API, drop a file, restart → the sweep catches it. Setup script is idempotent (run twice, no errors).

**Gate 6 (after CAT-169..172):**
- CAT-169 go/no-go recorded on the ticket with constraint-solve evidence, image-size and import-cost numbers. **No-go → stop Phase 6 and surface to owner; do not build the fallback unasked.**
- `sql_database` E2E: Postgres fixture → Iceberg; insert upstream rows; second run picks up **only** the new rows via upsert; state round-trips through `scheduled_jobs.state`.
- All dlt writes provably flow through `write_dataframe()` (events + rejects + cache assertions). The whole path runs on a single-node deployment with **no Reactor**.
- HA parity: dlt spec vs old executor produce equivalent tables under `(entity_id, last_changed)` (baseline = Gate 3's fixed-window output); one full scheduled dlt cycle observed in the event log; old executor deleted; migration logged per job.

## The Landing Gate — final acceptance (do not stop until this passes)

Run the whole journey on the live deployment, as a user (and an agent) would:

1. **Declare the contract.** Create `demo.sensors.readings` with identifier fields `(sensor_id, read_at)` via the schema API.
2. **Drop.** `mc cp` a gzipped CSV of sensor readings into `landing/…/readings/` → auto-ingest; object in `processed/` with row-count metadata. Drop a **revised** file re-stating half the same keys with corrected values → row count proves **upsert, not append** (no duplicates, values updated).
3. **Evolve.** Upload an Excel file adding a `battery_pct` column with `evolve_schema=true` → column exists; the same file without the flag on a fresh table copy → structured 422.
4. **Break things on purpose.** Oversize file → 413. A file with malformed rows → good rows in, bad rows queryable in `demo.sensors.readings__rejects` with reasons. Total-garbage file into the drop-zone → `failed/` with reason metadata; move it back after fixing → ingests.
5. **Fast lane.** From a `pyarrow.flight` client, DoPut 1 M+ rows into the table → single snapshot, correct count from the Python query path within the TTL, benchmark number cited.
6. **Connectors.** A dlt `sql_database` job against a seeded Postgres fixture runs on schedule; insert new upstream rows; next run ingests exactly those. The migrated HA job runs on its schedule via dlt.
7. **Soak (48 h).** Leave running: the HA dlt schedule (hourly), the drop-zone (drop a file every few hours, at least once while the API is deliberately down so the sweep proves itself), and the Fusion compaction schedule. After 48 h: **zero duplicate `(entity_id, last_changed)` pairs** in the HA table, zero objects stranded in `landing/`, zero unexplained rows in any `__rejects` table.
8. **Prove observability.** One SQL query over `catalyst.system.events` shows `ingestion.completed` events from ≥6 distinct source types (upload, bulk/server, scheduled, flight, dropzone, dlt) across the run, with row counts and durations.
9. **Close out.** All 21 tickets + every `issue` ticket completed with evidence (commit SHAs, gate outputs, benchmark numbers); ledger finalized; `POST /memories` with the demo coordinates and durable gotchas; final spec-level note on `ca722af2` summarizing the run with the soak numbers.

If any step fails: file the issue ticket, fix, re-run the step, re-verify the affected gate. **The feature is not done while any gate or any issue ticket is open.**

## Out of scope (do not build)

CDC · Kafka/Redpanda streaming · Fusion hot-tier unification into `/ingest` (analysis items 12–14, sequenced after this plan) · upsert or schema evolution **over Flight** (v2) · Avro/ORC · per-user/per-table quotas · DLQ replay UI · killable-subprocess job timeouts (advisory lock covers state correctness) · dlt's own Iceberg/filesystem destinations (choke point is non-negotiable) · an MCP "load Arrow table" tool (roadmap note only) · the dedicated scheduler-worker Deployment (named fallback — owner sign-off required).

## Known environment gotchas

- **PyIceberg has no 1.x** — correct pin is `>=0.11.1,<0.12`. Regenerate locks with `uv pip compile requirements.txt docker-extras.txt --python-version 3.11 --python-platform x86_64-unknown-linux-gnu -o constraints.txt`.
- Catalyst namespaces are strictly **two-level** (`catalog.namespace`); single-level namespaces created via the Iceberg REST API are invisible to list/exists checks.
- `core/event_types.py` is **append-only** (mirrored into the Iceberg log) — new event types are additive; follow `<noun>.<verb-past-tense>`.
- Feature flags: `get_flag()` returns `None` for missing rows ⇒ disabled; seed every new flag `FALSE` with `ON CONFLICT DO NOTHING` (`fusion_enabled` skipped this — CAT-154 fixes it; don't repeat the mistake with `dropzone_enabled`/`dlt_connectors_enabled`).
- Env-var convention is bare subsystem prefix (`INGESTION_*`), **not** `CATALYST_*` (reserved for agent/externally-facing vars).
- Scheduler jobs execute **in the API process** (`_execute_locally`, thread pool) — remember this for anything dlt- or memory-related.
- rust-flight: Shield fails **closed** on the DataFusion plane (`SHIELD_FAIL_OPEN`, default closed) — a misconfigured policy source can zero out reads while you're debugging DoPut; check it before blaming your code.
- Hadron: curl is the proven path; `Idempotency-Key` on ticket creates; memories use `body`; ignite before every session.
