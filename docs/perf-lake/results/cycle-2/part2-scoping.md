# Cycle 2 Part 2 — scoping notes (engines)

## Target 1: DataFusion decimal-predicate correctness bug (CAT-115) — HIGH
Bug: `<decimal_col> <op> <non-integer float literal>` matches 0 rows on rust-flight (DataFusion 43 + iceberg-datafusion 0.4). Doc: results/cycle-1/engine-q6-decimal-bug.md.

**Injection points found (rust-flight/src/query/executor.rs):**
- `build_spill_session_context()` @ :80 builds the `SessionContext` (SessionConfig + spill runtime). This is where a custom `AnalyzerRule` / `OptimizerRule` would be registered (via `SessionStateBuilder` → `.with_analyzer_rule(...)`).
- SQL executes at :300 via `self.ctx.sql(&transformed_sql)` — there is already a `transformed_sql` step (table-ref rewriting), so a SQL-level rewrite hook also exists but is fragile (doc rejected CAST injection).

**Fix options (ranked):**
1. **Targeted AnalyzerRule (preferred, contained, no dep risk):** walk the logical plan, find `BinaryExpr` comparing a Decimal-typed expr to a `Literal(Float64)`, and rewrite the literal to a `Decimal128` literal at the column's precision/scale (cast the *literal*, not the column — preserves pushdown + precision). Register on the SessionContext at :80. Needs a repro test + live parity check vs DuckDB on q6.
2. **Dependency bump** datafusion 43 → 44+ (coercion fixed upstream). BLOCKED-ish: iceberg-datafusion 0.4 pins datafusion 43; bumping needs iceberg-datafusion 0.5+/iceberg 0.5+ which likely carries API changes → higher risk, larger rebuild. Fallback only if the AnalyzerRule proves infeasible on DF43's API.

**Verify:** `count(*) WHERE l_discount = 0.05` → ~7.5M (not 0); full q6 revenue ≈ 1,230,113,636 (SF10); parity vs DuckDB. Frozen harness engine suite.

## Target 2: DuckDB full-lineitem streaming/pushdown (C0-F1 follow-up, ↔CAT-92)
`to_arrow()` still materializes the whole result once (core/query.py zero-copy VIEW handles medium tables ≤8M but full 60M lineitem still needs streaming). Lever: stream/chunk the Arrow result or push the aggregate into DuckDB's Iceberg scan so the 60M scan never fully materializes in the 6Gi api pod. NEVER run the DuckDB lineitem suite live at baseline (C0-F1 DoS) — test on a bounded query first.

## Plan
Write cycle-2-part2-spec.md → POST Hadron spec → file tickets (CAT-115 fix + DuckDB streaming) → implement one lever at a time → re-measure Workstream E on the frozen engine suite incl. the correctness-parity diff (§7 step 6). Start with the decimal AnalyzerRule (highest value, contained).
