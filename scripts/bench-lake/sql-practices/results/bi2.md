| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| bi1.kpi.d_function_on_column | datafusion | 2 | 2 | 30080 | 29682 | 1 |  |
| bi1.kpi.e_partition_plus_event_time | datafusion | 3 | 3 | 1008 | 809 | 1 |  |
| bi1.kpi.e_partition_plus_event_time | duckdb | 3 | 3 | 785 | 698 | 1 |  |
| bi1.kpi.f_count_star_with_filter | datafusion | 3 | 3 | 322 | 199 | 1 |  |
| bi1.kpi.f_count_star_with_filter | duckdb | 3 | 3 | 2461 | 1960 | 1 |  |
| bi1.kpi.g_count_col_with_filter | datafusion | 3 | 3 | 225 | 212 | 1 |  |
| bi1.kpi.g_count_col_with_filter | duckdb | 3 | 3 | 232 | 228 | 1 |  |
| bi1.kpi.h_auto_route | auto | 3 | 3 | 346 | 227 | 1 |  |
| bi2.trend.a_raw_group_partition_col | datafusion | 3 | 3 | 15184 | 14965 | 57 |  |
| bi2.trend.b_raw_group_date_trunc | datafusion | 2 | 2 | 31174 | 30769 | 69 |  |
| bi2.trend.c_gold_rollup | datafusion | 1 | 0 | None | None |  | Query execution failed |
| bi2.trend.c_gold_rollup | duckdb | 3 | 3 | 485 | 179 | 57 |  |
| bi2.trend.d_raw_12_months_in_list | datafusion | 3 | 3 | 2645 | 2546 | 12 |  |
| bi2.trend.d_raw_12_months_in_list | duckdb | 3 | 3 | 15180 | 14850 | 12 |  |
| bi3.zones.a_join_where_df | datafusion | 3 | 3 | 477 | 424 | 10 |  |
| bi3.zones.b_join_filter_in_on | datafusion | 3 | 3 | 648 | 536 | 10 |  |
| bi3.zones.c_agg_subquery_then_join | datafusion | 3 | 3 | 293 | 253 | 10 |  |
| bi3.zones.c_agg_subquery_then_join | duckdb | 1 | 0 | None | None |  | Failed to load table nyc.tlc_raw.taxi_zones |
| bi3.zones.d_gold | datafusion | 1 | 0 | None | None |  | Query execution failed |
| bi3.zones.d_gold | duckdb | 3 | 3 | 284 | 184 | 10 |  |
| bi4.distinct.a_exact | datafusion | 3 | 3 | 263 | 238 | 1 |  |
| bi4.distinct.a_exact | duckdb | 3 | 3 | 257 | 201 | 1 |  |
| bi4.distinct.b_approx_df | datafusion | 3 | 3 | 416 | 245 | 1 |  |
| bi4.distinct.b_approx_duck | duckdb | 3 | 3 | 182 | 171 | 1 |  |
| bi4.distinct.c_exact_all_df | datafusion | 2 | 2 | 4051 | 2632 | 1 |  |
| bi4.distinct.d_approx_all_df | datafusion | 2 | 2 | 11488 | 11406 | 1 |  |
| bi4.pct.a_median | datafusion | 3 | 3 | 599 | 344 | 1 |  |
| bi4.pct.a_median | duckdb | 3 | 3 | 331 | 312 | 1 |  |
| bi4.pct.b_percentile_cont_portable | datafusion | 3 | 3 | 627 | 242 | 1 |  |
| bi4.pct.b_percentile_cont_portable | duckdb | 3 | 3 | 307 | 248 | 1 |  |
| bi4.pct.c_approx_df | datafusion | 3 | 3 | 263 | 236 | 1 |  |
| bi4.pct.c_approx_duck | duckdb | 3 | 3 | 537 | 401 | 1 |  |
| bi5.topn.a_named_cols | datafusion | 3 | 3 | 842 | 342 | 10 |  |
| bi5.topn.a_named_cols | duckdb | 3 | 3 | 1047 | 982 | 10 |  |
| bi5.topn.b_select_star | datafusion | 3 | 3 | 2059 | 1905 | 10 |  |
| bi5.topn.b_select_star | duckdb | 3 | 3 | 2074 | 2037 | 10 |  |
| bi5.topn.c_full_history_df | datafusion | 2 | 2 | 25276 | 24064 | 10 |  |
| sm1.auto.daily | auto | 5 | 5 | 189 | 148 | 100 |  |
| sm1.gold.daily | datafusion | 1 | 0 | None | None |  | Query execution failed |
| sm1.gold.daily | duckdb | 5 | 5 | 238 | 161 | 100 |  |
| sm1.lahman.agg | datafusion | 5 | 5 | 250 | 123 | 26 |  |
| sm1.lahman.agg | duckdb | 5 | 5 | 423 | 175 | 26 |  |
| sm1.lahman.join_on | datafusion | 5 | 5 | 124 | 115 | 10 |  |
| sm1.lahman.join_on | duckdb | 5 | 5 | 259 | 190 | 10 |  |
