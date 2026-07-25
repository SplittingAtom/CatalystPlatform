# Cycle 3 — Report (Operability & Correctness)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 2 @ 8fa52c9 ·
**Deployed:** api sha256:c606a447 (+ scheduler-worker) · **Spec:** c6556106 / cycle-3-spec.md

## Framing
Cycles 1–2 spent the measured perf-bottleneck set (C0-F1..F5, count, write-lock, decimal, lineitem
streaming). Per PROMPT §7's diminishing-returns clause, Cycle 3 banks the **operability / correctness /
security** findings from the Cycle-0 D-review that a live-verified re-audit confirmed still real —
one reversible lever at a time, each proven on the cluster. "Functionality is sacred" makes these
first-class. Levers were sourced from a fresh code audit (`results/cycle-0/bottlenecks.md` cross-checked
against current code) + live endpoint probes.

## Part 1 — Platform / Admin
- **P1-A / CAT-121 — /query-history 500→200.** `query_history` table was absent (committed migration
  `add_query_history.sql` never applied to the live app DB). Applied it (additive: table + 5 indexes +
  updated_at trigger). Live: GET 200, POST records (201), analytics 200.
- **P1-D / CAT-124 — backup/restore authz.** All 6 `config_backup` routes were dependency-free (any
  authed user could download decrypted-S3-cred backups / run destructive restore). Gated with
  `require_super_admin` (returns ANONYMOUS_USER when auth off → no-op default; enforced when on).
  Live (auth ON): claude(user)→403, admin(super_admin) passes the gate.
- **P1-E / CAT-125 — ingestion logger.** `ingestion.py` called `logger.warning` at 6 event-publish
  except sites but never defined `logger` → `NameError` masking the real error. Added the module logger.

## Part 2 — Data path / Engine
- **P2/P1-B / CAT-122 — /count route-shadow + fast-path.** The greedy `{namespace:path}/{table_name}`
  route swallowed `.../count` → 404. Reordered the `/count` route above it, and `count_rows` now uses
  PyIceberg `scan.count()` (manifest row-counts) instead of `scan().to_arrow().num_rows`. Live: region
  count = 5 (was 404); **lineitem count = 59,986,052 with no OOM** (previously would materialize 60M rows).
- **P2/P1-C / CAT-123 — /data scan pushdown.** `/data` GET+POST materialized the whole table then sliced
  (C0-F1 OOM on the exploration path). Now push `limit=offset+limit` into the Iceberg scan when there's
  no server-side filter and no sort; `total_count` comes from `scan.count()`; `/schema` reads the Arrow
  schema from a batch reader (no data scanned). Filtered/sorted requests keep exact-semantics full scan.
  Live: `/data orders limit=3 offset=2` → row_count 3, total_count 15,000,000; `/data lineitem/schema` →
  16 cols, no materialization.

## Re-measure (frozen harness)
k6 15VU/60s (results/cycle-3/k6-remeasure.md): warm **p95 415ms**, p50 190ms, rps 15, **endpoint_errors 0%**
(the 7% http_req_failed is expected 429 rate-limiting, excluded from the budget by design). **No regression.**
1786 unit tests green (1 pre-existing unrelated event-publisher ordering flake); 15 new unit tests
(streaming excluded — that was C2). Verified live on api sha256:c606a447.

## Deferred to Cycle 4/5 (still-real audit findings, higher blast-radius / effort)
- Shield enforcement parity on the **Rust data plane** (`flight-rust` has Shield disabled by deploy;
  masking/row-filter bypass on `:8816/:8817`) — needs flight-rust rebuild + fail-closed change (HIGH sec).
- Shield enforcement on the **`/data/*`** handlers (mirror `/query`).
- **SSRF** resolve-and-validate (DNS-rebind TOCTOU in ingestion URL fetch).
- Lock-guard `_listing_cache` / `_bucket_catalogs` / lazy catalog init (thread-safety under the pool).
- Pre-existing: `config_backup.list_backups()` 500 (backend), event-publisher test-ordering flake.

## Verdict
Cycle 3 KEEP-all: every lever is additive/reversible, live-verified, and fixes a real operability/
correctness/security defect with no measured regression. **Cycle 3 COMPLETE (both parts). NEXT = Cycle 4.**
