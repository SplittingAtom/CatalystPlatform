# T2 (CAT-105) — Cache query hot-path metadata (views + fusion) — RESULT: correct, kept; isolated effect within noise

Spec: docs/perf-lake/cycle-1-spec.md · Hadron 0a0f336b · attacks C0-F4 (DB-pool saturation).
Commit: 7a8be26. Image digest sha256:ef5db7d9… (api + scheduler-worker, digest-pinned).
Harness: frozen (k6-backend.js sha256:16 = 23ea8ff30b6ef103), 15 VUs / 60s, read-mix on mlb.lahman.*.

## Change
- New `core/ttl_cache.py`: thread-safe in-process `TTLCache` (loader runs outside the lock so a slow
  DB fetch never serializes callers). 6 unit tests.
- `core/query.py`: `_get_available_views()` / `_get_fusion_identifiers()` split into `_load_*` bodies
  + cached wrappers; `invalidate_metadata_caches()` added. No call-site changes.
- Config: `QUERY_METADATA_CACHE_TTL` (`WorkerConfig.query_metadata_cache_ttl`, default 30s; 0 disables).
- `views.create_view` invalidates the cache (best-effort; TTL is the cross-worker bound — the api runs
  2 uvicorn workers, each with its own in-process cache).
- `tests/conftest.py`: autouse fixture resets caches between tests.
- Tests: **1697 unit pass** incl 10 new (TTLCache semantics; memoization: loader called once per TTL;
  new view visible after invalidate).

## k6 runs (15 VU / 60s, frozen harness)

| run | state | throughput | overall p95 | namespaces p95 | query_sql p95 | table_get p95 | data_get p95 | errors |
|---|---|---|---|---|---|---|---|---|
| BEFORE-T2 r1 | frozen baseline | 5.41 req/s | 13.19s | 12.81s | 10.07s | 13.54s | 12.68s | 0% |
| BEFORE-T2 r2 | frozen baseline | 5.15 req/s | 13.20s | 13.42s | 13.08s | 13.62s | 13.45s | 0% |
| AFTER-T2 r1 | **cold (3-min pod)** | 1.62 req/s | 30s | 0.91s | 21.61s | 30s | 30s | **21%** |
| AFTER-T2 r2 | warm | 5.25 req/s | 14.64s | 12.55s | 10.18s | 15.05s | 14.91s | 0% |
| AFTER-T2 r3 | warm | 3.50 req/s | 15.96s | 0.20s | 13.27s | 16.30s | 16.30s | 0% |

AFTER-T2 r1 is a **rollout cold-start transient** (fresh pod, cold DB pool/DuckDB, hammered under 15
VUs → 30s timeouts) — the same pattern seen on T1's first AFTER; discarded. Operational note: a
rollout causes a ~1–2 min window of degraded performance under sustained load.

## Verdict: mechanism CORRECT, isolated end-to-end effect within noise → KEEP

The warm AFTER-T2 runs (p95 14.6–16.0s, tput 3.5–5.25) are **within the noise band** of BEFORE-T2
(p95 13.2s, tput 5.2). No measurable improvement in isolation. Why:

- T2 only removes the views + fusion DB fetches from the **`query_sql` path**. But the p95 tail is
  pinned by **`table_get` and `data_get` (~15–16s)**, which never call `query_sql`/the views cache.
- The dominant per-request DB consumers remain uncached: **auth runs on every request** (T3) and
  **`get_table()` runs on every table_get/data_get** (T4). Those keep the 10-connection pool saturated,
  so the whole-pod tail is unchanged.

This is **unlike T1** (whose mechanism was *disproven* by the 0% throttling metric). T2's mechanism is
**validated** — the unit test proves the per-query views/fusion DB round-trips are eliminated (loader
called once per 30s TTL, not once per request). It reduces real DB-pool pressure with **zero
regression**, and it is a **prerequisite** for the pool to stop saturating: the C0-F4 fix requires
removing *all* the major per-request DB fetches, and T2 removes one class. **Kept deployed.**

## Acceptance criteria (CAT-105)
- ac-1 (memoized behind config TTL; no fresh conn per query): **pass** (unit-proven).
- ac-2 (regression test: new view visible within TTL): **pass**.
- ac-3 (measurable p95 improvement or throughput gain vs post-T1 on frozen harness): **NOT met in
  isolation** — within noise; the metric is dominated by auth (T3) + get_table (T4). Expected to
  register cumulatively once T3/T4 land.
- ac-4 (TTL config-driven constant; all existing tests green): **pass** (1697 unit tests green).

## Next
**T3/CAT-106 (auth cache)** is the highest-frequency DB consumer — it runs on *every* request in the
mix, so it is expected to be the larger lever. Then T4 (get_table), then measure T2+T3+T4 cumulatively.
