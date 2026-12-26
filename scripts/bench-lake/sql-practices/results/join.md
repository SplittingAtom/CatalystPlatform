| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| dedup.a_count_dupes_df | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dedup.b_qualify_day | duckdb | 2 | 2 | 721 | 683 | 1 |  |
| dedup.c_distinct_day | duckdb | 2 | 2 | 197 | 175 | 1 |  |
| dedup.d_groupby_day | duckdb | 2 | 2 | 530 | 200 | 1 |  |
| dedup.e_rownumber_subquery_df | datafusion | 1 | 1 | 11065 | 11065 | 1 |  |
| dedup.f_distinct_df | datafusion | 1 | 1 | 1851 | 1851 | 1 |  |
| files.a_small_files_agg | datafusion | 3 | 3 | 2903 | 509 | 5 |  |
| files.a_small_files_agg | duckdb | 3 | 3 | 25125 | 24630 | 5 |  |
| files.b_compact_ctas | default | 1 | 1 | 3677 | 3677 | 354522 |  |
| join.sm.a_where_qualified | datafusion | 2 | 2 | 422 | 140 | 5 |  |
| join.sm.a_where_qualified | duckdb | 1 | 0 | None | None |  | Failed to load table mlb.lahman.people |
| join.sm.b_where_unqualified_one_side | datafusion | 2 | 2 | 393 | 130 | 5 |  |
| join.sm.b_where_unqualified_one_side | duckdb | 1 | 0 | None | None |  | Failed to load table mlb.lahman.people |
| join.sm.c_filter_in_on | datafusion | 2 | 2 | 298 | 254 | 5 |  |
| join.sm.c_filter_in_on | duckdb | 2 | 2 | 731 | 509 | 5 |  |
| join.sm.d_cte_prefilter_limit | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| join.sm.d_cte_prefilter_limit | duckdb | 1 | 0 | None | None |  | Failed to load table mlb.lahman.people |
| join.sm.e_no_filter | datafusion | 2 | 2 | 169 | 144 | 5 |  |
| join.sm.e_no_filter | duckdb | 2 | 2 | 342 | 188 | 5 |  |
| join.star.a_where_qualified | datafusion | 2 | 2 | 1013 | 749 | 10 |  |
| join.star.a_where_qualified | duckdb | 1 | 0 | None | None |  | Failed to load table tpcds.sf1.item |
| join.star.b_filters_in_on | datafusion | 2 | 2 | 1126 | 1061 | 10 |  |
| join.star.b_filters_in_on | duckdb | 2 | 2 | 2484 | 2090 | 10 |  |
| join.star.c_agg_fact_first_on_filters | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| join.star.c_agg_fact_first_on_filters | duckdb | 2 | 2 | 4226 | 3355 | 10 |  |
| join.star.d_semijoin_in | datafusion | 2 | 2 | 1078 | 833 | 10 |  |
| join.star10.a_where | datafusion | 3 | 3 | 6560 | 6320 | 10 |  |
| join.star10.b_literal_keys | datafusion | 3 | 3 | 7587 | 6858 | 10 |  |
| join.star10.c_customer_dim | datafusion | 2 | 2 | 7276 | 7155 | 10 |  |
