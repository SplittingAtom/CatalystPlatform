# C4-P2 — Shield enforcement parity on the DataFusion data plane

**Ticket:** CAT-128 · **Change:** env-only (no rebuild) on `flight-rust` + `k8s/data/flight-rust.yaml`
· **Date:** 2026-07-24

## Problem (security — masking bypass)
The Python `/query` (DuckDB) path enforces Shield data policies (masking/row-filters), fail-closed
since CAT-118. The Rust DataFusion plane (`:8816` Flight / `:8817` HTTP) has the Shield integration
coded (`rust-flight/src/query/executor.rs`, `policy/masking.rs`) but it was **disabled by deploy**:
`k8s/data/flight-rust.yaml` set no `SHIELD_ENABLED`/`SHIELD_URL`, so `ShieldConfig.enabled` defaulted
`false` (`config.rs`) and the policy block was skipped. Result: **every masking/row-filter policy was
bypassed on the data plane** — a client could read raw PII via Flight that `/query` masks.

## Proof (live, decisive)
Fixture `bench.bench_sec.customers` (id/name/email/phone, 3 rows) matches the active
`mask-pii-email` policy (`*.*.customers` → mask email, phone).

| plane | email | phone |
|---|---|---|
| `/query` (Python/DuckDB) — always masked | `a9cd3ef53f649729` … | `99ab8954e499a500` … |
| Flight (DataFusion) **BEFORE** | `alice@x.com`, `bob@y.com`, `cara@z.com` ❌ leaked | `555-0001` … ❌ leaked |
| Flight (DataFusion) **AFTER** | `a9cd3ef53f649729` … ✓ masked | `99ab8954e499a500` … ✓ masked |

The AFTER hashes **match the Python plane byte-for-byte** → exact enforcement parity.

## Change
`kubectl set env deployment/flight-rust SHIELD_ENABLED=true SHIELD_URL=http://shield:8818
PYTHON_API_URL=http://api:8000` (PYTHON_API_URL backs the GBAC group resolver), mirrored into
`k8s/data/flight-rust.yaml` for redeploy durability. **No image rebuild** — the enforcement code
already shipped; only configuration turned it on.

## Controls / no regression
- `bench.bench_tpch.region` count = 5 on Flight (no matching policy → unaffected).
- `bench.bench_tpch.orders` GROUP BY on Flight = 985ms, correct (F/O/P Σ=15M) — no latency regression;
  the C1/C2 engine wins (cpu=2, FairSpillPool, read-lock, count fast-path) are untouched.
- Fail-open preserved (`policy/mod.rs` returns allow-all on Shield error) → a Shield outage cannot
  break the shared data plane. Fully reversible: remove the three env vars + rollout.

## Follow-up (filed)
Rust plane is still **fail-open** on Shield error (unlike the Python path's fail-closed default). A
fail-closed hardening (`policy/mod.rs` → error instead of allow-all, gated by a `SHIELD_FAIL_OPEN`
env like the Python side) needs a flight-rust rebuild — filed as a follow-up, deferred to keep this
lever env-only and low-risk on the shared plane.
