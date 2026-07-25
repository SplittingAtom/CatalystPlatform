# Cycle 5 — Report (Shield-parity completion — final improvement cycle)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 4 @ 6a484ae ·
**Deployed:** api sha256:de0796aa (+ scheduler-worker) · flight-rust sha256:4507a811 ·
**Spec:** cc591a6b / cycle-5-spec.md

## Framing
The final improvement cycle. Latency headroom was spent by Cycle 2; Cycles 3–5 banked
operability/correctness/security. Cycle 5 **completes the Shield enforcement parity** — closing the
last known masking bypass (`/data`) and bringing the Rust plane to fail-closed parity with the Python
path — plus a pre-existing operability 500. Diminishing returns on latency, as expected (§7); value is
in closing correctness/security gaps. All levers reversible, verified live.

## Part 1 — Platform (security / operability)
- **P1-A / CAT-130 — Shield masking enforcement on `/data/*`.** The exploration endpoints applied no
  Shield policy → readers got raw, unmasked data (the third and last plane bypassing what `/query`
  enforces). Now `/data` GET+POST/schema/stats run the same `_check_table_policies_with_masking` check
  (403 on access-deny), apply column masking to results, and push row filters into the Iceberg scan
  (`row_filter=`), preserving the C3 limit-pushdown (disabled only when a row filter applies).
  **Live proof:** `bench_sec.customers` email/phone now masked on `/data` **byte-identical** to `/query`
  and Flight (`a9cd3ef53f649729`); `bench_tpch.region` (no policy) unchanged. → Masking parity now holds
  across **all three planes** (DuckDB `/query`, DataFusion Flight, REST `/data`).
- **P1-B / CAT-131 — `config_backup` list 500.** `CatalogBackupService.__init__` eagerly `mkdir`'d the
  backup dir → `PermissionError` on the read-only container FS → 500 on every backup endpoint. Made dir
  creation lazy (write-time); `list_backups` returns empty when the dir is absent. **Live:** super-admin
  `GET /config/catalog-backup/` → **200** `{backups:[],total:0}` (was 500); super-admin gate intact.

## Part 2 — Engine / data plane (security)
- **P2-A / CAT-129 — Rust-plane Shield fail-closed.** `ShieldClient.evaluate()` (the single chokepoint
  for access checks + masking) was fail-open (allow-all on Shield error). Now denies the query on Shield
  error/unreachable unless `SHIELD_FAIL_OPEN=true`, defaulting **fail-closed** to match the Python path
  (CAT-118). New `ShieldConfig.fail_open` from env. Required a flight-rust rebuild (cargo check clean;
  built `sha256:4507a811`; backup `:pre-c5-failclosed` = sha256:1338dd9b for rollback). **Live:** normal
  DataFusion queries work (region=5, Shield healthy → fail-closed path not exercised); masking intact
  (customers masked); `SHIELD_FAIL_OPEN` unset → fail-closed default confirmed. The deny-on-outage path
  is code-verified (compiles + deployed) but not exercised live — taking Shield down on the shared
  cluster to prove a 503 is out of scope; steady-state is unchanged, and the change only alters behavior
  during a Shield outage (where denying is the secure choice).

## Re-measure (frozen harness)
k6 15VU/60s (results/cycle-5/): warm **p95 547ms**, p50 166ms, rps 15, **endpoint_errors 0%**. No
regression despite the added Shield round-trip on the `/data` path (within noise of C3/C4). 14 new unit
tests; affected suites green.

## Verdict
Cycle 5 KEEP-all: Shield enforcement parity completed across all three access planes + fail-closed on
both; a pre-existing 500 fixed. Reversible, live-verified, no regression. **Cycle 5 COMPLETE — the five
improvement cycles are done.** NEXT = final-report finalize + Phase C (Foundry data apps).
