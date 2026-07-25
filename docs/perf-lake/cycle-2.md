# Cycle 2 — Report

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen)

## Part 1 (Platform/Admin) — COMPLETE
Spec `ff05ecd7` / cycle-2-spec.md; report cycle-2-part1.md. Deployed api `sha256:dc25fe7f`
+ flight-rust cpu=2. Levers: L1/CAT-116 flight cpu 1→2 (single-q −41%, concurrent wall −31%),
L2/CAT-109 /metrics true background daemon (scrapes <120ms always), L3/CAT-117 auth cache
off-loop, L4/CAT-118 Shield fail-open→closed. A–D re-measured: no regression, 0% k6 errors;
D review = SHIP. Follow-up CAT-119 (backlog).

## Part 2 (Engines/Correctness) — Target 1 COMPLETE, Target 2 next
Spec cycle-2-part2-spec.md; evidence results/cycle-2/part2-decimal.md.

### Target 1 — CAT-115 rediagnosed + fixed. Deployed api `sha256:865f0f5b`.
The "DataFusion decimal-predicate bug" was a **misdiagnosis**. Live `EXPLAIN` + `arrow_typeof`
showed the TPC-H money columns are **Float64**, not decimal — the platform's auto-infer create
path (`arrow_type_to_iceberg` → string; `arrow_to_iceberg_type` → string) silently dropped
decimal types, so the benchmark loader widened decimals to double, and exact-equality predicates
(`l_discount = 0.05`) matched 0 rows on float representation drift.

A real Iceberg `decimal(15,2)` fixture proved iceberg-datafusion 0.4 + DataFusion 43 read
decimals as `Decimal128` and filter correctly, **with exact parity vs DuckDB** — the engine is
fine. Fixed at the platform (both inference functions now emit `decimal(p,s)`); verified live
through the bulk auto-infer path (`Decimal128(15,2)`, predicate + parity correct). Commits
26e0a06 + 1c84df9; 28 new unit tests + 159 catalog/iceberg/ingestion tests green.

**Correctness win:** decimal data ingested via auto-infer is no longer silently corrupted to
string; decimal predicates are exact and engine-parity-correct.

**Remaining q6 gap (follow-up):** the bench lineitem money cols are still `double` (widened
pre-fix); q6 on DataFusion still returns NULL — now a data artifact, closed by re-ingesting
lineitem after dropping the loader's decimal→double widening.

### Target 2 — DuckDB full-lineitem streaming/pushdown (↔CAT-92) — COMPLETE. Deployed api `sha256:64e2e45d`.
CAT-120. `_setup_duckdb_with_tables` now streams a single-pass `scan.to_arrow_batch_reader()`
when exactly one non-fusion Iceberg table is referenced exactly once, instead of
`scan.to_arrow()` (which fully materialized the table before DuckDB ran → the 60M-lineitem
OOM, C0-F1). DuckDB pulls RecordBatches lazily; joins/self-refs/fusion/pagination keep
materialization; `query_sql` opts in with a materialization-fallback retry; gated `DUCKDB_STREAMING`.

**Live proof:** the 60M-row lineitem q1-shape aggregate — previously OOM → CrashLoop —
**completes in 21.8s**, Σ cnt = **59,986,052 (exact lineitem count)**, api pod **RESTARTS=0**,
and results match DataFusion exactly (parity). 10 new unit tests; 80 query/arrow/fusion green.
Evidence: results/cycle-2/part2-target2-streaming.md.

## Delta (vs frozen baseline e92f766) — Cycle 2 additions
| metric | baseline | c2 | verdict |
|---|---|---|---|
| decimal predicate correctness (Iceberg decimal col) | decimal→string (corrupted) / wrong | **Decimal128, `=0.05`/BETWEEN/sum correct + DuckDB parity ✓** | platform inference fixed (CAT-115) |
| q6 revenue on bench.lineitem (DataFusion) | NULL | NULL (data still double) | needs lineitem decimal re-ingest (follow-up) |
| duckdb full 60M lineitem aggregate | OOM (full materialization, C0-F1) | **completes 21.8s, exact count + DataFusion parity, RESTARTS=0 ✓** | C2-P2-T2 streaming batch reader (CAT-120) — KEEP |

## Cycle 2 — COMPLETE (both parts). NEXT = Cycle 3.
