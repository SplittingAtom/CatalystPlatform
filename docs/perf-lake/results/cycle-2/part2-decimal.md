# Cycle 2 Part 2 — Target 1 evidence: decimal type preservation (CAT-115)

## Live investigation (before change)
```
# EXPLAIN  count(*) WHERE l_discount = 0.05   (rust-flight /explain)
Filter: bench_bench_tpch_lineitem.l_discount = Float64(0.05)
  TableScan: ... partial_filters=[l_discount = Float64(0.05)]
FilterExec: l_discount@0 = 0.05
  IcebergTableScan projection:[l_discount] predicate:[l_discount = 0.05]
# -> NO coercion cast. Column is Float64, literal Float64, pushed to scan, matches 0.

arrow_typeof(l_discount)              = Float64        (NOT decimal)
arrow_typeof(l_quantity/ep/tax)      = Float64        (all money cols)
count(*) WHERE l_discount = CAST(0.05 AS DECIMAL(15,2)) = 5,456,880  (≈ 59.98M/11 ✓)
```
Root cause = platform stored these as `double` (loader widened decimal→double because
the auto-infer create path mapped decimal→string). Not an engine bug.

## Decisive experiment — real Iceberg decimal(15,2), both engines
33-row fixture, 11 distinct discounts (0.00..0.10) × 3.

| probe | DataFusion | DuckDB | verdict |
|---|---|---|---|
| `arrow_typeof(d)` | `Decimal128(15, 2)` | (n/a) | engine reads Iceberg decimal natively ✓ |
| `count(*) WHERE d = 0.05` | 3 | 3 | correct + parity ✓ |
| `count(*) WHERE d BETWEEN 0.05 AND 0.07` | 9 | 9 | correct + parity ✓ |
| `sum(d)` | 1.65 | 1.65 | correct + parity ✓ |

**CAT-115 disproven as an engine bug**: iceberg-datafusion 0.4 + DataFusion 43 handle
Iceberg decimal predicates correctly; the defect was upstream in platform inference.

## Fix (shipped, api sha256:865f0f5b)
- `core/catalog.py::arrow_type_to_iceberg` → emits `decimal(p, s)`; `create_table_from_arrow`
  routes through `parse_iceberg_type`. (commit 26e0a06)
- `core/ingestion.py::arrow_to_iceberg_type` → `decimal(p, s)` branch. (commit 1c84df9)
- Tests: 28 new (`tests/unit/test_arrow_type_inference.py`) + 112 catalog/iceberg + 47 ingestion green.

## Post-fix live verification — AUTO-INFER bulk-ingest path (`POST /ingest/bulk`)
Decimal parquet ingested with auto-create (exercises the fixed inference), then queried:

| check | before fix | after fix (DataFusion / DuckDB) |
|---|---|---|
| `arrow_typeof(disc)` | `string` (silent corruption) | `Decimal128(15, 2)` |
| `count(*) WHERE disc = 0.05` | wrong | 3 / 3 ✓ |
| `count(*) WHERE disc BETWEEN 0.05 AND 0.07` | wrong | 9 / 9 ✓ |
| `sum(disc)` | — | 1.65 / 1.65 ✓ |

Probe tables (`dec_probe`, `dec_bulk_probe`) dropped after verification.

## Remaining q6 gap (follow-up, not this session)
`bench.bench_tpch.lineitem` money cols are still `double` (widened at load, pre-fix), so
q6 still returns NULL on DataFusion — a data artifact now. Close by dropping the
decimal→double widening in `load_tpch.py::_normalize_type` and re-ingesting lineitem.
