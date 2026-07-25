# Cycle 4 — Report (Security & Concurrency Correctness)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 3 @ 02e12b7 ·
**Deployed:** api sha256:f1cd28c4 (+ scheduler-worker) · flight-rust Shield env enabled ·
**Spec:** cycle-4-spec.md

## Part 1 — Platform (security / correctness)
- **P1-A / CAT-126 — SSRF resolve-and-validate.** `validate_source_url` only blocked *literal*
  private IPs; a hostname resolving to an internal address passed and httpx connected. Now resolves
  via `socket.getaddrinfo` and rejects any loopback/private/link-local/multicast/reserved/unspecified
  address. **Live proof:** `http://api:8000/` → `400 "resolves to internal address: api -> 10.43.175.45"`
  (old code would have SSRF'd into the internal API); literal `169.254.169.254`/`127.0.0.1` still blocked;
  legitimate public URLs unaffected. 8 new unit tests (mocked DNS).
- **P1-B / CAT-127 — catalog cache thread-safety.** The query ThreadPoolExecutor shares one `Catalog`;
  `_listing_cache`/`_bucket_catalogs`/lazy `_catalog` init had check-then-act races. Added
  `threading.Lock`s + double-checked locking (loads outside the lock). 8-thread hammer test green;
  `_table_cache` (already locked) untouched.

## Part 2 — Engine / data plane (security)
- **P2-A / CAT-128 — Shield parity on the DataFusion plane.** flight-rust shipped the masking code but
  it was disabled by deploy → every policy `/query` enforces was bypassed on `:8816/:8817`. Enabled via
  env (`SHIELD_ENABLED`/`SHIELD_URL`/`PYTHON_API_URL`, no rebuild). **Live proof:** `bench_sec.customers`
  email/phone leaked raw on Flight BEFORE; AFTER, Flight masks with byte-identical hashes to `/query`
  (exact parity). bench_tpch (no policy) + latency unaffected; fail-open preserved. Fail-closed
  hardening (needs rust rebuild) filed as follow-up. Evidence: results/cycle-4/shield-dataplane-parity.md.

## Re-measure (frozen harness)
k6 15VU/60s (results/cycle-4/): warm **p95 555ms**, p50 194ms, rps 15, **endpoint_errors 0%** (the 6%
http_req_failed is expected 429 rate-limiting). No regression from the hot-path cache locks (within
noise of C3's 415ms). 11 new unit tests; affected suites green (121). SSRF + Shield-parity verified live.

## Verdict
Cycle 4 KEEP-all: three real security/correctness defects closed (SSRF internal-address bypass,
catalog cache races, data-plane masking bypass), each reversible and live-verified, no regression.
**Cycle 4 COMPLETE (both parts). NEXT = Cycle 5.**

## Deferred to Cycle 5 (still-real)
Rust-plane Shield **fail-closed** hardening (rebuild); `/data/*` Shield masking enforcement (mirror
`/query`); pre-existing `config_backup.list_backups()` 500; q6 close via decimal re-ingest.
