# Cycle 2 Spec — Part 1 (Platform / Admin)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 1 @ a329cfd (api sha256:6c2f62a0, flight-rust sha256:1338dd9b) · **Author:** Catalyst Perf Agent · **Date:** 2026-07-23

Re-ranked bottlenecks from cycle-1.md §"Re-ranked bottlenecks". Cycle 2 Part 1 = platform/admin levers that are low-effort/high-confidence and complement Cycle 1's shipped work. Engine work (decimal bug, DuckDB streaming) is Part 2 (`cycle-2-part2-spec.md`). Measure on the FROZEN harness only.

---

## Levers

### L1 — flight-rust CPU limit 1 → 2 (concurrency ceiling)
- **Problem.** Cycle 1 P2-B (CAT-111) removed the global `executor.write()` lock, lifting DataFusion concurrency 1.0×→2.80×; the ledger + memory record the new binding constraint is the **flight-rust pod's 1-CPU limit** (`k8s/data/flight-rust.yaml:92` `limits.cpu: "1"`). A single vCPU caps parallel query execution regardless of the read-lock win.
- **Baseline.** df concurrency (4× simultaneous groupby) = **2.80×** speedup at cpu=1 (results/cycle-1/engine-tpch.md).
- **Change.** Raise `limits.cpu` `"1"` → `"2"` (requests stay 250m; keep 4Gi mem from P2-A). Node headroom confirmed at baseline (nodes idle 9–16% CPU). One-line manifest change; fully reversible.
- **Expected delta.** Concurrency speedup > 2.80× (target ≥ 3.5× on 4× groupby); no single-query latency regression.
- **Acceptance.** (ac-1) `limits.cpu: "2"` deployed + pod healthy; (ac-2) 4× concurrent groupby speedup measured > 2.80× on the frozen engine harness; (ac-3) single-query warm latency for tpch_q1/q3 within noise of Cycle 1 (no regression).
- **Risk.** Node CPU pressure (LOW — 2 vCPU limit vs idle nodes). Reversible by reverting the manifest.

### L2 — /metrics catalog sweep → true background daemon (CAT-109)
- **Problem.** C0-F4 fix moved the catalog+S3 sweep off the event loop via `run_in_executor` + 300s rate-limit, but the sweep is still triggered **in-request** on a scrape — so ~1/20 scrapes still spawn a ~15s executor job (off-loop, but a thread-pool spike and a stale-by-up-to-300s window). Baseline scorecard P3 follow-up.
- **Baseline.** Typical scrape ~22ms; rare (≤ every 300s) in-request scrape offloads a ~15s sweep to the executor. results/cycle-1/review-admin.md §2.
- **Change.** Start a single asyncio background task at app startup (FastAPI lifespan) that refreshes the catalog gauge cache every N seconds off the request path entirely; `/metrics` only ever reads the cached snapshot (never triggers a sweep). Guard against double-start; cancel cleanly on shutdown.
- **Expected delta.** `/metrics` p100 (max) scrape latency drops to the cheap-read path always (no in-request sweep spike); catalog gauges still fresh within the daemon interval.
- **Acceptance.** (ac-1) daemon starts once at startup + cancels on shutdown (unit test); (ac-2) `/metrics` handler contains no catalog/S3 work on any path (read-only from cache); (ac-3) live: 20 consecutive scrapes all < 200ms (no 15s outlier); (ac-4) catalog gauges present + non-stale.
- **Risk.** LOW — daemon is additive; on failure gauges go stale but `/metrics` stays cheap (fail-safe). Reversible.

### L3 — admin P4: config read cache + invalidation
- **Problem.** Baseline scorecard P4 + the C1 code-review LOW (`auth.py:404` `cached_is_auth_enabled` still runs a sync `is_auth_enabled()` DB query on the event loop on cache miss). Config reads hit Postgres on the hot path with no shared cache.
- **Baseline.** `/config/v2/status/sources` 13–66ms (results/cycle-1/review-admin.md §2); per-request `is_auth_enabled` DB read on cache miss.
- **Change.** Scope this cycle to the highest-frequency config read (`is_auth_enabled`, already TTL-cached in auth.py) — move the miss-path DB read off the event loop (`run_in_executor`) so a cache miss never blocks the loop; add a config-write → cache-invalidate hook where a flag toggle occurs. (Broader config-cache is deferred if effort exceeds budget.)
- **Expected delta.** No event-loop block on config-flag cache miss; correct invalidation on flag toggle.
- **Acceptance.** (ac-1) flag cache miss does not run a sync DB call on the loop (unit/inspection); (ac-2) toggling `auth_enabled` invalidates the cache within one request (respecting the never-disable-auth policy — enable is immediate, disable stays TTL-delayed/fail-safe); (ac-3) all auth tests green.
- **Risk.** LOW. Must preserve the fail-safe direction (never serve auth=disabled early). Reversible.

### L4 — admin P2: Shield fail-open audit (investigate → ticket)
- **Problem.** Baseline scorecard P2 = Shield policy engine fails **open** (on Shield error/unavailable, the query hot path may proceed without policy enforcement) — a security/correctness hazard on the masking/row-filter path (guardrail §8: policy correctness is sacred).
- **Scope this cycle.** INVESTIGATE only (read `shield/` + the query-path Shield call site); confirm the fail-open behavior, document blast radius, and either (a) land a low-risk fail-closed/circuit-breaker fix if contained, or (b) file a precise ticket with the fix design for a later cycle. Do not degrade query availability without measuring.
- **Acceptance.** (ac-1) fail-open behavior confirmed/refuted with file:line; (ac-2) either a shipped fix with a regression test OR a filed ticket with concrete fix design + blast-radius note.
- **Risk.** MEDIUM (touches the policy hot path) → default to investigate + ticket unless the fix is trivial and clearly safe.

---

## Out of scope (Part 2 / later)
- DataFusion decimal-predicate correctness bug (CAT-115) — Part 2.
- DuckDB full-lineitem streaming/pushdown (C0-F1 follow-up) — Part 2.
- k8s timeouts P5, filtered count(*) manifest stats — Cycle 3+.

## Guardrails (from PROMPT §4)
Baseline before change; one lever at a time; re-measure on the FROZEN harness (contract.md hashes unchanged); keep-best/revert; cluster is NOISY → replicate/interleave k6, discard the first post-rollout run; NEVER run the DuckDB lineitem suite live (C0-F1 DoS); recover api CrashLoop via `kubectl delete pod`.
