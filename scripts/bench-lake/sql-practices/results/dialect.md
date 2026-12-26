| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| dx.agg_case_when | datafusion | 1 | 1 | 133 | 133 | 1 |  |
| dx.agg_case_when | duckdb | 1 | 1 | 184 | 184 | 1 |  |
| dx.agg_filter_clause | datafusion | 1 | 1 | 172 | 172 | 1 |  |
| dx.agg_filter_clause | duckdb | 1 | 1 | 198 | 198 | 1 |  |
| dx.anti_join_keyword | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.anti_join_keyword | duckdb | 1 | 1 | 190 | 190 | 1 |  |
| dx.anti_join_not_exists | datafusion | 1 | 1 | 176 | 176 | 1 |  |
| dx.anti_join_not_exists | duckdb | 1 | 1 | 206 | 206 | 1 |  |
| dx.approx_count_distinct | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.approx_count_distinct | duckdb | 1 | 1 | 196 | 196 | 1 |  |
| dx.approx_distinct | datafusion | 1 | 1 | 197 | 197 | 1 |  |
| dx.approx_distinct | duckdb | 1 | 0 | None | None |  | Catalog Error: Scalar Function with name approx_distinct does not exist!
Did you mean "app |
| dx.approx_percentile_cont | datafusion | 1 | 1 | 128 | 128 | 1 |  |
| dx.approx_percentile_cont | duckdb | 1 | 0 | None | None |  | Catalog Error: Scalar Function with name approx_percentile_cont does not exist!
Did you me |
| dx.approx_quantile | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.approx_quantile | duckdb | 1 | 1 | 188 | 188 | 1 |  |
| dx.arg_max | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.arg_max | duckdb | 1 | 1 | 199 | 199 | 1 |  |
| dx.arrow_json | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.arrow_json | duckdb | 1 | 1 | 206 | 206 | 1 |  |
| dx.bool_and_or | datafusion | 1 | 1 | 95 | 95 | 1 |  |
| dx.bool_and_or | duckdb | 1 | 1 | 183 | 183 | 1 |  |
| dx.cast_ts_to_date | datafusion | 1 | 1 | 193 | 193 | 1 |  |
| dx.cast_ts_to_date | duckdb | 1 | 1 | 260 | 260 | 1 |  |
| dx.coalesce_nullif | datafusion | 1 | 1 | 198 | 198 | 1 |  |
| dx.coalesce_nullif | duckdb | 1 | 1 | 680 | 680 | 1 |  |
| dx.compacted_read | datafusion | 1 | 1 | 385 | 385 | 5 |  |
| dx.compacted_read | duckdb | 1 | 1 | 508 | 508 | 5 |  |
| dx.concat_op | datafusion | 1 | 1 | 131 | 131 | 1 |  |
| dx.concat_op | duckdb | 1 | 1 | 187 | 187 | 1 |  |
| dx.count_distinct_concat | datafusion | 1 | 1 | 86 | 86 | 1 |  |
| dx.count_distinct_concat | duckdb | 1 | 1 | 200 | 200 | 1 |  |
| dx.count_distinct_tuple | datafusion | 1 | 1 | 176 | 176 | 1 |  |
| dx.count_distinct_tuple | duckdb | 1 | 1 | 169 | 169 | 1 |  |
| dx.count_if | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.count_if | duckdb | 1 | 1 | 190 | 190 | 1 |  |
| dx.cte_joined_to_table | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.cte_joined_to_table | duckdb | 1 | 1 | 182 | 182 | 2 |  |
| dx.cte_named_like_word | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.cte_named_like_word | duckdb | 1 | 1 | 195 | 195 | 2 |  |
| dx.cte_reused_twice | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.cte_reused_twice | duckdb | 1 | 1 | 512 | 512 | 3 |  |
| dx.cte_single_ref | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.cte_single_ref | duckdb | 1 | 1 | 180 | 180 | 2 |  |
| dx.date_diff | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.date_diff | duckdb | 1 | 1 | 251 | 251 | 1 |  |
| dx.date_part_extract | datafusion | 1 | 1 | 213 | 213 | 1 |  |
| dx.date_part_extract | duckdb | 1 | 1 | 648 | 648 | 1 |  |
| dx.date_trunc | datafusion | 1 | 1 | 266 | 266 | 1 |  |
| dx.date_trunc | duckdb | 1 | 1 | 1024 | 1024 | 1 |  |
| dx.describe_select | datafusion | 1 | 1 | 109 | 109 | 2 |  |
| dx.describe_select | duckdb | 1 | 1 | 150 | 150 | 2 |  |
| dx.distinct_on | datafusion | 1 | 1 | 489 | 489 | 5 |  |
| dx.distinct_on | duckdb | 1 | 1 | 234 | 234 | 5 |  |
| dx.double_colon_cast | datafusion | 1 | 1 | 160 | 160 | 1 |  |
| dx.double_colon_cast | duckdb | 1 | 1 | 172 | 172 | 1 |  |
| dx.epoch_diff | datafusion | 1 | 1 | 182 | 182 | 1 |  |
| dx.epoch_diff | duckdb | 1 | 1 | 232 | 232 | 1 |  |
| dx.explain | datafusion | 1 | 0 | None | None |  | Only SELECT queries are allowed (got EXPLAIN) |
| dx.explain | duckdb | 1 | 0 | None | None |  | Only SELECT queries are allowed (got EXPLAIN) |
| dx.first_value_agg | datafusion | 1 | 1 | 105 | 105 | 1 |  |
| dx.first_value_agg | duckdb | 1 | 0 | None | None |  | Binder Error: Window functions are not supported here |
| dx.generate_series | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.generate_series | duckdb | 1 | 1 | 151 | 151 | 3 |  |
| dx.greatest_least | datafusion | 1 | 1 | 101 | 101 | 1 |  |
| dx.greatest_least | duckdb | 1 | 1 | 187 | 187 | 1 |  |
| dx.group_by_all | datafusion | 1 | 1 | 255 | 255 | 3 |  |
| dx.group_by_all | duckdb | 1 | 1 | 160 | 160 | 3 |  |
| dx.group_by_ordinal | datafusion | 1 | 1 | 149 | 149 | 3 |  |
| dx.group_by_ordinal | duckdb | 1 | 1 | 161 | 161 | 3 |  |
| dx.grouping_sets | datafusion | 1 | 1 | 133 | 133 | 6 |  |
| dx.grouping_sets | duckdb | 1 | 1 | 187 | 187 | 6 |  |
| dx.hash_fn | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.hash_fn | duckdb | 1 | 1 | 187 | 187 | 1 |  |
| dx.hash_md5 | datafusion | 1 | 1 | 167 | 167 | 1 |  |
| dx.hash_md5 | duckdb | 1 | 1 | 178 | 178 | 1 |  |
| dx.ilike | datafusion | 1 | 1 | 184 | 184 | 1 |  |
| dx.ilike | duckdb | 1 | 1 | 200 | 200 | 1 |  |
| dx.information_schema | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.information_schema | duckdb | 1 | 1 | 186 | 186 | 0 |  |
| dx.int_division | datafusion | 1 | 1 | 77 | 77 | 1 |  |
| dx.int_division | duckdb | 1 | 1 | 166 | 166 | 1 |  |
| dx.integer_div_op | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.integer_div_op | duckdb | 1 | 1 | 153 | 153 | 1 |  |
| dx.interval_quoted | datafusion | 1 | 1 | 66 | 66 | 1 |  |
| dx.interval_quoted | duckdb | 1 | 1 | 712 | 712 | 1 |  |
| dx.interval_unquoted | datafusion | 1 | 1 | 247 | 247 | 1 |  |
| dx.interval_unquoted | duckdb | 1 | 1 | 305 | 305 | 1 |  |
| dx.is_distinct_from | datafusion | 1 | 1 | 220 | 220 | 1 |  |
| dx.is_distinct_from | duckdb | 1 | 1 | 187 | 187 | 1 |  |
| dx.join_using | datafusion | 1 | 1 | 300 | 300 | 1 |  |
| dx.join_using | duckdb | 1 | 1 | 208 | 208 | 1 |  |
| dx.json_extract_string | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.json_extract_string | duckdb | 1 | 1 | 171 | 171 | 1 |  |
| dx.lag_window | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.lag_window | duckdb | 1 | 1 | 183 | 183 | 3 |  |
| dx.left_anti_join | datafusion | 1 | 0 | None | None |  | Parser Error: syntax error at or near "ANTI" |
| dx.left_anti_join | duckdb | 1 | 0 | None | None |  | Parser Error: syntax error at or near "ANTI" |
| dx.list_agg_array_agg | datafusion | 1 | 1 | 93 | 93 | 1 |  |
| dx.list_agg_array_agg | duckdb | 1 | 1 | 182 | 182 | 1 |  |
| dx.median | datafusion | 1 | 1 | 144 | 144 | 1 |  |
| dx.median | duckdb | 1 | 1 | 192 | 192 | 1 |  |
| dx.nulls_last | datafusion | 1 | 1 | 88 | 88 | 1 |  |
| dx.nulls_last | duckdb | 1 | 1 | 227 | 227 | 1 |  |
| dx.percentile_cont_within_group | datafusion | 1 | 1 | 176 | 176 | 1 |  |
| dx.percentile_cont_within_group | duckdb | 1 | 1 | 190 | 190 | 1 |  |
| dx.pivot | datafusion | 1 | 0 | None | None |  | PIVOT without an explicit IN list is not allowed; list the pivot values (PIVOT ... ON col  |
| dx.pivot | duckdb | 1 | 0 | None | None |  | PIVOT without an explicit IN list is not allowed; list the pivot values (PIVOT ... ON col  |
| dx.pivot_manual | datafusion | 1 | 1 | 515 | 515 | 8 |  |
| dx.pivot_manual | duckdb | 1 | 1 | 197 | 197 | 8 |  |
| dx.qualify | datafusion | 1 | 1 | 656 | 656 | 5 |  |
| dx.qualify | duckdb | 1 | 1 | 581 | 581 | 5 |  |
| dx.quantile_cont | datafusion | 1 | 1 | 184 | 184 | 1 |  |
| dx.quantile_cont | duckdb | 1 | 1 | 510 | 510 | 1 |  |
| dx.random_sample | datafusion | 1 | 1 | 76 | 76 | 1 |  |
| dx.random_sample | duckdb | 1 | 1 | 182 | 182 | 1 |  |
| dx.range_fn | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.range_fn | duckdb | 1 | 1 | 158 | 158 | 2 |  |
| dx.regexp_like | datafusion | 1 | 1 | 165 | 165 | 1 |  |
| dx.regexp_like | duckdb | 1 | 0 | None | None |  | Catalog Error: Scalar Function with name regexp_like does not exist!
Did you mean "regexp_ |
| dx.regexp_matches | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.regexp_matches | duckdb | 1 | 1 | 194 | 194 | 1 |  |
| dx.rollup | datafusion | 1 | 1 | 170 | 170 | 6 |  |
| dx.rollup | duckdb | 1 | 1 | 211 | 211 | 6 |  |
| dx.round_decimal | datafusion | 1 | 1 | 124 | 124 | 1 |  |
| dx.round_decimal | duckdb | 1 | 1 | 164 | 164 | 1 |  |
| dx.running_total | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.running_total | duckdb | 1 | 1 | 192 | 192 | 3 |  |
| dx.select_exclude | datafusion | 1 | 1 | 186 | 186 | 2 |  |
| dx.select_exclude | duckdb | 1 | 1 | 678 | 678 | 2 |  |
| dx.show_tables | datafusion | 1 | 0 | None | None |  | Tables must be referenced as catalog.namespace.table |
| dx.show_tables | duckdb | 1 | 1 | 138 | 138 | 0 |  |
| dx.split_part | datafusion | 1 | 1 | 210 | 210 | 1 |  |
| dx.split_part | duckdb | 1 | 1 | 183 | 183 | 1 |  |
| dx.strftime | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.strftime | duckdb | 1 | 1 | 266 | 266 | 1 |  |
| dx.string_agg | datafusion | 1 | 1 | 79 | 79 | 1 |  |
| dx.string_agg | duckdb | 1 | 1 | 188 | 188 | 1 |  |
| dx.subquery_joined_to_table | datafusion | 1 | 1 | 765 | 765 | 2 |  |
| dx.subquery_joined_to_table | duckdb | 1 | 1 | 184 | 184 | 2 |  |
| dx.summarize | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.summarize | duckdb | 1 | 1 | 238 | 238 | 2 |  |
| dx.tablesample | datafusion | 1 | 1 | 479 | 479 | 1 |  |
| dx.tablesample | duckdb | 1 | 1 | 687 | 687 | 1 |  |
| dx.tilde_regex | datafusion | 1 | 1 | 106 | 106 | 1 |  |
| dx.tilde_regex | duckdb | 1 | 1 | 181 | 181 | 1 |  |
| dx.to_char | datafusion | 1 | 1 | 192 | 192 | 1 |  |
| dx.to_char | duckdb | 1 | 0 | None | None |  | Catalog Error: Scalar Function with name to_char does not exist!
Did you mean "to_hours"? |
| dx.try_cast | datafusion | 1 | 1 | 170 | 170 | 1 |  |
| dx.try_cast | duckdb | 1 | 1 | 173 | 173 | 1 |  |
| dx.union_all_two_tables | datafusion | 1 | 1 | 2752 | 2752 | 2 |  |
| dx.union_all_two_tables | duckdb | 1 | 1 | 1773 | 1773 | 2 |  |
| dx.unnest_array | datafusion | 1 | 1 | 108 | 108 | 3 |  |
| dx.unnest_array | duckdb | 1 | 1 | 131 | 131 | 3 |  |
| dx.using_sample | datafusion | 1 | 0 | None | None |  | Query execution failed |
| dx.using_sample | duckdb | 1 | 1 | 161 | 161 | 1 |  |
| dx.values_clause | datafusion | 1 | 1 | 127 | 127 | 2 |  |
| dx.values_clause | duckdb | 1 | 1 | 157 | 157 | 2 |  |
| dx.window_subquery_filter | datafusion | 1 | 1 | 170 | 170 | 5 |  |
| dx.window_subquery_filter | duckdb | 1 | 0 | None | None |  | Failed to load table mlb.lahman.batting |
