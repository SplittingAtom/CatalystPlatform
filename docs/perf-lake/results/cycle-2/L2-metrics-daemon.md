# C2-L2 (CAT-109) — /metrics catalog sweep → true background daemon

**Commit:** 7f2b342 · **Deployed:** api + scheduler-worker `sha256:d24f0bbd` · **Date:** 2026-07-23

## Problem
C0-F4 (CAT-108) moved the catalog sweep off the event loop (`run_in_executor`) + rate-limited it to ~1/5min, but the sweep was still **triggered in-request** by a `/metrics` scrape. So ~1 scrape per 5 min still spawned a ~15s executor job (off-loop, but a thread-pool spike + a stale-by-up-to-300s window). Baseline scorecard P3 follow-up.

## Change
- New background daemon in `core/catalog_metrics.py`: `start_catalog_metrics_daemon()` / `stop_catalog_metrics_daemon()` + `_metrics_collection_loop()` (matches the existing `start_breakdown_refresh_task` pattern). Runs one collection immediately at startup, then every `COLLECTION_INTERVAL_SECONDS` (300s), each tick dispatched into a thread so the loop never blocks.
- Folded the legacy total gauges (`CATALOG_TABLES_TOTAL`/`CATALOG_NAMESPACES_TOTAL`) into the collector (`_collect_legacy_totals`) so **all** catalog gauge work lives on the daemon.
- `collect_metrics(force=True)` lets the daemon's own cadence — not the rate-limit floor — drive collection; the rate-limit stays as a defensive floor for any other caller.
- `/metrics` route (`api/routes/metrics.py`) stripped to pure `generate_latest()`: no catalog/S3 work on any request path.
- Wired into `api/main.py` startup (after storage-breakdown task) + shutdown (cancel).

## Live verification (@ sha256:d24f0bbd, api pod api-556c599fd-n9vsv)
- **Daemon started:** log `catalog metrics daemon started (interval=300s)`.
- **20 consecutive `/metrics` scrapes (in-pod):** 57 29 50 11 111 37 56 58 13 36 24 14 45 55 24 73 12 14 63 43 ms — **all < 200ms, zero 15s outliers.** (Previously, ~1/20 could offload a 15s sweep.)
- **Gauges fresh:** after the first off-loop sweep (~30s post-boot), `catalyst_catalog_tables_total 487`, `catalyst_catalog_namespaces_total 28`, full tier breakdown present. The initial 0.0 window is the first sweep running off-loop — it did **not** slow any of the 20 scrapes taken during it.

## AC verdict
- **ac-1 ✓** daemon starts once at startup + cancels on shutdown (log + `test_daemon_start_stop_lifecycle`).
- **ac-2 ✓** `/metrics` handler does no catalog/S3 work (route rewritten; `test_metrics_route_does_no_catalog_work` asserts the collector import is gone).
- **ac-3 ✓** 20 consecutive scrapes all < 200ms, no 15s outlier.
- **ac-4 ✓** catalog gauges present + non-stale.

## Tests
`tests/unit/test_metrics_endpoint.py` rewritten (route-does-no-catalog-work + daemon lifecycle/force/tick-isolation); `test_catalog_metrics.py` updated for the folded legacy totals + `force`. Both green (18 passed). Full suite green pre-deploy.

## Keep / revert
**KEEP.** Removes the last in-request sweep; fail-safe (on daemon failure gauges go stale but `/metrics` stays cheap). Reversible.
