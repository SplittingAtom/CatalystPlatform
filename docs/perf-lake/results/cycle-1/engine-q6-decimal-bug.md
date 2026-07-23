# DataFusion decimal-predicate correctness bug (q6) — root cause + repro

**Severity:** HIGH (silent wrong results — "fast but wrong"). **Engine:** rust-flight (DataFusion 43 + iceberg-datafusion 0.4). **Found:** Cycle 1 Part 2, P2-E / CAT-114.

## Symptom
TPC-H q6 returns `revenue = NULL` (zero rows matched) on DataFusion, both at baseline and after Part-2 changes:
```sql
SELECT sum(l_extendedprice * l_discount) AS revenue FROM bench.bench_tpch.lineitem
WHERE l_shipdate >= DATE '1994-01-01' AND l_shipdate < DATE '1995-01-01'
  AND l_discount BETWEEN 0.05 AND 0.07 AND l_quantity < 24;   -- revenue = NULL
```

## Root cause (isolated live)
The `l_discount` column is a **decimal**; any comparison against a **float literal matches ZERO rows**, even though the values exist:

| probe | result | expected |
|---|---|---|
| `SELECT DISTINCT l_discount …` | 0.0, 0.01, …, **0.05, 0.06, 0.07**, …, 0.10 | values present |
| `count(*) WHERE l_shipdate in 1994` | 9,099,165 | ✓ (dates fine) |
| `count(*) WHERE l_quantity < 24` | 27,590,886 | ✓ (int fine) |
| `count(*) WHERE l_discount > 0` | 54,535,113 | ✓ (int literal 0 coerces cleanly) |
| **`count(*) WHERE l_discount = 0.05`** | **0** | ~7.5M ✗ |
| **`count(*) WHERE l_discount >= 0.05 AND <= 0.07`** | **0** | ~22.5M ✗ |
| **`count(*) WHERE l_discount BETWEEN 0.05 AND 0.07`** | **0** | ~22.5M ✗ |

So it is not BETWEEN-specific and not a scan/read bug (values display correctly) — it is **type coercion when comparing a Decimal column to a non-integer float literal**: DataFusion produces a predicate that matches nothing.

## Confirmed workaround
Casting the column to DOUBLE fixes it:
```sql
count(*) WHERE CAST(l_discount AS DOUBLE) >= 0.05 AND CAST(l_discount AS DOUBLE) <= 0.07  -- 16,361,562 ✓
-- full q6 with CAST(l_discount AS DOUBLE) BETWEEN 0.05 AND 0.07:
revenue = 1,230,113,636.01   -- ✓ correct for SF10 (~10× the SF1 ~1.23e8)
```
Decimal *aggregation* is fine (parity: `sum(c_acctbal)` agrees with DuckDB exactly) — only decimal *predicate comparison against float literals* is broken.

## Decision
NOT fixed by rewriting user SQL to inject CASTs on the hot path — that is fragile (must parse every decimal column, changes precision semantics) and masks the defect. Filed as a HIGH correctness bug against the engine. Candidate real fixes: bump datafusion / iceberg-datafusion (decimal-literal coercion was actively fixed upstream after 43), or a targeted planner coercion fix. Until then, decimal range/equality filters on the DataFusion path are unreliable — route such queries to DuckDB or apply the CAST workaround.

**Minimal repro:** `SELECT count(*) FROM bench.bench_tpch.lineitem WHERE l_discount = 0.05` → 0 (should be ~7.5M).
