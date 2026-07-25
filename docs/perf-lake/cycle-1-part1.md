# Cycle 1 — Part 1 Report (Platform / UI / Admin-config)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Head at wrap-up:** 811d23a
**Frozen harness:** contract.md @ e92f766 — all 4 harness file hashes verified unchanged at re-measure.
**Date:** 2026-07-23

---

## Headline

**C0-F4 RESOLVED** — the ~14s whole-pod API stalls under 15-VU read load are gone.

Root cause (found this cycle): `GET /metrics` (Prometheus scrape, ~every 15s) ran `_update_catalog_metrics()` **synchronously on the asyncio event loop** — sweeping every table (`get_table` = DB + pyiceberg `load_table` S3 `metadata.json` read + snapshot list) → ~15s → **froze the whole pod on the scrape cadence** → uniform ~15s tail on every endpoint incl `/health` (readiness flaps). Immune to every per-request lever (T1 CPU, T2/T3 DB caching, DB_POOL_MAX 10→30) because it was periodic background work on the loop, not per-request work.

Fix (3 parts): run the sweep in a thread executor (commit 9f50791) + `get_table(use_cache=True)` read cache so the sweep is cheap and off the request read paths (T4/71537ec) + raise sweep interval 10s→300s and gate the legacy gauge loop so ~19/20 scrapes return in ~30ms (f09c77c).

---

## Delta table (vs frozen baseline @ e92f766)

| metric | baseline | cycle 1 | Δ | verdict |
|---|---|---|---|---|
| **backend p95 latency (15 VU)** | 13.57 s | **~1.0 s** | **−93%** | ✅ keep — /metrics off the loop + T4 cache |
| backend p50 latency (15 VU) | 267 ms | ~200 ms | −25% | ✅ |
| **backend throughput** | 5.14 req/s | **~14 req/s** | **+2.7×** | ✅ |
| backend error rate (15 VU) | (tail/timeouts) | 0 errors | — | ✅ across 4 warm runs |
| **/metrics scrape latency** | ~15 s (full S3 sweep/scrape) | **~22 ms typical** (rare 5-min sweep ~15s, off-loop) | **−99.8%** | ✅ top operational hazard removed |
| UI admin_config warm LCP | 1520 ms | **200 ms** | **−87%** | ✅ page no longer overlaps the pod-freeze window |
| UI CWV (other routes) | healthy | healthy | ~noise | ✅ C0-F5 confirmed (bottleneck was backend) |

Backend numbers from `results/cycle-1/k6-after-metricsfix-*.json` + `k6-final-confirm.json` (4 warm runs). /metrics + admin from `results/cycle-1/review-admin.md`. UI from `results/cycle-1/ui-cwv.md`.

---

## Workstream results

- **A — backend (k6, 15 VU / 60 s):** ✅ p95 13.57s→~1.0s, tput 5.14→~14 req/s, p50 ~200ms, 0 errors. Evidence: `results/cycle-1/C0-F4-RESOLVED.md` + k6 JSONs.
- **B — UI Core Web Vitals:** ✅ UI stays healthy (CLS≈0, TBT=0 everywhere; no UI code shipped). Only material move: admin_config warm LCP 1520→200ms. `results/cycle-1/ui-cwv.md`.
- **C — admin scorecard:** ✅ 2 of the baseline's top-5 admin improvements delivered — P1 (cache CurrentUser + verified keys = T3) and P3 (make /metrics cheap = C0-F4 fix). Live: /metrics 15s→~22ms; admin reads sub-70ms, no regression; authz enforced (403 for non-admin test user). `results/cycle-1/review-admin.md`.
- **D — code review of the changed surface:** ✅ ship, after fixing 2 regressions the review found (see below). Caching work otherwise sound (bounded, immutable, no auth-bypass, no event-loop regressions). `results/cycle-1/review-code.md`.

---

## Tickets (all `in_review` — correct unattended end state)

| ticket | change | outcome |
|---|---|---|
| CAT-104 (T1) | right-size DuckDB/query threads | **DISPROVEN + reverted** — 0% CFS throttling; CPU ruled out |
| CAT-105 (T2) | cache `_get_available_views()` + fusion identifiers | **KEPT** — correct, unit-proven; isolated k6 within noise |
| CAT-106 (T3) | cache JWT user + verified API keys + `is_auth_enabled` | **KEPT** — security-reviewed SHIP; delivers admin P1 |
| CAT-107 (T4) | cache bucket + Iceberg metadata in `get_table()` | **KEPT** — makes the metrics sweep cheap; enables C0-F4 fix |
| CAT-108 | FIX C0-F4 — /metrics sweep off the event loop | **the resolution** — the −93% p95 win |

## Cycle-1 review fixes (commit 811d23a, deployed digest sha256:3d8c5e2b)

- **HIGH** `commit_table` no longer loads its commit base from the read cache (was `use_cache=True`, violating the get_table write-safety contract) — + regression test.
- **MEDIUM** `update_view`/`delete_view` now invalidate the query-hot-path metadata cache like `create_view` (was create-only) — stale-view resolution closed.
- 1727 unit tests green; deployed + verified live (/metrics cheap, /health responsive during sweep).

## Kept vs reverted

- **Kept:** T2 (views/fusion cache), T3 (auth cache), T4 (get_table read cache), C0-F4 metrics fix, C1-D correctness fixes.
- **Reverted:** T1 (DuckDB threads), the DB_POOL_MAX 10→30 experiment (both disproven, no effect).

## Follow-ups → later cycles

- Make the once-per-5-min ~15s /metrics catalog sweep a **true background daemon** (currently a rare in-request executor offload — one scrape still waits ~15s). *(file as ticket)*
- Baseline admin scorecard items still open: **P2 Shield fail-open → fail-closed** (correctness), **P4 config-cache invalidation across replicas**, **P5 k8s client timeouts + inventory cache**.
- `cached_is_auth_enabled` still does a sync DB read on the event loop on cache miss (LOW; fold into P4).

## Next

**Cycle 1 Part 2 — data & engines** (§7 step 5): DuckDB double-copy (≈CAT-92), rust-flight `SessionContext`/write-lock (≈CAT-85), DataFusion metadata-count, flight mem+spill (≈CAT-87, 1Gi OOM on 6-way join), q6 NULL correctness. Link parked CAT-8x, never promote. Candidate supply-side complement: raise `DB_POOL_MAX`.
