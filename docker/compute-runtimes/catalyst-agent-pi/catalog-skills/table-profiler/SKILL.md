---
name: Table profiler
description: Profile a Catalyst lake table — row count, null rates, cardinality, ranges, percentiles, top values, duplicate keys and data-quality flags — with a bundled script that queries the lake through the Catalyst MCP server, safely on tables of any size. Use when the user asks to profile, summarize, explore, assess the quality of, or "tell me about" a table, or before building features or training sets on an unfamiliar table.
---
# Table profiler

Produce a data profile of one lake table (`catalog.namespace.table`). The bundled
script does the querying: it calls the same Catalyst MCP server as your tools, with
your API key, so the user's permissions and data policies apply.

## Step 1 — Run the profiler

Run it with the bash tool. Resolve the path against this skill's directory.

```sh
python3 scripts/profile_table.py <catalog>.<namespace>.<table>
```

Options:
- `--columns a,b,c` profiles only those columns. Use it for tables with more than 40
  columns, which is how many the script profiles by default.
- `--sample N` sets how many rows are read from a table over 1M rows (default
  100,000, max 500,000).

There is deliberately no row-filter option; see "Never filter a large table" below.

A typical run takes 5–60 s and uses about 2 queries per 8 columns, plus one. Don't
run two profiles at the same time.

### What the script does

1. Reads the schema (`describe_table`) and skips nested and binary columns.
2. Counts rows with a probe that stops after 1,000,001 rows. A table at or under
   1M rows is profiled whole and gets an exact `row_count`. A larger table is
   profiled from its first `--sample` rows, and `row_count` is `"> 1,000,000"`.
3. For each batch of 8 columns, runs one `SUMMARIZE` (type, min, max, approx
   distinct, avg, std, quartiles, null %) and one combined checks query:
   - strings: numeric-looking values, date-looking values, blanks, length range
   - time columns: rows dated in the future
   - numbers: 1st and 99th percentiles
   - key-like columns: exact duplicate count
   - low-cardinality columns: top 5 values with counts
4. Computes the flags, then prints JSON.

It runs one query at a time, at most one every 3.5 s, and waits and retries when the
platform's query rate limit (20 per minute, 200 per hour per user) answers 429. It
stops at the first timeout, because a timed-out query keeps running on the server.

### Reading the output

- `row_count`, `basis` (`full` or `sample`, with a note about how the sample was
  taken)
- `columns[]`: `name`, `type`, `null_pct`, `non_null`, `distinct_approx`, `min`,
  `max`, `avg`, `std`, `q25`, `q50`, `q75`, plus whichever of these were checked:
  `p01`, `p99`, `top` (`[value, count]` pairs), `duplicates`, `future_rows`,
  `string_checks`. Each column ends with its `flags`.
- `not_profiled[]`: columns skipped, with the reason
- `queries`, `elapsed_s`, `aborted`, `errors`

If `aborted` is set, the profile is partial. Report what came back and don't rerun
the same command. On a timeout, rerun with fewer `--columns` or a smaller
`--sample`. On a rate limit, wait a few minutes. Entries in `errors`
are single queries that failed; the rest of the profile is still valid.

If the script exits non-zero, it prints the reason on stderr: a table that wasn't
found, a rejected API key, or missing `CATALYST_MCP_URL` / `CATALYST_API_KEY`. Tell
the user, and fall back to the manual queries below.

## Flags

| flag | meaning |
|------|---------|
| `EMPTY` | every value is null |
| `MOSTLY_NULL` | more than 50% null |
| `CONSTANT` | only one distinct value |
| `LIKELY_KEY` | key-like column with no duplicates in the basis |
| `DUPLICATE_KEY` | at least 90% distinct, yet some values repeat: a key with duplicates |
| `TYPE_SUSPECT` | string column where ≥ 95% of non-blank values parse as a number or a date |
| `BLANK_STRINGS` | blank strings make up more than 1% of rows |
| `OUTLIERS` | min or max sits more than 3 × (p99 − p01) beyond the 1st–99th percentile range: a sentinel value (e.g. 99999) or an error. Not raised for code-like numbers (≤ 20 distinct values). |
| `NEGATIVE` | an amount, price, count, quantity, age or duration column below zero |
| `FUTURE_DATES` | a time column with rows after now |

A flag is a lead, not a verdict. Before reporting one, check whether it has a
plain explanation:
- `NEGATIVE` on a fare can be a refund.
- `TYPE_SUSPECT` on a zip code or account number is often right to keep as a
  string.
- `DUPLICATE_KEY` on a `correlation_id` can be by design.

Say which applies.

## Step 2 — Follow up where it matters

Use `query_sql_readonly` for a few targeted follow-ups, such as examples of
duplicate keys, the rows behind an outlier, or the distribution of a suspicious
column. Keep every follow-up as cheap as the script's own queries:

- **Name your columns.** Only the columns a query mentions are read. `SELECT *`, or
  a query that names no column (a bare `count(*)`), reads every column.
- **Mention the table once.** A single reference streams. A self-join, a CTE used
  twice, or a subquery against the same table loads the whole table into memory.
- **Bound the scan** on tables over 1M rows: wrap it as
  `FROM (SELECT <cols> FROM <table> LIMIT 100000)`.
- **Never filter a large table.** On a table over 1M rows, write no `WHERE` anywhere
  in the query, not even outside the bounded subquery. The engine pushes any
  `WHERE` down into the table scan, where it reads file after file looking for
  matches. A filtered sample of a 327M-row table crashed the shared query service
  for every user. Use `count(*) FILTER (WHERE ...)`, `HAVING`, or `ORDER BY ...
  LIMIT` over the bounded subquery instead; none of those is pushed down. Small
  tables (≤ 1M rows) can be filtered normally.
- **Use approximate aggregates** (`approx_count_distinct`, `approx_quantile`) on
  anything large.
- **Never resend a query that timed out.** Shrink it.
- The script's queries count against the same rate limit as yours, so keep
  follow-ups to a handful.

Examples:

```sql
-- Duplicate keys, with a few examples
SELECT entry_id, count(*) AS n
FROM (SELECT entry_id FROM catalyst.system.events)
GROUP BY entry_id HAVING count(*) > 1 ORDER BY n DESC LIMIT 10

-- What sits beyond p99, on a large table: no WHERE, sort the bounded sample instead
SELECT fare_amount, count(*) AS n
FROM (SELECT fare_amount FROM nyc.taxi_integration.yellowcab LIMIT 100000)
GROUP BY 1 ORDER BY 1 DESC LIMIT 20

-- How many rows cross a threshold, on a large table
SELECT count(*) FILTER (WHERE fare_amount > 150) AS over_150, count(fare_amount) AS nn
FROM (SELECT fare_amount FROM nyc.taxi_integration.yellowcab LIMIT 100000)

-- Rows per month for a time column
SELECT date_trunc('month', ts) AS month, count(ts) AS n
FROM (SELECT ts FROM <table>) GROUP BY 1 ORDER BY 1
```

## Report

Reply in markdown:

1. **Overview**: identifier; row count; the **basis** ("whole table", or "sample of
   100,000 rows: the first rows the scan returned"); columns profiled and skipped.
2. **Columns**: one row per column:
   `column | type | null % | distinct (≈) | min | median | max | top values / notes | flags`.
   Shorten long values to about 30 characters.
3. **Findings**: the 3–7 issues most worth acting on, most important first. Each one
   names the column, gives the evidence (numbers from the profile) and suggests a fix
   or a follow-up query.
4. **Suggested next steps**: likely join keys, candidate entity / feature-view columns
   for the feature store, and a cleaning step for each `TYPE_SUSPECT` or
   `DUPLICATE_KEY` column.

Don't paste the raw JSON unless the user asks for it.

## Notes

- Results reflect the caller's access. Data policies (row filters, column masks) may
  hide rows or values, so the profile describes what *you* can see. If a column comes
  back fully masked, report it as masked, not empty.
- Views (`catalog.namespace.view`) can be profiled the same way.
- Profiling a whole namespace: list its tables, then profile them one at a time and
  report each separately. Never join tables while profiling.
- Without the script, follow the same order by hand: `describe_table`, the bounded
  row probe `SELECT count(*) AS n FROM (SELECT <one column> FROM <table> LIMIT 1000001)`,
  `SUMMARIZE (SELECT <≤ 8 columns> FROM <table> [LIMIT 100000])`, then the follow-ups
  above.
