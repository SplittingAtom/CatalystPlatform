# Cycle 2 Spec — Part 2 (Engines / Correctness)

**Branch:** perf/lake-cycle-0 · **Baseline:** e92f766 (frozen) · **Prev:** Cycle 2 Part 1 @ 2f28b61 (api sha256:dc25fe7f, flight-rust cpu=2) · **Author:** Catalyst Perf Agent · **Date:** 2026-07-23

Part 2 = engine/correctness levers deferred out of Part 1. Two targets were scoped
(`results/cycle-2/part2-scoping.md`): (1) the DataFusion "decimal-predicate bug"
(CAT-115); (2) DuckDB full-lineitem streaming/pushdown (↔CAT-92). Measure on the
FROZEN harness only. **NEVER run the DuckDB lineitem suite live (C0-F1 DoS).**

---

## Target 1 — CAT-115 "decimal-predicate bug" → REDIAGNOSED + FIXED (this session)

### Investigation (measure-before-change)
Live `EXPLAIN` of the repro (`count(*) WHERE l_discount = 0.05`) showed the plan as
`Filter: l_discount = Float64(0.05)` — **no coercion cast at all**, pushed to the
Iceberg scan as `predicate:[l_discount = 0.05]`. Then `arrow_typeof(l_discount)`
returned **Float64**, not Decimal. All TPC-H money columns
(l_discount/l_quantity/l_extendedprice/l_tax) are Float64.

Root cause traced upstream: the benchmark loader (`scripts/bench-lake/load_tpch.py:69-73`)
**deliberately widens decimals → double** because it believed the platform's
create path "can't express decimal (would silently turn into string)". That belief
was correct for the **arrow-inference** create path:
- `core/catalog.py::arrow_type_to_iceberg` mapped any pyarrow decimal → `"string"`,
  and `create_table_from_arrow` resolved types via the primitive-only `TYPE_MAP`.
- `core/ingestion.py::arrow_to_iceberg_type` (string-matcher, 4 call sites) had no
  decimal branch → also fell through to `"string"`.

So decimals stored via auto-infer were silently corrupted to string; the loader's
defensive double-widening then made exact-equality predicates
(`l_discount = 0.05`) match **0 rows** on float representation drift.

### CAT-115 is DISPROVEN as an engine bug
Decisive experiment: created a real Iceberg `decimal(15,2)` fixture and queried both
engines. **iceberg-datafusion 0.4 reads it as `Decimal128(15,2)`**, and
`= 0.05` / `BETWEEN 0.05 AND 0.07` / `sum()` all return correct values that **agree
exactly with DuckDB (parity ✓)**. The engine handles Iceberg decimals correctly —
the defect was the platform inference path, not DataFusion.

### Change (shipped)
- `arrow_type_to_iceberg` emits `decimal(p, s)` for decimal128/256; the arrow-inference
  consumer routes through `parse_iceberg_type` (the same decimal-capable parser the
  native create path already used) instead of `TYPE_MAP.get(..., StringType())`.
- `arrow_to_iceberg_type` gains a `decimal(p, s)` branch (regex on the type string).
- Commits: 26e0a06 (catalog) + 1c84df9 (ingestion). Deployed api `sha256:865f0f5b`.

### Acceptance — MET
- (ac-1) Auto-infer bulk-ingest of a decimal parquet yields an Iceberg `decimal(p,s)`
  column (verified live: `arrow_typeof` = `Decimal128(15,2)`, was `string` pre-fix). ✓
- (ac-2) `= 0.05` → 3, `BETWEEN 0.05..0.07` → 9, `sum` → 1.65 — identical on DuckDB
  and DataFusion (parity). ✓
- (ac-3) 28 new unit tests + 112 catalog/iceberg + 47 ingestion tests green; no regression. ✓

### Follow-up (NOT this session — the remaining q6 gap)
The **benchmark** `bench.bench_tpch.lineitem` money columns are still stored as `double`
(widened at load time, before this fix), so q6 on the bench table still returns NULL on
DataFusion — a **data** artifact, not an engine/platform bug now. To close q6 end-to-end:
drop the `decimal→double` widening in `load_tpch.py::_normalize_type` (return the
`decimal(p,s)` string, no cast) and re-ingest lineitem. Deferred: 60M-row re-ingest is a
larger data op; the correctness mechanism is already proven on the fixture.

---

## Target 2 — DuckDB full-lineitem streaming/pushdown (↔CAT-92) — NOT STARTED
`to_arrow()` materializes the whole result once; the C1 zero-copy VIEW handles medium
tables ≤8M but full 60M lineitem still needs streaming or aggregate pushdown into the
Iceberg scan so the scan never fully materializes in the 6Gi api pod. Bounded queries
only — never the raw lineitem suite live (C0-F1). This is the next lever.

## Guardrails (from PROMPT §4)
Baseline before change; one lever at a time; re-measure on the FROZEN harness (contract.md
hashes unchanged); keep-best/revert; cluster is NOISY → replicate/interleave k6, discard
the first post-rollout run; NEVER run the DuckDB lineitem suite live (C0-F1 DoS); recover
api CrashLoop via `kubectl delete pod`.
