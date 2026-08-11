---
type: plan
date: 2026-08-07
status: agreed
version: "0.2"
project: catalyst
tags: [catalyst, ingestion, iceberg, upsert, streaming, arrow-flight, dlt, connectors, implementation-plan]
---

# Data Ingestion — Implementation Plan

> Implements recommendations **1–11** of [[02 - Data Ingestion]] (quick wins 1–8 + strategic bets 9–11). Grounded in `SplittingAtom/CatalystPlatform` @ `0bda30e` (verified 2026-08-07 by direct code inspection of the local checkout at `~/Documents/Code/CatalystPlatform`; the analysis was done @ `e33648b` and re-verified against HEAD — see [[#Verified Ground Truth]] for what changed). CDC, hot-tier unification, and Kafka/Redpanda streaming (analysis items 12–14) are **out of scope** and sequenced after this plan.
>
> **Status: agreed.** All open decisions were resolved in a grill-me design interview on 2026-08-07 (17 decisions, logged in [[#Decision Log]]). This version supersedes the 2026-08-07 draft.

## Executive Summary

Catalyst's ingestion is broad but shallow: fifteen HTTP entry points, but every one is single-process, whole-file-in-memory, and append/overwrite-only. This plan turns ingestion into a hardened subsystem in six phases over roughly one quarter: **(0)** collapse the three duplicate write paths into one choke point and make every path observable, **(1)** ship `mode=upsert` and opt-in schema evolution — PyIceberg 0.11.1 is already pinned, so this is call-site work, not an upgrade, **(2)** bound memory with size limits + batched reads, add Excel/gzip formats, and capture rejected rows instead of silently dropping them, **(3)** give scheduled jobs incremental state (watermarks, file ledgers, parameterized time windows) and encrypt connector tokens, **(4)** implement **Arrow Flight DoPut** on the Rust data plane — the strategic differentiator, **(5)** S3 drop-zone auto-ingest via MinIO bucket notifications, and **(6)** embed **dlt** as the connector engine so Catalyst gets hundreds of battle-tested sources instead of hand-written connectors.

## Goal

At the end of this plan:

- **One write path.** Every ingest — upload, bulk, API pull, server file, scheduled, drop-zone, Flight — funnels through a single `core/ingestion.write_dataframe()` supporting `append | overwrite | upsert`, with cache invalidation and event publication guaranteed at the choke point.
- **No unbounded memory.** Uploads are size-capped and read in batches; a 2 GB CSV no longer means 4 GB of API-pod RSS.
- **No silent data loss.** Bad rows land in a `{table}__rejects` dead-letter table with reasons; unreadable files are logged and reported, never skipped.
- **Recurring ingestion is incremental and idempotent.** Scheduled jobs track watermarks and processed files; re-runs don't duplicate.
- **A fast path exists.** `DoPut` on the Rust Flight server gives agents and engines a zero-copy ingest lane the multipart route can never match.
- **Connectors are a library, not a hand-rolled `if`.** dlt provides sources; Catalyst provides the Iceberg destination, scheduling, and governance.

## Verified Ground Truth

What the plan builds on, verified @ `0bda30e` (2026-08-07). Deltas from the July analysis are marked **Δ**.

- `core/ingestion.py:ingest_dataframe()` (`:69-98`) dispatches only `table.overwrite(df)` / `table.append(df)`; `OverwriteMode = Literal["append", "overwrite"]` (`:14`). No upsert, delete-where, or dedup anywhere.
- **Δ PyIceberg is now `0.11.1`** (`requirements.txt:5`, `constraints.txt:193`). `table.upsert()` (pyiceberg `table/__init__.py:756`), `delete()` (`:655`), `add_files()` (`:906`), and `dynamic_partition_overwrite()` (`:531`) are all available today. **No upgrade ticket needed** — the gap is purely that we never call them.
- **Three duplicate write paths**: (a) `core/ingestion.ingest_dataframe()`; (b) the HTTP router, which imports it; (c) `core/scheduler/executors.py:_write_results_to_table()` (`:462`) which re-implements append/overwrite inline and **skips the cache invalidation** added at `core/ingestion.py:96` — scheduled ingests can leave readers on a stale cached snapshot. A latent correctness bug independent of new features.
- **Whole-file reads, no limits**: seven `await file.read()` sites in `api/routes/ingestion.py` (lines 290, 333, 372, 410, 480, 616, 731). `/ingest/bulk/merge` additionally accumulates all decoded tables before `pa.concat_tables` (`:638`) — peak memory ≈ 2× the sum of uploads. No `Content-Length` check, no middleware limit, no ingress `proxy-body-size` annotation anywhere in the repo.
- **Δ The `logger` NameError is fixed** (commit `91904be`). Analysis item 3's bug half is done; the Event Hub half is not (next bullet).
- **Events fire on 3 of ~12 paths**: `publish_ingestion_event()` (`core/event_publishers.py:88-122`, stream `events:ingestion`) is called only from the single-file csv/json/parquet handlers (`api/routes/ingestion.py:343-429`). Bulk, bulk/merge, API pull, server, **all scheduled runs**, and Fusion ingest/compaction publish nothing.
- **Δ Event Hub Evolution shipped**: `events:all` firehose (`core/event_hub.py:42`), drain to Iceberg `catalyst.system.events` (`core/event_log.py`), and the MCP server (`mcp_server/server.py`, incl. `query_event_log`) all exist. Ingestion events published via the existing helper land in the durable log automatically — **this plan adds call sites, not plumbing**. `core/event_types.py:6`: the type registry is append-only (mirrored into the Iceberg log), so new event types must be additive.
- **Schema drift**: no ingest path invokes evolution; `union_by_name` appears nowhere. A full manual column API already exists (`api/routes/tables.py:485-850`) wired to `catalog.update_schema()` — the primitives are there.
- **Silent skips in two places**: `api/routes/ingestion.py:1163-1169` (directory ingest: `except Exception: continue`, comment says "Log warning" but nothing is logged) and `core/scheduler/executors.py:595` (scheduled directory path). Also `pl.concat(dataframes, how="diagonal")` (`:1175`) silently null-fills schema mismatches. No dead-letter capture anywhere.
- **Formats**: CSV, JSON, NDJSON/JSONL, Parquet, plus Arrow IPC in preview/bulk only (`_read_arrow_ipc`, `api/routes/ingestion.py:61-70`). No Excel, Avro, ORC, or compressed variants; dispatch is extension-string matching duplicated in **three places** (`:1112`, `:482-493`/`:618-629`, `core/scheduler/executors.py:571`). No Excel dependency in the venv — `pl.read_excel()` would raise `ModuleNotFoundError`.
- **Scheduled jobs**: `scheduled_jobs.config JSONB` (`docker/supabase/init/01-catalyst-app-schema.sql:632`) holds connector config; **no per-job state column, no watermark/cursor anywhere** (repo-wide grep clean). The Home Assistant connector calls `/api/history/period` with **no query parameters** (`core/scheduler/executors.py:796-800`) — the 24 h window is HA's server-side default, not our code. `app_token` is written plaintext into config JSON (`models/scheduler.py:716`) and read back at `executors.py:672`.
- **Crypto utilities already exist**: Fernet (`core/storage_repository.py:87-111`, `STORAGE_ENCRYPTION_KEY`) and AES-GCM (`core/compute/env_crypto.py:25,93`); `cryptography==49.0.0` pinned. Reuse, don't add.
- **Scheduler**: APScheduler poll loop → hand-rolled Postgres broker (`dramatiq_queue`, `core/scheduler/broker.py`) → worker pools. Exponential backoff exists (`scheduled_at = NOW() + INTERVAL '1 second' * POWER(2, retries + 1)`, `broker.py:223-238`); exhausted messages are tombstoned in place — **no DLQ, no replay**. Local execution runs in-process (`tasks.py:88-114`); Reactor dispatch exists (`tasks.py:227`).
- **rust-flight**: `do_put` returns `unimplemented` (`rust-flight/src/flight/server.rs:347-353`), as does `do_exchange`. Implemented: `handshake`, `list_flights`, `get_flight_info`, `do_get` (SQL ticket → DataFusion → Shield column masking → IPC stream), `do_action` (healthcheck, list_catalogs). Bearer auth on every method, token forwarded to the catalog REST API.
- **Fusion hot tier**: `POST /fusion/tables/{id}/ingest` (JSON rows → DuckDB WAL), compaction does a blind `iceberg_table.append(arrow_table)` then truncates (`core/fusion_compaction.py:71-76`) — re-ingesting the same key duplicates in the cold tier. Not wired into `/ingest/*` at all. Flag `fusion_enabled` is checked but **never seeded** (the only unseeded flag — don't copy that).
- **No event-driven ingest, no dlt, no connector framework**: zero hits for bucket notifications or `dlt`; Home Assistant is a hard-coded `if app_name == "home_assistant"` (`core/scheduler/executors.py:692-695`). The application path deliberately skips SSRF validation (`:681-683`, trusted local URLs).
- **Config conventions**: plain dataclasses in `config/settings.py`, env vars use bare subsystem prefixes (`FUSION_*`, `EVENT_LOG_*`) — **not** `CATALYST_*` (reserved for agent/externally-facing vars; `CATALYST_ALLOWED_INGESTION_PATHS` at `core/scheduler/executors.py:27` is the stray outlier). Feature flags: Postgres `feature_flags` via `ConfigRepository.get_flag()`, seeded `FALSE` with `ON CONFLICT DO NOTHING`.

## Design Principles

1. **One choke point.** Mirror the Event Hub pattern (`EventHub.publish()` is the only XADD): `write_dataframe()` becomes the only place Catalyst commits data to Iceberg tables from ingest paths. Cache invalidation, events, metrics, and rejects live there once.
2. **Additive API.** Every new capability is an opt-in parameter or feature flag; existing callers see identical behavior. New event types are additive (append-only registry).
3. **Reuse the platform.** Crypto from `core/compute/env_crypto.py`; events via the shipped Event Hub; scheduling via the existing broker; dlt rather than hand-rolled connectors; iceberg-rust rather than a custom commit protocol.
4. **Idempotency before throughput.** Incremental state and dedup keys land (Phases 1–3) before the fast paths (Phases 4–5) can amplify mistakes.

---

## Phase 0 — One Write Path & Full Observability (2–3 days)

Ship first; everything later hangs off the choke point. Covers analysis item **3** (its remaining half) plus drive-by correctness fixes.

### 0.1 `write_dataframe()` choke point
- Rename/extend `core/ingestion.ingest_dataframe()` → `write_dataframe(catalog, table_identifier, df, mode, *, key_columns=None, evolve_schema=False, source_type, actor=None)`; keep `ingest_dataframe` as a thin deprecated alias.
- Fold in, at the choke point: Iceberg write dispatch, `catalog.invalidate_table_cache()` (today skipped by the scheduler path), Prometheus `INGESTION_TOTAL`, and `publish_ingestion_event()` (fire-and-forget, same fail-safe pattern as today).
- Port `core/scheduler/executors.py:_write_results_to_table()` (`:462`) to call it — **fixes the stale-cache bug for scheduled ingests**.
- Port the Fusion compaction write (`core/fusion_compaction.py:71-76`) to call it (mode stays `append` until Phase 1 adds upsert support there).
- Tests: all three former paths produce identical commits; cache invalidated on the scheduler path; alias emits a deprecation warning.

### 0.2 Event coverage on every path
- Add `publish_ingestion_event(INGESTION_COMPLETED | INGESTION_FAILED)` call sites for: `/ingest/bulk` (per file), `/ingest/bulk/merge` (one event), `/ingest/{ns}/{t}/api`, `/ingest/server/{ns}/{t}`, scheduled ingestion (`execute_ingestion_job`, `executors.py:276`), Fusion ingest (`api/routes/fusion.py:233`) and compaction. With 0.1, new paths get this for free; this task covers the paths that fail before reaching the choke point (parse errors, download errors).
- Event `data` payload: `rows`, `files`, `mode`, `source_type`, `duration_ms`, `job_id` (scheduled), `rejected_rows` (Phase 2). Events flow into `catalyst.system.events` automatically — agents can `SELECT * FROM catalyst.system.events WHERE event_type LIKE 'ingestion.%'`.
- Tests: one publication assertion per path; failure events carry the error string.

### 0.3 Kill the silent skips
- `api/routes/ingestion.py:1163-1169` and `core/scheduler/executors.py:595`: log a warning with file path + error, count skips, and return `skipped_files: [{path, reason}]` in the response / job output. (Phase 2.3 upgrades this to dead-letter capture; logging lands now because it's one line.)
- Replace `pl.concat(how="diagonal")` null-filling with explicit behavior: default `strict` (mismatched file → skipped_files), `diagonal` only when `evolve_schema=true`.
- Drive-by: seed the missing `fusion_enabled` flag row; migrate the stray `CATALYST_ALLOWED_INGESTION_PATHS` into the new `IngestionConfig` (keep the old env var as fallback).

### 0.4 `IngestionConfig` settings block
- New dataclass in `config/settings.py` following `FusionConfig`/`EventLogConfig` conventions, env prefix `INGESTION_*`:

| Env var | Default | Used by |
|---|---|---|
| `INGESTION_MAX_UPLOAD_MB` | `512` | Phase 2.1 *(D5)* |
| `INGESTION_MAX_REQUEST_MB` | `2048` | Phase 2.1 bulk aggregate *(D5)* |
| `INGESTION_BATCH_ROWS` | `100_000` | Phase 2.1 |
| `INGESTION_ALLOWED_PATHS` | `/data,/var/catalyst/data,/tmp` | migrated from `CATALYST_ALLOWED_INGESTION_PATHS` |
| `INGESTION_REJECTS_ENABLED` | `true` | Phase 2.3 |
| `INGESTION_REJECTS_MAX_ROWS` | `10_000` | Phase 2.3 *(D7)* |
| `INGESTION_DROPZONE_BUCKET` | `catalyst-landing` | Phase 5 *(D12)* |
| `INGESTION_DROPZONE_SECRET` | — | Phase 5 |

No `INGESTION_TOKEN_ENC_KEY` — connector tokens encrypt under the existing `STORAGE_ENCRYPTION_KEY` *(D9)*.

### 0.5 Kill the implicit scheduler mode *(D4)*
- One-time migration stamps the resolved effective mode (`write_mode: "overwrite"`) explicitly into every existing job's config JSON — bit-identical behavior, logged per job touched (audit trail of who relied on the implicit default).
- From Phase 1, job create/update **requires** an explicit mode (422 without); the executor's `config.get("write_mode", "overwrite")` fallback is deleted outright. No deprecation window — there are no unknown external callers to protect; ambiguity dies in one phase.

---

## Phase 1 — Write Semantics: Upsert & Schema Evolution (3–5 days)

Analysis items **1** and **4**. The highest-value change in the plan; pure call-site work on PyIceberg 0.11.1.

### 1.1 `mode=upsert` (analysis #1)
- Extend the mode literal: `WriteMode = Literal["append", "overwrite", "upsert"]`.
- **Keys live on the table** *(D1)*: Iceberg *identifier fields* (`identifier-field-ids`) are the durable authority. Add set/clear-identifier-fields to the existing schema API (`api/routes/tables.py`); `mode=upsert` with no `key_columns` uses the table's identifier fields (PyIceberg's default) and 422s if none are declared; explicit `key_columns` wins per request. Scheduled jobs, drop-zone, and dlt all resolve keys from the table — no keys copied into job configs to drift.
- **Partition alignment** *(D2)*: when the table is partitioned and no join column appears in the partition spec, warn-but-proceed — warning delivered in the response/job output (once per job on schedules), not just a log. Requiring alignment would break the common case (day-partitioned table, natural-key upsert); partition-scoped upsert is a future optimization, not a v1 gate.
- **NULL keys** *(D3)*: a NULL in any key column fails the whole request (422, offending columns + row count) in Phase 1. Phase 2.3 relaxes this to reject-into-`__rejects` — strictly gentler, no caller breaks. Never silently drop.
- Implementation: `table.upsert(df, join_cols=key_columns)` at the choke point. Pre-dedupe the incoming batch on `key_columns` (keep last) — PyIceberg upsert requires unique join keys within the source frame.
- Surface `mode=upsert` + `key_columns` on: single-file csv/json/parquet, `/ingest/bulk`, `/ingest/bulk/merge`, `/ingest/api`, `/ingest/server`, `/ingest/schedule` (persisted in job config), and CTAS append (`POST /query/ctas`) is **excluded** — CTAS keeps its own semantics.
- **Mode defaults**: resolved by Phase 0.5 *(D4)* — by the time upsert lands, every job carries an explicit mode and create/update requires one; HTTP single-file paths keep their `append` default (unchanged, documented).
- Tests: insert-only, update-only, mixed batches; composite keys; NULL-key rejection; duplicate-key-in-batch dedupe; scheduled upsert across two runs produces no duplicates (the analysis's headline failure mode).

### 1.2 Opt-in auto schema evolution (analysis #4)
- `evolve_schema: bool = false` on the same endpoints + job config. When set and the incoming Arrow schema has columns unknown to the table: `with table.update_schema() as update: update.union_by_name(incoming_schema)` before the write. New columns only — type widening beyond PyIceberg's built-in promotion rules, renames, and drops remain the manual column API's job (`api/routes/tables.py`).
- When **not** set (default), a drifted schema returns a structured 422: which columns are new/missing/retyped, plus a hint to retry with `evolve_schema=true` — replacing today's raw PyIceberg exception.
- Publish `schema.evolved` (new additive event type, stream `events:storage`) with the column diff when evolution fires.
- Tests: new-column append with/without flag; type-conflict still fails with the structured error; evolution + upsert in one call.

---

## Phase 2 — Bounded Memory, Formats & Dead Letters (1–1.5 weeks)

Analysis items **2**, **5**, **7**.

### 2.1 Size limits + batched reads (analysis #2)
- **Limits** *(D5)*: `INGESTION_MAX_UPLOAD_MB` (512) per file, enforced two ways — reject early on `Content-Length` when present (413 with the limit in the message), hard-stop while streaming when absent. `/ingest/bulk*` additionally enforces `INGESTION_MAX_REQUEST_MB` (2048) as the aggregate cap — the number that actually protects the pod, since `bulk/merge` must eventually hold the concatenated table. Non-streamable formats (Excel, single-document JSON) get a **hardcoded 64 MB** cap — whole-file decode is inherent there and a 64 MB xlsx is already enormous. No per-user/per-table quotas this plan — env vars give a single operator all the control that matters today.
- **Streamed reads**: replace `await file.read()` with chunked copy into a `SpooledTemporaryFile` (spill threshold ~64 MB), then batched decode:
  - CSV → `pyarrow.csv.open_csv` (streaming reader), batches of `INGESTION_BATCH_ROWS`
  - Parquet → `pyarrow.parquet.ParquetFile.iter_batches`
  - NDJSON → chunked line reads → `pa.json.read_json` per chunk
  - JSON (single document) and Excel: whole-file decode is inherent to the format — size limit is the protection; document this.
- **One commit per request**: accumulate batches through a single PyIceberg transaction (`table.transaction()` append per batch, one commit) so batching doesn't recreate the small-files problem. For `upsert`, batches accumulate to a capped buffer then one `upsert()` call — upsert on 100 K-row batches with a 512 MB cap is bounded by construction.
- Fix `bulk/merge` accumulation: stream each file to spool, concat lazily, or fail fast when the combined size exceeds the cap.
- Also correct `docs/ingestion.md`'s false claim that "large files are processed in batches" — after this phase it's true; until then the docs lie.
- Tests: 413 on oversize (with and without Content-Length); RSS stays bounded on a synthetic 1 GB CSV (spool + batches); single snapshot per request; batched vs whole-file results identical.

### 2.2 Excel + compressed formats, unified dispatch (analysis #5)
- New `core/ingestion_formats.py`: single format-detection + reader module (extension **and** magic-byte sniffing) used by all three current dispatch sites (HTTP single/bulk, server path, scheduler path). Deletes the triplicated `endswith` chains.
- **Excel**: add `fastexcel` dependency (Calamine-based, fastest Rust reader; feeds `pl.read_excel`). `.xlsx`/`.xls` on single-file, bulk, server, and preview endpoints; `sheet_name` optional param (default: first sheet).
- **Compressed**: `.csv.gz`, `.json.gz`, `.ndjson.gz`, `.jsonl.gz` via gzip magic-byte detection wrapping the streaming readers (pyarrow's CSV reader takes a decompressing stream — composes with 2.1).
- Explicitly deferred: Avro, ORC (no demonstrated demand from the self-service audience; revisit with connector telemetry).
- Tests: sniffing (right reader on wrong extension); gz round-trips through the batched path; Excel multi-sheet + type inference; all three former dispatch sites share one code path.

### 2.3 Dead-letter rows (analysis #7)
- Row-level failures (parse errors, cast failures, NULL upsert keys) no longer fail the whole file or vanish: rejected rows land in `{namespace}.{table}__rejects` — auto-created on first reject via the choke point, schema: `rejected_at`, `source_type`, `job_id`, `reject_reason`, `raw_record` (JSON string ≤64 KB, **nullable**), `row_locator` (row index / byte offset in source), `source_file`.
- **Shield governance** *(D6)*: if the parent table has any Shield masking policy, rejects are **metadata-only** — `raw_record` is never persisted (counts, reasons, and locators are; the row is findable in the source file). Masking the payload was rejected as false security (a malformed row smears masked values across field boundaries — a "masked" reject that leaks is worse than none); disabling capture was rejected because the accounting isn't sensitive. One cached policy lookup per ingest at the choke point.
- **Cap & atomicity** *(D7)*: exceeding `INGESTION_REJECTS_MAX_ROWS` aborts the **entire request pre-commit** — nothing lands in either table (batches accumulate in one transaction, so abort is clean, not a rollback); 422 carries the count + first ~20 distinct reasons. Past 10 k rejects it's a wrong file, not bad rows — partial-committing garbage is worse than clean failure. Commit order: **main table first, rejects second**; a rejects-commit failure downgrades to a loud warning (`rejects_persist_failed: true` in response and on the `ingestion.rejected` event — counts survive in memory, so accounting is never lost), never a request failure. No compensating deletes; recovery is re-run (idempotent post-Phase-3).
- File-level failures (unreadable file in a directory) stay in `skipped_files` (0.3) — they're operational, not data.
- Publish `ingestion.rejected` (additive event type) when a request produces rejects — agents can subscribe and triage.
- Tests: partial-file ingest (good rows in, bad rows in rejects); cap behavior; rejects table schema stability; upsert NULL-key routing.

---

## Phase 3 — Reliable Recurring Ingestion (1 week)

Analysis items **6** and **8**. Makes schedules trustworthy before the fast paths multiply volume.

### 3.1 Incremental state for schedules (analysis #6)
- Migration: `ALTER TABLE scheduled_jobs ADD COLUMN state JSONB NOT NULL DEFAULT '{}', ADD COLUMN state_version INT NOT NULL DEFAULT 0` + repository accessors.
- **Single-runner is made real, not assumed** *(D8)*: the broker's stuck-message recovery can requeue a job whose local thread is still running (`future.cancel()` can't stop a running thread) — two live executions means racing watermarks. Fix: (a) each run wraps in `pg_try_advisory_lock(job_id)` — not available → skip with a `job.skipped_concurrent` log/event. Session-scoped locks give zombie semantics for free: a hung thread keeps its connection (lock correctly held), a dead pod drops it (lock self-releases) — no lease tables, no heartbeats. (b) State writes CAS on `state_version` (`... WHERE id = :id AND state_version = :read_version`); zero rows → a conflicting writer won, log and do **not** advance (data writes are upsert-idempotent, so worst case is a re-read window Phase 3 already tolerates). ~30 lines, no new infrastructure; killable-subprocess execution is a someday-improvement, not a dependency.
- Three incremental strategies, declared in job config as `incremental: {strategy, ...}`:

| Strategy | Config | State kept | Semantics |
|---|---|---|---|
| `watermark` | `column`, optional `initial` | `high_watermark` | API/query sources: fetch `> high_watermark`, update after successful commit |
| `file_ledger` | — | `processed: {path: {mtime, size, etag}}` | Directory/drop-zone sources: skip already-processed files; re-process on mtime/size change |
| `time_window` | `window_seconds`, `overlap_seconds` | `window_end` | Time-series pulls: explicit `[window_end − overlap, now]`, advance on success |

- **State advances only after the Iceberg commit succeeds** — a failed run re-reads the same window/files. Combined with `mode=upsert` + `key_columns` (Phase 1), retries and overlap windows become idempotent: *this pairing is the fix for the analysis's "scheduled pull duplicates" headline*.
- **Home Assistant fix**: history pulls send explicit `start_time`/`end_time` query params from the `time_window` strategy instead of relying on HA's server-side 24 h default (`core/scheduler/executors.py:796-800`), with `overlap_seconds` for late-arriving events and upsert on `entity_id, last_changed`.
- Directory sources adopt `file_ledger`; `skipped_files` and ledger entries appear in `job_executions.output` for operator visibility.
- Tests: watermark advance/hold-on-failure; ledger skip + mtime re-process; overlapping windows + upsert = no duplicates; state survives worker restart; concurrent-execution guard.

### 3.2 Encrypt connector tokens (analysis #8)
- Reuse `core/compute/env_crypto.py` (AES-GCM) under the existing **`STORAGE_ENCRYPTION_KEY`** — no dedicated ingestion key *(D9)*. Separate keys buy independent rotation/blast-radius that matter when different teams hold different keys; here both would sit in the same secret store with the same access surface, while a second key adds a backup burden and a new total-data-loss mode. The `v1:` key-version prefix on ciphertext is the escape hatch — future rotation or a dedicated key is a re-encrypt migration, not a guess. Startup **fails** if encrypted tokens exist and no key is configured.
- `models/scheduler.py:to_job_create()` writes `app_token_enc` (ciphertext, key-version-prefixed) instead of `app_token`; executor decrypts at use (`executors.py:672`). API responses and `GET /ingest/schedules` return `app_token: "***"` — never the ciphertext.
- One-shot migration command encrypts existing plaintext tokens in place (`scripts/`); executor accepts both fields during the transition, logs a warning on plaintext, removes plaintext support one release later.
- Also applies to any credential fields dlt sources introduce in Phase 6 — the encryption envelope is generic (`{"__enc__": "..."}` values inside config JSON).
- Tests: round-trip; masked API responses; migration idempotency; missing-key startup failure; plaintext fallback warning.

---

## Phase 4 — Arrow Flight DoPut (2–3 weeks) ⭐ strategic

Analysis item **9**. The payoff of the Rust data-plane investment: a zero-copy, streaming ingest lane for agents, engines, and bulk loaders.

```
 client (ADBC / pyarrow.flight / agent)
        │  DoPut: FlightDescriptor{cmd: JSON{table, mode, key_columns, evolve_schema}}
        ▼
 ┌─────────────────────────── rust-flight ───────────────────────────┐
 │ validate_auth (bearer) → authz check via catalog REST (write)     │
 │ stream FlightData → RecordBatches → size/row guards               │
 │ iceberg-rust: append data files → single Iceberg commit           │
 │ on commit: POST /event-hub/publish (ingestion.completed)          │
 └───────────────────────────────────────────────────────────────────┘
        ▼
 Iceberg table on S3/MinIO  (visible to Python API via catalog; cache
 invalidated via existing REST invalidation endpoint)
```

### 4.1 Scope: append-only v1
- Implement `do_put` in `rust-flight/src/flight/server.rs` (replacing `:347-353`): descriptor `cmd` carries `{namespace, table, mode: "append"}` — **unknown descriptor fields are rejected**, so future additions are unambiguous. **Upsert over Flight is explicitly v2** — iceberg-rust's merge support lags PyIceberg's; committing to it now risks the phase. Append covers the fast-path use cases (bulk load, agent telemetry, engine hand-off).
- **Strict-schema-only v1** *(D10)*: no `evolve_schema` over Flight. Evolution semantics soak on the Python path first — two divergent evolution implementations is worse than one missing feature; iceberg-rust evolution lags PyIceberg. Flight callers are programmatic and can evolve-via-REST then put strictly. Mismatch → `FAILED_PRECONDITION` carrying the **same structured column diff** as the Python 422 (shared error contract, different capability). Revisit at DoPut v2.
- Write path: stream batches to Parquet data files (target `FUSION_TARGET_FILE_SIZE_MB`-style sizing, own knob `FLIGHT_PUT_TARGET_FILE_MB`), single commit via iceberg-rust against the Neutron REST catalog — the same protocol external engines already use, so no new commit machinery.
- Guards: max in-flight bytes per stream (mirror the D5 limits for cross-plane consistency), max rows per request, strict schema match (D10), reject if table has an active Shield **row** policy (masking is read-side; write-side policies are out of scope).
- **Auth**: reuse `validate_auth_and_get_token`; authorize writes by calling the catalog REST API with the forwarded token (same pattern as `do_get`'s catalog reads). No new auth surface.
- **Events + cache** *(D11)*: on commit, `POST /event-hub/publish` (`ingestion.completed`, `source_type: "flight"`) and the catalog cache-invalidation REST call — both over HTTP with the forwarded bearer token (no new service credential), fire-and-forget plus a couple of quick retries. Events at best-effort is the platform-wide publisher contract already. For the cache, best-effort alone is a correctness hole, so **the Python table cache gets a TTL ceiling (~60 s) as the self-healing backstop** — verify whether `71537ec` set one during implementation; with it, a missed invalidation degrades from "stale indefinitely" to "stale ≤60 s", documented in the DoPut client docs. Rejected: Rust writing Valkey directly (breaks the `EventHub.publish()` single-XADD invariant) and a snapshot-watcher daemon (a reconciliation subsystem to avoid a 60-second TTL). The TTL task touches Python — schedule it **before** the two tracks diverge (see Sequencing).
- `PutResult` app metadata returns `{rows, files, snapshot_id}`.

### 4.2 Client story & tests
- Docs + examples: `pyarrow.flight` uploader, ADBC, and an agent recipe (MCP tool exposing "load this Arrow table" is a natural follow-on, noted for the roadmap, not built here).
- Tests: Rust integration tests against MinIO + Neutron (happy path, auth failure, schema mismatch, mid-stream disconnect leaves no partial commit); Python side reads what Rust wrote; snapshot count == 1 per DoPut; throughput benchmark vs `/ingest/{ns}/{t}/parquet` recorded in the perf ledger (expect ≥5× on wide tables).

---

## Phase 5 — S3 Drop-Zone Auto-Ingest (1–1.5 weeks)

Analysis item **10**. "Drop a file in the bucket and it becomes a table."

```
 MinIO bucket (landing/)
   └─ s3:ObjectCreated:* ──webhook──▶ POST /ingest/events/s3  (shared-secret auth)
                                          │ path: landing/{catalog}/{ns}/{table}/file.csv
                                          ▼
                                 enqueue drop-zone job (existing broker)
                                          │  file_ledger idempotency (etag)
                                          ▼
                              write_dataframe() → Iceberg → events:ingestion
```

- **Convention over configuration**: objects under `landing/{catalog}/{namespace}/{table}/` map to the target table by prefix; unknown prefixes → `ingestion.failed` event + object left in place. Optional per-prefix config (mode, evolve_schema, format overrides) in a `dropzone_rules` table; defaults: `append`, evolve off; upsert keys come from the table's identifier fields (D1), never from rules.
- **One shared bucket** *(D12)*: `INGESTION_DROPZONE_BUCKET` (default `catalyst-landing`), prefix-routed — one notification config, one webhook target, one sweep, one place to debug; N buckets means N notification configs kept in sync for isolation this deployment doesn't need (prefix-scoped policies remain expressible later). Sharing guard: the handler and sweep resolve `{catalog}` against the live catalog list; unknown catalog = unknown prefix (failed event, object untouched) — a typo'd prefix can't route across catalogs.
- **Transport**: MinIO webhook notification target → new `POST /ingest/events/s3` endpoint authenticated by shared secret header (`INGESTION_DROPZONE_SECRET`); the handler validates payload shape, **enqueues** via the existing broker (never ingests inline — webhook must return fast), 200s on duplicates. A `mc`-based setup script + docs configure the bucket notification; K8s deploy manifests get the webhook env.
- **Idempotency**: the drop-zone job is a standing `file_ledger` job per prefix (Phase 3.1) keyed on object `etag` — replayed notifications and MinIO's at-least-once delivery are absorbed. The sweep is the guarantee; the webhook is a latency optimization.
- **Queue semantics for `landing/`** *(D13)*: post-ingest, server-side `mv` to `processed/{catalog}/{ns}/{table}/{filename}` or `failed/...`, outcome stamped as object metadata (`x-amz-meta-catalyst-rows`, `-snapshot`, `-reason`) — the object carries its own receipt, no sidecars. This makes the bucket the operator UI (empty `landing/` = caught up, anything in `failed/` needs attention), the sweep cheap and obvious (list `landing/` only; anything old there was missed), and retention a one-line MinIO lifecycle rule on `processed/` (30 d, set by the setup script). The ledger is demoted to race-absorber (duplicate notification mid-ingest or post-move → treat as processed, 200). Retry = move the object from `failed/` back to `landing/` (re-triggers the notification) — no custom replay endpoint. Copy+delete cost is bounded by the 512 MB cap and stays server-side. Feature flag `dropzone_enabled` (seeded FALSE).
- Tests: end-to-end MinIO→webhook→table; duplicate notification; unknown prefix; oversize file (2.1 limits apply); sweep catches a missed notification; secret rejection.

---

## Phase 6 — dlt as the Connector Engine (2–3 weeks)

Analysis item **11**. Hundreds of battle-tested sources (SQL databases, REST APIs with pagination/auth/incremental cursors) instead of hand-writing one connector at a time. Home Assistant remains the proof that hand-rolling doesn't scale: one connector in a year, hard-coded `if`.

### 6.1 Integration shape
- **dlt runs inside scheduler workers** (and therefore Reactors, unchanged), as a library — no new service. New `source_type: "dlt"` job config: `{source: "sql_database" | "rest_api" | <verified source name>, source_config: {...}, target: {namespace, table_prefix}, mode, key_columns?}`.
- **Catalyst owns the destination**: dlt pipeline extracts/normalizes to Arrow; a thin custom destination hands frames to `write_dataframe()` — every governance guarantee (events, rejects, cache, upsert) applies to connector data automatically. We do **not** use dlt's own Iceberg/filesystem destinations — the choke point is non-negotiable.
- **State**: dlt's incremental cursors + schema state serialize into `scheduled_jobs.state` (Phase 3.1's column) via a custom state store — one state mechanism for the whole scheduler, visible in `job_executions.output`.
- **Hints mapping**: dlt `primary_key` → `key_columns` + `mode=upsert`; `merge` write disposition → upsert; `append` → append. dlt schema evolution flows through `evolve_schema=true` (Phase 1.2).
- **Credentials**: dlt source secrets stored via the Phase 3.2 encryption envelope; injected as dlt native config at run time; never logged.
- Curated tier-1 sources at launch: `sql_database` (Postgres/MySQL/SQLite), `rest_api` (declarative), `filesystem` (S3/local). The long tail is config away, not code away. Home Assistant is reimplemented as a declarative `rest_api` dlt spec — deleting `_ingest_home_assistant` and its hard-coded `if` — with a config migration for existing jobs.
- **Main image, standard dependency, lazy-imported** *(D14)*: the deciding fact is that `_execute_locally()` runs scheduled jobs **in the API process** (`tasks.py:88-114`) — there is no separate worker image, so a dedicated dlt image would make connectors Reactor-only and break single-node parity for exactly the audience Catalyst targets. `dlt` pins into `constraints.txt`; imported only inside the dlt executor (API startup pays nothing). **Phase 6 opens with a 1-day dependency-resolution spike as a hard gate** (dlt's sqlglot/pendulum tree vs our pyiceberg/polars/duckdb pins is the real risk). Named fallback if the spike fails: a dedicated scheduler-worker Deployment running *all* job types (which would also get job execution out of API pods — an improvement, but a bigger move than a connector feature should force). Single-node parity is an explicit acceptance criterion.
- **Home Assistant: hard cutover, parity-gated** *(D15)*: the config migration stamps existing HA jobs to `source_type: "dlt"` with the equivalent declarative spec (logged per job, per the D4 precedent); `_ingest_home_assistant` and its hard-coded `if` are deleted **in the same release**, gated on (a) the parity test — old executor vs dlt spec against the live HA instance produce equivalent tables under the upsert key `(entity_id, last_changed)` — and (b) one full scheduled cycle observed in `catalyst.system.events`. No dual-path window: two implementations whose outputs must not drift is strictly more risk than a gated cutover, and the job population is one operator's. Phase 3.1's interim HA windowing fix **stays** — it's ~10 lines, lands weeks earlier, stops the plan's headline bug, and its output is the reference baseline the parity test compares against.

### 6.2 Surface
- `POST /ingest/schedule` accepts `source_type: "dlt"`; `GET /ingest/connectors` lists curated sources + their JSON-schema config (drives a future UI form); validation endpoint dry-runs source connectivity with capped extraction.
- Feature flag `dlt_connectors_enabled` (seeded FALSE).
- Tests: sql_database E2E (Postgres fixture → Iceberg, incremental second run picks up only new rows via upsert); rest_api declarative source; state round-trip through `state JSONB`; credential encryption; HA parity test (old executor vs dlt spec produce equivalent tables).

---

## Sequencing & Estimates

| Phase | Scope | Estimate | Analysis items |
|---|---|---|---|
| 0 | Choke point, events everywhere, silent-skip fixes, config block | 2–3 d | 3 (+bug fixes) |
| 1 | Upsert + schema evolution | 3–5 d | 1, 4 |
| 2 | Size limits/streaming, Excel/gz, dead letters | 1–1.5 wk | 2, 5, 7 |
| 3 | Incremental state, token encryption | 1 wk | 6, 8 |
| 4 | Flight DoPut (append v1) | 2–3 wk | 9 |
| 5 | Drop-zone auto-ingest | 1–1.5 wk | 10 |
| 6 | dlt connector engine | 2–3 wk | 11 |

≈ one quarter. **Execution model** *(D16)*: single track through Phases 0→3 (strictly dependency-ordered, and the hot files — `core/ingestion.py`, `api/routes/ingestion.py` — are shared across them), then exactly **two tracks**: Phase 4 (Rust, `rust-flight/`, own RUN-LEDGER per the Catalyst orchestration convention) beside Phases 5→6 (Python, own RUN-LEDGER). Phase 4's only Python contract is the event payload + two HTTP callbacks (D11); its cache-TTL prerequisite task runs **before** the split — the one merge seam. 5 depends on 3.1 (file ledger); 6 depends on 3.1 + 3.2. Two-track lands everything in ~8–9 weeks vs ~11 serial.

## Success Metrics

- **Duplication eliminated**: a scheduled HA job running hourly for 48 h produces zero duplicate `(entity_id, last_changed)` pairs (today: ~24× overlap duplicates/day).
- **Memory bounded**: API pod peak RSS during a 1 GB CSV ingest ≤ 1.5× baseline (today: OOM or ~2× file size).
- **Nothing silent**: 100% of ingest paths emit completed/failed events into `catalyst.system.events`; rejected rows queryable per table.
- **Fast path**: DoPut sustained throughput ≥5× the multipart Parquet route on the standard benchmark dataset.
- **Connector velocity**: adding a REST-API source = config, not code; time-to-new-connector drops from weeks (HA precedent) to <1 day.

## Competitive Context

Self-service ingestion is where the indie lakehouse field is thinnest: DuckLake and Nessie/Polaris are catalog-first with no ingestion story; LakeFS ingests objects, not tables. Managed platforms (Databricks, Snowflake) treat MERGE, auto-loader (drop-zone), and connector catalogs as table stakes — items 1, 10, and 11 are exactly that trio at personal-datalake scale. Flight DoPut is the genuine differentiator: none of the small-scale competitors expose a zero-copy Arrow ingest lane, and it is the natural on-ramp for agent-generated data — the audience Catalyst is built for.

## Decision Log

All decisions resolved in the 2026-08-07 grill-me design interview (Chris VanDyke). Body sections carry *(D-n)* markers at the point of application.

| # | Decision | Resolution |
|---|---|---|
| D1 | Where upsert keys live | On the table: Iceberg identifier fields are the authority (set via schema API); `key_columns` is a per-request override; upsert with neither → 422. Schedules/drop-zone/dlt resolve keys from the table |
| D2 | Upsert keys vs partition spec | Warn but proceed — warning in response/job output (once per job on schedules); requiring alignment breaks day-partitioned + natural-key, the common case; partition-scoped upsert is a future optimization |
| D3 | NULL upsert keys before rejects exist | Fail whole request (422, columns + count) in Phase 1; Phase 2.3 relaxes to reject-capture — strictly gentler; never silently drop |
| D4 | Scheduler implicit `overwrite` default | Kill it now: Phase 0.5 migration stamps effective mode into every job config (logged); explicit mode required on create/update from Phase 1; executor fallback deleted. No deprecation window — no external callers exist |
| D5 | Size limits | 512 MB/file + `INGESTION_MAX_REQUEST_MB` 2048 bulk aggregate; hardcoded 64 MB for non-streamable formats (Excel, single-doc JSON); no per-user/table quotas this plan |
| D6 | Rejects under Shield policies | Metadata-only (no `raw_record`; counts/reasons/`row_locator` kept). Masking the payload = false security; disabling capture loses non-sensitive accounting |
| D7 | Rejects cap & atomicity | Cap overflow aborts everything pre-commit (422 + reason sample) — >10 k rejects means wrong file. Main commits before rejects; rejects-commit failure = loud warning + flagged event, never request failure; recovery = re-run |
| D8 | Schedule-state concurrency | Real single-runner: `pg_try_advisory_lock(job_id)` per run (skip-if-held; session scope = zombie-safe) + `state_version` CAS backstop. No lease tables, no subprocess refactor |
| D9 | Token encryption key | No dedicated key — `STORAGE_ENCRYPTION_KEY` for everything; `v1:` ciphertext version prefix is the rotation escape hatch; startup fails on encrypted-tokens-without-key |
| D10 | Schema evolution over Flight | Strict-schema-only v1; evolve-via-REST-then-put is the programmatic workflow; `FAILED_PRECONDITION` shares the Python 422's column-diff contract; descriptor rejects unknown fields; revisit at DoPut v2 |
| D11 | Rust→platform integration | HTTP for events (fire-and-forget + quick retries) and cache invalidation, forwarded bearer; ~60 s TTL ceiling on the table cache as self-healing backstop (verify `71537ec`); no direct Valkey writes from Rust, no watcher daemon |
| D12 | Drop-zone topology | One shared prefix-routed bucket (`INGESTION_DROPZONE_BUCKET`); unknown catalog treated as unknown prefix; prefix-scoped policies if isolation is ever needed |
| D13 | Drop-zone object lifecycle | Queue semantics: move to `processed/`/`failed/` with outcome in object metadata; ledger demoted to race-absorber; retry = move back to `landing/`; retention via MinIO lifecycle rule |
| D14 | dlt dependency isolation | Main image, standard dep, lazy import — `_execute_locally()` runs in the API process, so a split image would make connectors Reactor-only and break single-node parity. 1-day dep-resolution spike gates Phase 6; scheduler-worker Deployment is the named fallback |
| D15 | Home Assistant migration | Hard cutover, parity-gated (equivalent tables under `(entity_id, last_changed)` + one observed scheduled cycle); old executor deleted same release; Phase 3.1's interim windowing fix stays as the parity baseline |
| D16 | Execution model | Single track 0→3, then two tracks: Phase 4 (Rust, own RUN-LEDGER) beside 5→6 (Python); cache-TTL task before the split; ~8–9 wk vs ~11 serial |
| D17 | Hadron filing | Project `catalyst`, one spec + ~21 tickets (one per numbered section + D4 migration + Phase 6 spike as its own gate ticket), labels `ingestion`/`phase-N`/`track-rust`; all backlog until spec approval; promote `phase-0` first, later phases as predecessor gates pass |

## Related

- [[02 - Data Ingestion]] — the analysis this plan implements
- [[05 - Eventing & Agent Event Hub]] / [[Event Hub Evolution — Implementation Plan]] — the event plumbing this plan publishes into
- [[06 - Agentic Data Lake Feature Roadmap]] — roadmap context; CDC (#12) and hot-tier unification (#13) sequence after this plan
- [[Query Engine & Distributed Query — Implementation Plan]] — the read-side counterpart on the same Rust data plane
- v2 docs: [[Product Specs/Skunkwerks/Catalyst/v2/docs/ingestion|ingestion.md]] (must be updated as phases land — it currently overstates batching)

## Document History

| Version | Date | Changes |
|---|---|---|
| 0.2 | 2026-08-07 | Status **agreed** — grill-me interview resolved 17 decisions (D1–D17); notable deltas from draft: keys on table via identifier fields, no dedicated encryption key, mode-stamping migration replaces deprecation window, advisory-lock single-runner, strict-schema DoPut, queue-semantics drop-zone, dlt in main image, two-track execution |
| 0.1 | 2026-08-07 | Initial draft covering analysis items 1–11; ground truth re-verified @ `0bda30e` |
