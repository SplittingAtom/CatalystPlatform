# Cycle 2 — Part 1 Report (Platform / Admin)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 1 @ a329cfd · **Deployed:** api/scheduler-worker `sha256:dc25fe7f`, flight-rust cpu=2 · **Date:** 2026-07-23
**Spec:** ff05ecd7 + docs/perf-lake/cycle-2-spec.md · **Parts:** this = Part 1; Part 2 (engines) = cycle-2-part2-spec.md (next).

Cycle 2 Part 1 shipped **4 attributable levers** from the re-ranked bottleneck list, all deployed + measured on the frozen harness, all kept.

## Delta table (vs Cycle 1)

| metric | Cycle 1 | Cycle 2 | Δ | lever |
|---|---|---|---|---|
| **df single-query (60M groupby, warm)** | 11.1 s | **6.6 s** | **−41%** | L1 flight cpu 1→2 |
| **df concurrent 4× wall** | 15.90 s | **10.95 s** | **−31%** | L1 (throughput +46%) |
| **/metrics scrape (worst case)** | ~15 s rare in-request sweep | **<120 ms always** | in-request sweep eliminated | L2 daemon |
| backend p50 (15 VU) | 215 ms | **~174 ms** | −19% | (no regression; L2/L3) |
| backend p95 (15 VU) | 907 ms | ~0.66–1.14 s | within noise | 0% errors both warm runs |
| auth_enabled miss-path DB read | on event loop | **off loop** | event-loop block removed | L3 |
| Shield on failure | **FAIL-OPEN (silent leak)** | **FAIL-CLOSED (503)** | security hole closed | L4 |

## Levers shipped

- **L1 / CAT-116 — flight-rust CPU 1→2.** tokio worker pool + DataFusion `target_partitions` both derive from `available_parallelism()` (cgroup v2 quota), so 2 vCPU ~doubles query parallelism. Single-query −41%, concurrent 4× wall −31%, tput +46%. cpu=4 deferred (memory-pressure risk vs 4Gi/3072MB spill). k8s/data/flight-rust.yaml. results/cycle-2/L1-flight-cpu.md.
- **L2 / CAT-109 — /metrics true background daemon.** `start_catalog_metrics_daemon` refreshes all catalog gauges off-request on its own cadence (dedicated executor); `/metrics` route = pure `generate_latest`, no catalog/S3 work on any path. No scrape can offload the ~15s sweep or block the loop. 20 scrapes <120ms. core/catalog_metrics.py + api/routes/metrics.py + api/main.py. results/cycle-2/L2-metrics-daemon.md.
- **L3 / CAT-117 — auth_enabled cache off-loop + enable-invalidation.** `cached_is_auth_enabled_async` runs the miss-path DB read in a thread (was on the event loop); `note_auth_enabled_changed` invalidates only on enable (disable stays TTL-delayed, fail-safe). api/middleware/auth.py + api/routes/config_v2.py. results/cycle-2/L3-L4-admin.md.
- **L4 / CAT-118 — Shield fails CLOSED (security).** Audit confirmed FAIL-OPEN: any Shield failure returned `([], [])` → masking + row-filters silently dropped → data leak (data_policies enabled live). Now `_on_shield_failure` blocks the query (503) by default; `SHIELD_FAIL_OPEN=true` explicit opt-out. Steady-state unchanged (Shield-healthy query works live) → no availability cost. config/settings.py + api/routes/query.py. results/cycle-2/L3-L4-admin.md.

## Re-measure A–D (frozen harness)
- **A (k6):** 2 warm runs, **0% errors** — no regression, p50 improved; Shield fail-closed produced no 503s under load (Shield healthy). results/cycle-2/remeasure-ABC.md.
- **B (UI CWV):** unchanged (backend-only diff; `git diff -- ui/` empty).
- **C (admin):** scorecard P2 (Shield) closed, P3 (/metrics) improved to a true daemon, P4 (config) off-loop; P5 (k8s timeouts) → Cycle 3.
- **D (code review):** SHIP, no Critical/High; 1 Medium (daemon shared executor) + 2 Low all FIXED (commit a674c12, deployed dc25fe7f). results/cycle-2/review-code.md.

## Keep / revert
**Kept:** L1, L2, L3, L4 + the review fixes. **Reverted:** none. **Not done (deferred):** cpu=4 (mem-pressure), Shield cached last-known-good fallback (CAT-119 backlog), admin P5 k8s timeouts.

## Follow-ups filed
- **CAT-119** (backlog) — Shield cached last-known-good policy fallback (degrade-not-block). Do not promote.

## Next
**Part 2 (engines):** cycle-2-part2-spec.md — (1) DataFusion decimal-predicate correctness bug CAT-115 via a targeted AnalyzerRule (injection point scoped: rust-flight executor.rs:80/:300; results/cycle-2/part2-scoping.md); (2) DuckDB full-lineitem streaming/pushdown. Re-measure Workstream E on the frozen engine suite incl. the correctness-parity diff.
