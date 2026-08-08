# Data Ingestion — RUN LEDGER (Python track)

> Single source of truth for "where was I." Update before every /clear or session end.
> Resume protocol: read this file → read PROMPT.md → `GET $BASE/ignite?agent=ingestion-builder` → continue.

## Current state

- **Phase:** 1 (upsert & evolution) — CAT-157/158 promoted to ready, CAT-157 next
- **Ticket in flight:** none (about to claim CAT-157)
- **Branch:** `feat/ingestion` (based on feat/foundry-session-refresh @ 0bda30e = the live-deployed code)
- **Last commit:** b9195fe (CAT-173 fix + fusion env manifests)
- **Deployed:** api digest sha256:4435572e (= b9195fe) pinned on api/scheduler-worker/compute; UI sha256:6bd15f98 rebuilt+rolled
- **Session count:** 1 (started 2026-08-07)

## Gate status

| Gate | Status | Evidence |
|---|---|---|
| 0 | **PASSED 2026-08-08** | Events from ALL paths in catalyst.system.events: completed×{csv,bulk,bulk_merge,api,server_directory,scheduled,fusion,fusion_compaction} + failed×scheduled(4). skipped_files w/ reasons (unreadable + schema-mismatch) live-verified. 422 on modeless job create; explicit-mode job ran (2 rows). Stamp migration: 0 jobs in scope (all 4 = feature_dataset_build), idempotent, logged. fusion_enabled seeded FALSE + visible. IngestionConfig live defaults verified in-pod. Read-back counts correct (g1=5 incl. fusion compaction, sched=2). Suite 2385+33 green. |
| 1–6, Landing | not started | |

## Gate 0 live checklist (next actions, in order)

1. rsync source → compute1 (`~/catalyst-src`, remember --delete gotcha from memory: use with care)
2. **BEFORE deploying new executor**: run stamp migration against live app DB (script `scripts/stamp_scheduled_job_write_mode.py` locally against in-cluster DB via .env, or equivalent SQL w/ RETURNING via `kubectl exec supabase-db-0 psql`); capture per-job log → ticket CAT-156 + ledger (stamp is additive; old executor tolerates it)
3. Apply `docker/supabase/migrations/ingestion_phase0.sql` (fusion_enabled seed) to supabase-db
4. Build api image w/ GIT_SHA=$(git rev-parse HEAD), push, **digest-pin** api + scheduler-worker + compute (memory: rollout restart deploys OLD image on these three)
5. Rebuild UI (repo-root build context + NEXT_PUBLIC_* args per k3sdocs/dockerfiles.md) + rollout restart ui
6. Verify:
   - one ingest per path: single-file csv, bulk, merge, api, server, scheduled, fusion → `SELECT event_type, count(*) FROM catalyst.system.events WHERE event_type LIKE 'ingestion.%' GROUP BY 1` (via partition-pruned PyIceberg scan, NOT /query — CAT-146 small-file explosion)
   - directory ingest w/ one unreadable file → skipped_files in response
   - schema-mismatched file → skipped+reported, not null-filled
   - job create without write_mode → 422
   - fusion_enabled row exists; INGESTION_* env override sanity check
7. Then: transition CAT-157/158 (phase 1) to ready; claim CAT-157

## Ticket status (CAT-152..172)

| Ticket | Phase | Status | Commit | Notes |
|---|---|---|---|---|
| CAT-152 | 0.1 choke point | **completed** (in_review) | c0b8ba1 | write_dataframe(); scheduler+fusion ported; routes converted; alias deprecated |
| CAT-153 | 0.2 events | **completed** (in_review) | ba22564 | pre-write failure call sites everywhere; fusion hot-tier events |
| CAT-154 | 0.3 silent skips | **completed** (in_review) | ede3783 | read_files_to_polars shared; strict concat default; fusion_enabled seed SQL |
| CAT-155 | 0.4 IngestionConfig | **completed** (in_review) | a1dd589 | INGESTION_* env block; allowed-paths migration w/ legacy fallback |
| CAT-156 | 0.5 mode stamping | **completed** (in_review) | 803d9b7 | fallback deleted; 422 guards; stamp script (LIVE RUN PENDING at Gate 0); UI seeds modes |
| CAT-157 | 1.1 upsert | backlog | | promote after Gate 0 |
| CAT-158 | 1.2 evolution | backlog | | |
| CAT-159..161 | 2 | backlog | | |
| CAT-162..163 | 3 | backlog | | |
| CAT-164 | 4.0 cache TTL | backlog | | before 165/166 |
| CAT-165/166 | 4 track-rust | backlog | | |
| CAT-167/168 | 5 | backlog | | |
| CAT-169 | 6 spike GATE | backlog | | 170 hard-blocked on it |
| CAT-170..172 | 6 | backlog | | |

## Open issue tickets (must all be complete before Landing Gate)

- CAT-173 majority-schema reference — **COMPLETED** (b9195fe, live-verified on api 4435572e)
- **CAT-174 fusion hot tier k3s — OPEN (backlog)**: interim env fix live + in manifests; REMAINING = PVC-backed durable hot tier before the Landing soak. Complete before Landing Gate.

## Key implementation facts (for future sessions)

- Choke point: `core/ingestion.write_dataframe(catalog, table_identifier, df, mode, *, key_columns, evolve_schema, source_type, actor, job_id, files, create_if_missing, emit_events)`. Failure marks `exc._ingestion_event_published = True`; route helpers check it to avoid double-publish (`_record_ingestion_failure` in api/routes/ingestion.py, `_record_scheduled_ingestion_failure` in executors).
- `ingest_dataframe` = deprecated alias, `emit_events=False` (legacy non-ingest callers: CTAS in api/routes/query.py, serving inference_log, feature_dataset_builder — they keep old behavior).
- `read_files_to_polars(files, evolve_schema=False)` in core/scheduler/executors.py — shared directory reader, returns (df, skipped[{path,reason}]); strict schema default (first readable file = reference).
- `IngestionConfig` in config/settings.py, `get_ingestion_config()`; default_factory so env overrides apply at instantiation.
- `require_explicit_write_mode()` in api/routes/scheduler.py (create + update).
- source_type labels in events: csv/json/parquet, bulk, bulk_merge, api, server_{file|directory|api|application}, scheduled, fusion, fusion_compaction.
- publish_ingestion_event now takes mode/duration_ms/job_id/files/rejected_rows (additive).
- Event assertions in tests patch `core.ingestion.publish_ingestion_event` (choke) or `core.event_publishers.publish_ingestion_event` (lazy import sites).
- pytest: use `.venv/bin/python -m pytest` (repo venv is 3.12); CI runs tests/unit + tests/conformance only.

## Decisions taken unattended

- 2026-08-07: Spec fetch requires full UUID `ca722af2-9b18-4387-b627-a2606a893f1d` (short id → BAD_REQUEST). Saved locally as docs/ingestion/SPEC.md.
- Unknown HTTP mode strings now 400 (previously silently appended) — D4-consistent tightening.
- Query jobs with target_table also require explicit write_mode (route guard + executor) — spec says "table-writing jobs"; historical effective default for them was overwrite, stamp script stamps overwrite for both types.
- QuickScheduleRequest.write_mode made required (was default append) — UI always sends it (schedule-ingestion-dialog:266, server-source-ingestion:726); create-job-dialog seeded with explicit defaults.
- Bulk per-file failure events use table id `{ns}.{safe_table_name(filename)}`.
- Merge = one event (files=merged count); per-file parse failures inside a successful merge are response `errors` only (0.3 reporting), matching spec "one event per merge".

## Environment notes

- **STORAGE_ENCRYPTION_KEY is NOT set on the live api pod** (warning seen in-pod). Phase 3.2 (CAT-163) requires it — generate + add to catalyst-secrets + wire into api/scheduler-worker deployments BEFORE deploying 3.2 (startup fails when encrypted tokens exist without key; and without the key tokens can't encrypt).
- Fusion routes live under **/api/fusion** (not /fusion). fusion_enabled flag toggled back OFF after Gate 0; re-enable for the soak.
- Scheduled jobs execute on the **scheduler-worker** pod (server-side files must exist THERE, not on api pod). run-now endpoint = POST /scheduler/jobs/{id}/trigger.
- Gate 0 test artifacts: gate0.demo.{g1,merged,apidata,serverdata,serverdata2,sched} tables left in lake (useful for Phase 1 upsert tests); job gate0-sched (2fc76e4f) PAUSED; fusion table record d54927aa for gate0.demo.g1 still registered (hot tier /tmp/fusion, drained).
- claude@splittingatom.com account CAN toggle feature flags + create jobs (no admin needed so far).

- CAT-149 in_progress by another agent (scheduler-worker env fix) — DO NOT TOUCH; relevant to Phase 3/6 live testing.
- Pre-existing failures not mine: ui health-monitor-api.test.ts tsc errors (pre-date branch).

## Soak tracking (Landing Gate step 7)

Not started.
