| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| push.alias.a_qualified_col | duckdb | 1 | 0 | None | None |  | Failed to load table nyc.tlc_raw.yellow_trips |
| push.alias.b_unqualified_col | duckdb | 2 | 2 | 219 | 218 | 1 |  |
| push.case.a_upper_col | duckdb | 1 | 0 | None | None |  | Failed to load table nyc.tlc_raw.yellow_trips |
| push.dec.a_scale_match | duckdb | 1 | 1 | 3337 | 3337 | 1 |  |
| push.dec.b_scale_mismatch | duckdb | 1 | 0 | None | None |  | Failed to load table tpcds.sf1.store_sales |
| push.filter.a_filter_clause | duckdb | 1 | 1 | 74450 | 74450 | 1 |  |
| push.filter.b_case_when | duckdb | 2 | 2 | 1653 | 660 | 1 |  |
| push.multi.a_in_list | duckdb | 2 | 2 | 1941 | 1890 | 2 |  |
| push.multi.b_between | duckdb | 2 | 2 | 1127 | 321 | 2 |  |
| push.raw.verify_b_retry | duckdb | 1 | 1 | 973 | 973 | 1 |  |
| push.split.a_no_terminator | duckdb | 1 | 1 | 69575 | 69575 | 1 |  |
| push.split.b_limit_terminator | duckdb | 2 | 2 | 2388 | 2304 | 1 |  |
| push.split.c_cte_limit | duckdb | 2 | 2 | 632 | 334 | 1 |  |
| push.split.d_case_in_agg | duckdb | 2 | 2 | 484 | 388 | 1 |  |
| push.ts.a_iso_T | duckdb | 2 | 2 | 544 | 417 | 1 |  |
| push.ts.b_space | duckdb | 1 | 0 | None | None |  | Failed to load table nyc.tlc_raw.yellow_trips |
| push.ts.c_timestamp_keyword | duckdb | 1 | 1 | 77247 | 77247 | 1 |  |
