# Cycle 3 Spec — Operability & Correctness

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 2 @ 8fa52c9
(api sha256:64e2e45d, flight-rust cpu=2) · **Author:** Catalyst Perf Agent · **Date:** 2026-07-24

## Framing — why this cycle is operability/correctness, not raw latency
Cycles 1–2 resolved the entire measured perf-bottleneck set from `results/cycle-0/bottlenecks.md`:
C0-F4 metrics event-loop freeze (p95 −93%), C0-F1 DuckDB OOM incl. full-60M-lineitem streaming
(CAT-120), C0-F2 count fast-path (−99.95%) + write-lock (concurrency 2.8×), C0-F3 q5 join OOM,
flight cpu 1→2, decimal-inference correctness (CAT-115). The remaining Cycle-0 findings are
**operability/correctness** items from the D-review (broken endpoints, enforcement parity,
thread-safety, unauth surfaces). Per PROMPT §7 (diminishing returns clause) raw-latency headroom
is largely spent; this cycle banks the review's correctness/operability findings that are still
real, one reversible lever at a time, each verified live. "Functionality is sacred" (§4.3) makes
these first-class.

## Part 1 — Platform / Admin

### P1-A — /query-history 500 → 200 (missing table) — DONE
**Baseline (live):** `GET /query-history` → **HTTP 500** (`psycopg2.errors.UndefinedTable:
relation "query_history" does not exist`, `core/query_history_repository.py:108`). The committed
migration `docker/supabase/migrations/add_query_history.sql` was never applied to the live app DB
(migrations/ are applied manually, not auto-run; the table is absent from `init/01-*.sql`).
**Change:** applied the committed migration to the live supabase-db (additive: `CREATE TABLE IF
NOT EXISTS query_history` + 5 indexes + updated_at trigger; prerequisites `public.users` +
`update_updated_at_column()` verified present).
**Acceptance — MET:** `GET /query-history` → 200 `{items:[],total:0}`; `POST /query-history` → 201
records; list reflects it; `GET /query-history/analytics` → 200. Round-trip verified live, test
row cleaned up. Reversible: `DROP TABLE query_history`.

### P1-B..N — pending live-verified code audit (subagent)
Candidate levers under audit (only ship the ones still real + low-risk): `/query/{ns}/{table}/count`
404 route-shadow; `/views` 404; remaining Shield fail-open / Rust-plane enforcement parity;
non-thread-safe catalog caches under the executor; unauth ingestion/backup/restore; `/data` +
ingestion full-table materialization. Each becomes a ticket with a live baseline + fix + re-verify.

## Part 2 — Data & Engines
Candidate: close q6 end-to-end (bench lineitem money cols still `double` from pre-CAT-115 load) via
the documented `load_tpch.py::_normalize_type` decimal-preserving change — weighed against the
cost/cluster-risk of a 60M re-ingest; OR a projection/predicate-pushdown lever on the `/data` path.
Decided after the audit shortlist lands.

## Guardrails (PROMPT §4)
Baseline before change; one lever at a time; re-measure on the FROZEN harness (contract.md hashes
unchanged); keep-best/revert; cluster is NOISY (replicate/interleave k6, discard first post-rollout
run); NEVER run the raw DuckDB lineitem suite live (C0-F1); additive/reversible DB changes only on
shared state, never mutate prod namespaces/users/config; recover api CrashLoop via `kubectl delete pod`.
