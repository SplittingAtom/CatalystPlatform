---
type: cycle-spec
project: Catalyst
cycle: 1
part: 1
status: review
author: Catalyst Perf Agent
baseline: docs/perf-lake/baseline.md @ e92f766
contract: docs/perf-lake/contract.md @ e92f766
date: 2026-07-23
---

# Cycle 1 — Part 1: eliminate the API tail-latency collapse (backend hot path)

## Problem (measured, C0-F4)

Under the frozen backend harness (`k6-backend.js`, 15 VUs, 60s, read-mix over `mlb.lahman.*`) the
api pod exhibits **~14s whole-pod stalls**: p50 = 267ms but **p95 = 13.57s, p99 = 14.36s**, throughput
only **5.14 req/s**, with a uniform ~14s ceiling on *every* endpoint including trivially cheap catalog
reads (`namespaces` 24ms median → 14s max). Raw: `results/cycle-0/k6-backend.md`.

Root causes verified in current code (`file:line`):
1. **CPU oversubscription** — `DUCKDB_THREADS=0` (`k8s/system/api.yaml:94`) makes DuckDB auto-detect
   the *node's* core count (8-16), while the pod CPU limit is **2** (`api.yaml:220-226`). 2 uvicorn
   workers (`Dockerfile:57`) + a 4-thread query pool (`QUERY_THREAD_POOL_SIZE` default 4,
   `settings.py:304`) + N DuckDB threads all contend → throttling → the async event loop starves →
   all endpoints stall together.
2. **Per-request DB re-work, zero caching** — `_get_available_views()` opens a *fresh DB connection*
   + `SELECT ... FROM views` on every `query_sql` (`core/query.py:424,677`, no cache);
   `_get_fusion_identifiers()` hits `FusionRepository` per query (`core/query.py:461,712`, no cache);
   user resolution re-runs 1-2 DB queries per JWT and **4+ sequential DB queries + bcrypt** per
   API-key request (`api/middleware/auth.py:416,377`; `core/user_api_keys_repository.py:484`), with
   no TTL cache; `get_table()` re-runs bucket resolution (DB) + Iceberg metadata load per referenced
   table per query (`core/catalog.py:696,339`).
3. A Valkey cache feature is **wired but disabled** (`VALKEY_CACHE_ENABLED` default false,
   `config/settings.py:327`; never set in `k8s/system/api.yaml`).

## Out of scope (Part 2, separate spec at §7 step 5)

Engine-side levers: DuckDB double-materialization (C0-F1, ≈CAT-92), rust-flight per-request
SessionContext / write-lock (C0-F2, ≈CAT-85), DataFusion metadata-count fast-path, flight-rust
memory + spill (C0-F3, ≈CAT-87), q6 DataFusion NULL correctness. UI is healthy (C0-F5) — not targeted.

## Tickets (one lever each, ordered; measure after each on the FROZEN harness)

### T1 — Right-size DuckDB threading & query pool (config-only, lowest risk, do first)
- **Change:** set `DUCKDB_THREADS` to match the pod CPU limit (start = 2) and pin `QUERY_THREAD_POOL_SIZE`
  explicitly (start = 2) in `k8s/system/api.yaml`. No code change.
- **Target metric:** backend p95 (baseline 13.57s). **Expected:** p95 drops sharply (hypothesis: the
  stalls are throttling-driven). **Accept:** p95 < 5s AND p50 not regressed (>1.5× 267ms) AND no error-rate increase.
- **Risk:** fewer DuckDB threads may slow a single heavy query; mitigated because heavy lineitem
  queries already OOM (C0-F1) and are out of the k6 mix. Reversible (revert env).

### T2 — Cache the per-request views lookup
- **Change:** memoize `_get_available_views()` behind a short in-process TTL (e.g. 30s), keyed by
  nothing (global) or by catalog; stop opening a fresh DB connection per query. Immutable style.
- **Target:** backend p95/throughput. **Accept:** measurable p95 improvement or throughput gain vs
  post-T1 number, with views still resolving correctly (add a regression test that a newly-created
  view appears within TTL).
- **Risk:** stale view list up to TTL — acceptable (30s); document.

### T3 — Cache resolved user + verified API keys (short TTL)
- **Change:** add a short-TTL cache (in-process, e.g. 30-60s) for resolved JWT users and verified
  API keys (cache the *positive* verification so bcrypt/DB isn't re-run every request), in
  `api/middleware/auth.py`. Invalidate on logout/key-revoke where feasible; else rely on short TTL.
- **Target:** backend p95/throughput; auth DB-query count per request. **Accept:** throughput up
  and/or p95 down vs post-T2, with authz correctness intact (a revoked key stops working within TTL;
  add regression test). **NON-NEGOTIABLE:** no weakening of auth/permission enforcement (§4.3, §8).
- **Risk:** stale permissions up to TTL — bound TTL small; never cache negative auth as positive.

### T4 — Cache bucket resolution + Iceberg table metadata in `get_table()`
- **Change:** add TTL cache for `resolve_bucket_for_tier`/`resolve_bucket` (DB) and the loaded Iceberg
  table metadata, keyed by table identifier, in `core/catalog.py`. Invalidate on table write/commit
  where a hook exists; else short TTL.
- **Target:** backend p95/throughput; also reduces engine per-query setup. **Accept:** p95/throughput
  improvement vs post-T3, with schema/snapshot correctness (a table altered/appended is seen within
  TTL — add regression test).
- **Risk:** stale metadata across schema evolution/new snapshot — bound TTL; document; verify on the
  `bench_*` tables only.

## Global acceptance / guardrails (apply to every ticket)

- **Baseline before change; re-measure on the frozen harness unchanged** (contract.md hashes). Copy
  numbers from k6 output; never estimate.
- **Functionality sacred:** all existing unit/integration/conformance tests stay green; add a
  regression test for anything touched; **Shield masking/row-filter + authz correctness preserved.**
- **One lever at a time**, measured independently, so each ticket's Δ is attributable. Keep-best /
  revert-regressions after the Part-1 re-measure.
- Cache TTLs are config-driven constants, not hardcoded magic numbers.

## Success criterion for Part 1
Backend **p95 under the 15-VU mix falls from 13.6s to < 2s** and **throughput rises from 5.1 to
> 15 req/s**, with p50 flat-or-better, zero new errors, and all correctness/authz tests green. Deltas
recorded in the ledger delta table and `results/cycle-1/`.
