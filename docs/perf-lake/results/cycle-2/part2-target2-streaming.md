# C2-P2-T2 — DuckDB single-table streaming (↔CAT-92) — RESULT

**Ticket:** CAT-120 · **Commit:** 7de1811 · **Deployed api:** sha256:64e2e45d
(api + scheduler-worker) · **Date:** 2026-07-24

## Problem
`core/query.py::_setup_duckdb_with_tables` loaded every referenced Iceberg table
via `scan.to_arrow()`, which **fully materializes** the table into Arrow before
DuckDB executes. The C1 zero-copy VIEW (CAT-113) removed the *second* copy but the
first (full Arrow) copy still had to be resident — so a 60M-row `lineitem`
aggregate OOM-killed the 6Gi api pod even though the *result* is 4 rows (C0-F1).

## Change
Streaming mode in `_setup_duckdb_with_tables(streaming=True)`: when a query
references **exactly one non-fusion Iceberg table exactly once**, register a
single-pass `scan.to_arrow_batch_reader()` instead of `to_arrow()`. DuckDB pulls
RecordBatches lazily; a hash aggregate consumes them incrementally so the full
table never resides in the pod. All other shapes (joins, self-references, fusion
tables, and the re-scanning pagination/column-stats callers) keep full
materialization. `query_sql` opts in with a materialization-fallback retry
(fail-safe if a single-pass reader is ever double-scanned). Gated by
`DUCKDB_STREAMING` (default on). Single-pass safety enforced by
`_table_scan_count(sql, table) == 1`.

## Evidence (live, deployed sha256:64e2e45d)

### Streaming engages (api logs)
```
INFO core.query: Streaming bench.bench_tpch.region into DuckDB (Arrow batch reader — no full materialization)
INFO core.query: Streaming bench.bench_tpch.orders into DuckDB (Arrow batch reader — no full materialization)
```

### Medium table (orders, 15M) — streams, correct
`SELECT o_orderstatus, count(*) GROUP BY o_orderstatus` → F=7,309,184 · O=7,307,464
· P=383,352 (Σ = 15,000,000) in 4.84s.

### DECISIVE — full lineitem q1-shape aggregate (60M rows)
`SELECT l_returnflag, l_linestatus, count(*), sum(l_quantity), avg(l_extendedprice)
GROUP BY 1,2` — the query that previously OOM-killed the pod on materialization:

| l_returnflag | l_linestatus | cnt | sum_qty |
|---|---|---|---|
| A | F | 14,804,077 | 377,518,399 |
| N | F | 385,998 | 9,851,614 |
| N | O | 29,987,794 | 764,635,193 |
| R | F | 14,808,183 | 377,732,830 |

- **Completed in 21.80s** (was OOM → CrashLoop on full materialization, C0-F1).
- Σ cnt = **59,986,052 = exact known lineitem row count** ✓
- api pod `api-f569584d5-pss6n` **RESTARTS = 0** during and after — no OOM-kill.

### Correctness parity (DuckDB vs DataFusion)
Same aggregate on the flight (DataFusion) endpoint returned **identical** counts
(14804077 / 385998 / 29987794 / 14808183) and sums (377518399 / 9851614 /
764635193 / 377732830). DuckDB 21.8s vs DataFusion 9.9s — DataFusion is faster,
but DuckDB now **completes correctly where it previously could not run at all**.

## Acceptance — MET
- (ac-1) Single non-fusion table referenced once streams; joins/self-refs/fusion
  fall back to materialization. Unit-proven: 10 new tests in
  `tests/unit/test_query_streaming.py` (gating + `_table_scan_count` + correctness).
- (ac-2) Bounded 60M lineitem aggregate completes live, no OOM (RESTARTS=0). ✓
- (ac-3) Pagination/column-stats paths keep `streaming=False`; 80 query/arrow/
  fusion tests green; DuckDB↔DataFusion parity exact. ✓

## Keep / revert
**KEEP.** Correct, reversible (`DUCKDB_STREAMING=false` or revert 7de1811), removes
the last DuckDB full-scan OOM class (C0-F1) for single-table aggregates without
touching join/pagination paths. Trade-off: streamed scans are ~2× slower than a
resident Arrow table would be, but the resident path is not an option at 60M in a
6Gi pod — this converts "impossible" to "works". Multi-table lineitem joins remain
bound by their own memory story (flight spill/4Gi, CAT-110).

## Follow-up (unchanged from Target 1)
q6 revenue on bench lineitem still NULL: money columns were widened decimal→double
at load time (pre-CAT-115-fix data). Closing it is a 60M re-ingest, not an engine
change — deferred with the exact one-line `load_tpch.py::_normalize_type` change.
