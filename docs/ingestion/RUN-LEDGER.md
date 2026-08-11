# Data Ingestion — RUN LEDGER (Python track)

> Single source of truth for "where was I." Update before every /clear or session end.
> Resume protocol: read this file → read PROMPT.md → `GET $BASE/ignite?agent=ingestion-builder` → continue.

## Current state

- **Phase:** 4 — CAT-164 DONE; **track split now allowed (D16). Next: CAT-165 (Rust DoPut) — solo default order 165→166→167/168→169+. Rust track keeps RUN-LEDGER-RUST.md.**
- **Ticket in flight:** none (claim CAT-165 next; read rust-flight/src/flight/server.rs:347 do_put stub first)
- **Branch:** `feat/ingestion` (based on feat/foundry-session-refresh @ 0bda30e = the live-deployed code)
- **Last commit:** watermark-coercion fix (git log HEAD)
- **Deployed:** api digest sha256:a19607b6 pinned on api/scheduler-worker/compute (Gate 3 build); STORAGE_ENCRYPTION_KEY provisioned in catalyst-secrets + both deployments + manifests
- **Session count:** 2 (2026-08-07/08)
- **After CAT-164:** track split allowed (D16) — CAT-165/166 (track-rust) vs Phase 5 (CAT-167/168). Solo default: 164 → 165/166 → 167/168 → 169+

## Gate status

| Gate | Status | Evidence |
|---|---|---|
| 0 | **PASSED 2026-08-08** | Events from ALL paths in catalyst.system.events: completed×{csv,bulk,bulk_merge,api,server_directory,scheduled,fusion,fusion_compaction} + failed×scheduled(4). skipped_files w/ reasons (unreadable + schema-mismatch) live-verified. 422 on modeless job create; explicit-mode job ran (2 rows). Stamp migration: 0 jobs in scope (all 4 = feature_dataset_build), idempotent, logged. fusion_enabled seeded FALSE + visible. IngestionConfig live defaults verified in-pod. Read-back counts correct (g1=5 incl. fusion compaction, sched=2). Suite 2385+33 green. |
| 1 | **PASSED 2026-08-08** | Identifier fields via PUT /tables/{ns}/{t}/schema/identifier-fields (auto-promotes null-free optional cols to required); keyless upsert 422 without them, works with them; explicit key_columns override live-verified; keyless upsert run1 (1 upd,1 ins) run2 (0,0) — idempotent; NULL-key JSON → 422 naming cols+counts; partition non-alignment warning in response (gate0.demo.parted); SCHEDULED upsert run1 (1 upd,1 ins) + run2 same data (0,0) → 3 rows 3 distinct keys ZERO DUPES (headline); evolution: 422 structured diff without flag, battery_pct added with flag, schema.evolved event w/ diff verified in catalyst.system.events; type conflicts fail structurally. 4 live-found defects fixed same-session (CAT-175/176/177 + pre-existing pyiceberg upsert-projection gap workaround). |
| 2 | **PASSED 2026-08-08** | 1GB CSV/30M rows in 38.3s: RSS 928MB→peak 2.52GB (Δ≈1.6× file, spool on disk, no OOM on 6Gi pod), EXACTLY 1 snapshot, count exact. 413 both ways live (declared CL early + chunked hard-stop), limits quoted. .csv.gz wrong-ext sniffed+ingested; Excel preview sheet_name + bulk xlsx auto-create live; fastexcel pinned. Rejects: partial-bad CSV → good in/bad queryable w/ reason+raw+locator; D6 masked customers → NULL raw_record; cap overflow 10,001 → 422 + ZERO rows written; ingestion.rejected in event log w/ persist flag. 3 live bugs found+fixed same-session (gz spool mode, Shield-401 D6 lookup → app-DB read, locator fallback). Suite 2460 green. |
| 3 | **PASSED 2026-08-08** | time_window+upsert: overlapping runs → 0 dupes (4 rows/4 keys), explicit /api/history/period/{start}?end_time= in mock-HA request log, window_end CAS-advanced. file_ledger: skip/all-current-noop/mtime-reprocess. watermark: advance+strictly-greater filter (backdated row filtered), holds on failure. D8 zombie: lock held → skipped+job.skipped_concurrent event; backend terminated → lock freed (pg_locks 0) → run proceeds; CAS stale UPDATE 0. Tokens: v1:gcm1: ciphertext in DB, *** via API, idempotent migration (0 plaintext existed). 3 live-found fixes (CAT-178 HA string→naive-UTC datetimes; watermark ISO-vs-temporal coercion; setsid for pod-background procs). |
| 4–6, Landing | not started | |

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
| CAT-157 | 1.1 upsert | **completed** | d50c97f | WriteResult; identifier-fields API; keys D1; dedupe keep-last |
| CAT-158 | 1.2 evolution | **completed** | b397b74 | add_column-only evolution; SchemaDriftError 422; schema.evolved on events:schema |
| CAT-159 | 2.1 limits/streaming | **completed** | 72aa561 | core/ingestion_uploads.py; 7 read sites replaced; aggregate cap; 1-snapshot AC via zero-copy concat (multi-append txn = N snapshots, verified) |
| CAT-160 | 2.2 formats | **completed** | 89560db | core/ingestion_formats.py; fastexcel 0.20.2 pinned (uv-compiled constraints); /excel endpoint; gz+sniffing; json-array capped decode |
| CAT-161 | 2.3 rejects | **completed** | 91f5b18 (+fb87bc3 D6 DB-lookup fix) | scope note: cast failures remain structural 422; parse+NULL-key capture shipped |
| CAT-162 | 3.1 incremental state | **completed** | 1fe4989 (+watermark fix) | core/scheduler/incremental.py; job.skipped_concurrent event; HA windows |
| CAT-163 | 3.2 token encryption | **completed** | 580f9d5 | core/ingestion_secrets.py; Job.config serializer masks; startup key check; scripts/encrypt_connector_tokens.py |
| CAT-164 | 4.0 cache TTL | **completed** | e588f84 | 30s TTL verified + 60s ceiling clamp |
| CAT-165/166 | 4 track-rust | ready | | DoPut append-v1, strict schema (D10), HTTP events/invalidation (D11) |
| CAT-167/168 | 5 | ready | | drop-zone; CAT-174 fusion PVC still open — do before soak |
| CAT-169 | 6 spike GATE | backlog | | 170 hard-blocked on it |
| CAT-170..172 | 6 | backlog | | |

## Open issue tickets (must all be complete before Landing Gate)

- CAT-173 majority-schema reference — **COMPLETED** (b9195fe)
- **CAT-174 fusion hot tier k3s — OPEN (backlog)**: interim env fix live + in manifests; REMAINING = PVC-backed durable hot tier before the Landing soak. Complete before Landing Gate.
- CAT-175 upsert key nullability — **COMPLETED** (2a87c1a)
- CAT-176 evolution vs identifier fields — **COMPLETED** (b397b74)
- CAT-177 scheduler CSV timestamps — **COMPLETED** (522717d)
- CAT-178 HA string timestamps — **COMPLETED** (1acc14a + naive-UTC follow-up)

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

## Phase 3 implementation facts

- `core/scheduler/incremental.py`: try_job_lock (session-scoped, job-UUID→int64 key, FAIL-OPEN on lock-conn errors), read_job_state/cas_update_job_state, build_time_window, filter_file_ledger/ledger_entries_for, apply_watermark_filter (coerces ISO strings for temporal cols)/advance_watermark. tasks._execute_locally wraps in the lock → skip publishes job.skipped_concurrent.
- `core/ingestion_secrets.py`: encrypt_token/decrypt_token (v1:gcm1:...), resolve_app_token, encrypt_config_tokens (raw /scheduler/jobs path), mask via Job.config @field_serializer (serialization-only — in-process sees real values), wrap_secret/resolve_secrets ({__enc__}) for dlt, verify_startup_key_presence in api startup.
- **Live-test gotchas:** background procs in pods need `setsid nohup ... < /dev/null` (kubectl exec background dies with session); mock HA server /tmp/mock_ha.py on compute1 (copy to worker pod + setsid start; logs requests to /tmp/ha_requests.log in pod); scripts/ NOT in docker image (kubectl cp to run); worker-pod /tmp wiped on every deploy (recreate test files + mock).
- **HA soak dependency:** NO real Home Assistant credentials available — Landing Gate HA schedule needs owner-provided HA URL/token OR uses the mock-HA windowed job (protocol-faithful). ASK OWNER at soak setup.
- Gate 3 artifacts: jobs gate3-hawin (38703723, PAUSED), gate3-ledger (0163c258), gate3-watermark; tables gate0.demo.{hawin,ledgertest,wmtest}.
- STORAGE_ENCRYPTION_KEY: urlsafe-b64 32B in catalyst-secrets (Fernet-compatible — storage repo shares it; its decrypt falls back to plaintext-as-is so pre-existing plaintext S3 creds still work). NEVER remove while ciphertext exists.

## Phase 2 implementation facts

- `core/ingestion_uploads.py`: spool_upload (1MB chunks, 64MB spill, UploadTooLargeError→413), check_content_length (request header, +1MB slack), read_spooled_table (open_csv/iter_batches/chunked-NDJSON/IPC → pa.Table.from_batches = zero-copy). NON_STREAMABLE_MAX_MB=64.
- `core/ingestion_formats.py`: detect_format(filename, 64-byte sample) → (fmt, gz); read_stream_auto = single dispatch used by _decode_upload (routes), bulk/merge/preview loops, scheduler _read_single_file (arrow→pl.from_arrow). Excel = fastexcel, sheet_name; json_array whole-decode capped; unknown ext w/o content signal → ValueError (no CSV fallback).
- Rejects: core/ingestion_rejects.py — RejectCollector→write_dataframe(rejects=...); NULL-key split relaxes D3 when collector present; D6 masking lookup reads data_policies from APP DB directly (Shield HTTP /policies needs a user token — 401s from system contexts); persist = main-first, downgrade-to-warning; ingestion.rejected event (additive). Routes: _make_collector/_reject_cap_response; cap → 422 with count+20 reasons.
- Gate 2 test artifacts live: gate0.demo.{bigtest(30M rows),customers(+__rejects),r1__rejects,g2,xltest-absent}; capfile/partial CSVs in scratchpad.
- xlsxwriter is a TEST-only dep (installed in local venv, NOT in requirements) — used to synthesize xlsx fixtures.
- uv compile cmd used: `uv pip compile requirements.txt docker-extras.txt --python-version 3.11 --python-platform x86_64-unknown-linux-gnu -o constraints.txt`.

## Phase 1 implementation facts

- Upsert: `_resolve_upsert_keys` (explicit > sorted identifier fields > UpsertKeyError), `_validate_upsert_frame` (missing cols + D3 NULLs), `_dedupe_keep_last` (polars row-index take, arrow schema preserved), `_align_key_nullability` + `_align_required_nullability` (CAT-175/176: parser frames all-optional vs required cols — cast when null-free, all modes), `_partition_alignment_warning` (D2).
- Evolution: `_evolve_table_schema` uses update.add_column per NEW column only (union_by_name downgrades required→optional — never use it here); post-evolution upsert uses `_merge_via_delete_append` (single txn) because pyiceberg 0.11 upsert can't project fresh columns from pre-evolution files.
- SchemaDriftError.to_detail() = structured 422 payload; UpsertKeyError = string 422. Both bypass failure events at choke (client errors); route helpers still record them.
- Identifier fields: Catalog.set_identifier_fields promotes optional→required gated on IsNull scan count == 0; GET/PUT/DELETE routes on /tables/{ns}/{t}/schema/identifier-fields; audit op UPDATE_TABLE.
- write_dataframe returns WriteResult(rows, mode, warnings, rows_updated, rows_inserted) — alias returns .rows int.
- **Deploy gotcha:** extract image digest with `sudo docker inspect --format='{{index .RepoDigests 0}}' localhost:30500/catalyst/api:latest` — awk-parsing the push output once produced an empty digest → InvalidImageName pods (old pods kept serving; re-set image fixed it).
- pyarrow CSV: empty strings are NOT nulls (D3 can't catch "" keys); test NULL keys via JSON.
- Existing file overwrite hazard: tests/unit/test_schema_evolution.py already existed (manual column API tests) — my ingest tests live in test_ingest_schema_evolution.py. CHECK before Write-ing new test files.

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
