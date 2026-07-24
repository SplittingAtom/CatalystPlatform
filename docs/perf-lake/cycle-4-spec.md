# Cycle 4 Spec — Security & Concurrency Correctness

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 3 @ 02e12b7
(api sha256:c606a447) · **Author:** Catalyst Perf Agent · **Date:** 2026-07-24

Cycle 4 continues banking the still-real audit findings (measured perf headroom is spent). Focus:
enforcement parity + concurrency safety. One reversible lever at a time, verified live.

## Part 1 — Platform (security / correctness)
- **P1-A — SSRF resolve-and-validate.** `core/scheduler/executors.py::validate_source_url` only
  blocked *literal* private IPs; a hostname resolving to `127.0.0.1`/`169.254.169.254`/`10.x` passed
  and httpx connected (SSRF / cloud-metadata / DNS-rebind TOCTOU). Now resolves via
  `socket.getaddrinfo` and rejects if ANY address is loopback/private/link-local/multicast/reserved/
  unspecified. Literal checks kept. Residual connect-time TOCTOU documented (pinned-IP transport
  out of scope). Acceptance: public host allowed; host→internal IP rejected; unresolvable rejected;
  8 new unit tests.
- **P1-B — catalog cache thread-safety.** The query ThreadPoolExecutor shares one `Catalog`; the
  plain-dict `_listing_cache`/`_bucket_catalogs` + lazy `_catalog` init had check-then-act races.
  Added `threading.Lock`s with double-checked locking (loads outside the lock). `_table_cache`
  (already `KeyedTTLCache`-locked) untouched. Acceptance: 8-thread hammer test passes, no exceptions,
  consistent results; behavior/signatures unchanged.

## Part 2 — Engine / data plane (security)
- **P2-A — Shield enforcement parity on the DataFusion plane.** `flight-rust` shipped the Shield
  masking/row-filter code but it was disabled by deploy → every policy `/query` enforces was bypassed
  on `:8816/:8817` (verified: `bench_sec.customers` email/phone leaked raw on Flight). Enabled via env
  (`SHIELD_ENABLED`, `SHIELD_URL`, `PYTHON_API_URL`) — no rebuild; Flight now masks with byte-identical
  hashes to `/query` (exact parity). bench_tpch (no policy) + latency unaffected. Fail-open preserved.
  Evidence: results/cycle-4/shield-dataplane-parity.md. **Follow-up:** fail-closed hardening on the
  Rust plane needs a flight-rust rebuild — filed, deferred.

## Guardrails (PROMPT §4)
Baseline before change; measure enforcement ON; one lever at a time; re-measure on FROZEN harness;
keep-best/revert; additive/reversible on shared state (bench_* fixtures only; flight-rust Shield env
reversible); NEVER run raw DuckDB lineitem suite live; recover CrashLoop via `kubectl delete pod`.
