# Cycle 5 Spec — Shield-parity completion (final improvement cycle)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 4 @ 130ba69
(api sha256:f1cd28c4, flight-rust Shield env) · **Author:** Catalyst Perf Agent · **Date:** 2026-07-24

Final improvement cycle. Measured perf headroom is spent (C1+C2); C3/C4 banked operability +
security. Cycle 5 **completes the Shield enforcement parity** across both data planes and closes the
last known masking bypass. Diminishing returns on latency are expected and acceptable per PROMPT §7 —
the value here is closing correctness/security gaps, one reversible lever at a time, verified live.

## Part 1 — Platform (security / operability)
- **P1-A — Shield masking enforcement on the `/data/*` routes.** The exploration endpoints applied no
  Shield policy → a reader got raw, unmasked data, bypassing what `/query` enforces. Mirror the
  `/query` pattern (`_check_table_policies_with_masking` + `apply_masking`, 403 on access-deny),
  preserving the C3 scan pushdown (a Shield row filter forces full materialization). Masking is the
  priority (closes the PII leak on `/data`).
- **P1-B — `config_backup.list_backups()` 500.** Pre-existing backend 500 (surfaced in C3 when the
  super-admin gate let an admin through). Root-cause + minimal graceful fix (e.g. empty list when the
  backup dir is absent). Does not weaken the C4 super-admin gate.

## Part 2 — Engine / data plane (security)
- **P2-A — Rust-plane Shield fail-closed (CAT-129).** `ShieldClient.evaluate()` was fail-open (allow-all
  on Shield error). Now denies the query on Shield error/unreachable unless `SHIELD_FAIL_OPEN=true`,
  defaulting fail-closed to match the Python path (CAT-118). New `ShieldConfig.fail_open` from env.
  Single chokepoint → cascades to access checks + masking. Requires a flight-rust rebuild; deployed
  fail-closed (Shield healthy in steady state → no behavior change; only a Shield *outage* now denies
  instead of leaking). Reversible: `SHIELD_FAIL_OPEN=true` or redeploy `:pre-c5-failclosed`.

## Guardrails (PROMPT §4)
Baseline before change; measure enforcement ON; one lever at a time; re-measure FROZEN harness;
keep-best/revert; flight-rust rebuild carries shared-plane risk → backup image tagged
`:pre-c5-failclosed` (sha256:1338dd9b) for instant rollback; verify steady-state queries + masking
post-deploy; NEVER run raw DuckDB lineitem suite live.
