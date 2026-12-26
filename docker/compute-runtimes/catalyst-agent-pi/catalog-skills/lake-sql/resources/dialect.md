# Dialect portability: DuckDB vs DataFusion

Auto-routing decides the engine by table size, so the same SQL may run on either. Write the
**portable** form unless you pin `engine`. Every row below was executed on both engines against
`mlb.lahman.batting` (or `nyc.tlc_raw.green_trips` for timestamps) on 2026-12-11. Raw data: `scripts/bench-lake/sql-practices/results/dialect.md` in the platform repo.

✅ works · ❌ error · ⚠️ runs but behaves differently

## Use freely (identical on both)

| Construct | Example |
|---|---|
| `QUALIFY` | `QUALIFY row_number() OVER (PARTITION BY k ORDER BY v DESC) = 1` |
| `DISTINCT ON` | `SELECT DISTINCT ON (k) k, v FROM t ORDER BY k, v DESC` |
| `GROUP BY ALL`, `GROUP BY 1` | |
| `SELECT * EXCLUDE (a, b)` | (still reads every other column) |
| aggregate `FILTER (WHERE …)` | ⚠️ on DuckDB, never before a pushdown WHERE (engines (docs/lake-sql/engines.md)); prefer `sum(CASE …)` |
| `median`, `quantile_cont(x, p)`, `percentile_cont(p) WITHIN GROUP (ORDER BY x)` | portable percentiles |
| `count(DISTINCT x)`, `count(DISTINCT (a, b))` on simple types | |
| `x::DOUBLE`, `CAST`, `TRY_CAST` | |
| `date_trunc`, `EXTRACT(… FROM …)`, `date_part`, `CAST(ts AS DATE)` | ⚠️ DataFusion renders `date_trunc` results with `+00:00` |
| `INTERVAL '1 day'` and `INTERVAL 1 DAY` | |
| `ILIKE`, `~` (regex match), `split_part`, `||`, `md5`, `lower/upper` | |
| `coalesce`, `nullif`, `IS DISTINCT FROM`, `greatest`, `least`, `round`, `bool_or` | |
| `ORDER BY … NULLS LAST` | |
| `string_agg(DISTINCT x, ',')` | |
| `unnest([1,2,3])`, `VALUES (…) AS v(a, b)` | |
| `GROUPING SETS`, `ROLLUP`, `UNION ALL` | |
| `JOIN … USING (…)`, `NOT EXISTS` anti-join | |
| windows: `row_number`, `rank`, `lag`, running `sum(…) OVER (… ROWS UNBOUNDED PRECEDING)` | in derived tables, not CTEs (see below) |
| `DESCRIBE SELECT …` | column names differ (`column_type` vs `data_type`) |
| sampling with `WHERE random() < 0.1` | |
| manual pivot: `sum(v) FILTER (WHERE k = 'AL') AS al` or `sum(CASE …)` | |

## Engine-specific: pick the portable replacement

| Need | DuckDB only | DataFusion only | Portable |
|---|---|---|---|
| CTE `WITH x AS (…)` | ✅ | ❌ refused (CAT-320) | derived table `FROM (SELECT …) AS x` |
| approximate distinct | `approx_count_distinct` | `approx_distinct` | `count(DISTINCT x)` (exact was as fast or faster in our tests) |
| approximate percentile | `approx_quantile` | `approx_percentile_cont` | `percentile_cont … WITHIN GROUP` / `median` |
| integer division | `//` | ❌ | `CAST(a / b AS BIGINT)`; see the division trap below |
| format a date | `strftime(ts, '%Y-%m')` | `to_char(ts, '%Y-%m')` | `date_trunc('month', ts)` or `EXTRACT` |
| minutes between timestamps | `date_diff('minute', a, b)` | ❌ | `(extract(epoch FROM b) - extract(epoch FROM a)) / 60.0` |
| regex test | `regexp_matches` | `regexp_like` | `col ~ 'pattern'` |
| JSON fields | `json_extract_string`, `->>` | ❌ | none: pin DuckDB |
| profile | `SUMMARIZE (SELECT …)` | ❌ | min/max/count/count(DISTINCT) aggregates |
| sample | `USING SAMPLE 10%`, `TABLESAMPLE` | ⚠️ `TABLESAMPLE` silently ignored (returns all rows) | `WHERE random() < 0.1` (on DuckDB, never as the pushdown WHERE of a big table) |
| anti join | `ANTI JOIN` | ❌ | `NOT EXISTS (…)` |
| count matching | `count_if(cond)` | ❌ | `sum(CASE WHEN cond THEN 1 ELSE 0 END)` |
| value at max | `arg_max(x, v)` | `first_value(x ORDER BY v DESC)` (aggregate) | `QUALIFY row_number() OVER (ORDER BY v DESC) = 1` |
| hash | `hash(x)` (UBIGINT, don't write it to a table) | ❌ | `md5(x)` |
| series | `generate_series`, `range` | ❌ refused | `unnest([…])` / `VALUES` |
| lists | `array_agg` → JSON array | ⚠️ `array_agg` → `"<complex>"` | `string_agg` |

## Semantic traps (no error, different answer)

| Expression | DuckDB | DataFusion |
|---|---|---|
| `7 / 2` (integers) | 3.5 | **3** |
| `TABLESAMPLE 10 PERCENT` | ~10% | **100%** |
| unaliased `min(col)` | `min(col)` | `min(c_n_t.col)` (internal table name) |
| result column order in `data` | schema order | keys may come back in any order. Read the `schema` array. |

Always write `CAST(a AS DOUBLE) / b` for ratios, and alias every expression.

## Refused or empty on both

- `EXPLAIN …` through `/query/sql` (read-only guard). Use `POST /query/explain` (DuckDB).
- `PIVOT … ON col` without `IN (…)`: refused by the SQL guard. List the values, or pivot manually.
- `LEFT ANTI JOIN`: parser error on both.
- `information_schema`, `SHOW TABLES`: empty on DuckDB, refused on DataFusion. Use the catalog
  APIs or MCP `list_tables` / `describe_table`.
