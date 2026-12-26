| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| skill.count_fast | auto | 1 | 1 | 558 | 558 | 1 |  |
| skill.latest_per_key | datafusion | 1 | 1 | 884 | 884 | 1000 |  |
| skill.latest_per_key | duckdb | 1 | 1 | 210 | 210 | 1000 |  |
| skill.percentiles | datafusion | 1 | 1 | 882 | 882 | 1 |  |
| skill.percentiles | duckdb | 1 | 1 | 356 | 356 | 1 |  |
| skill.split_valid | duckdb | 1 | 1 | 746 | 746 | 1 |  |
| skill.subquery_where_limit | duckdb | 2 | 2 | 1646 | 670 | 1 |  |
| skill.subquery_where_paren_only | duckdb | 1 | 1 | 77075 | 77075 | 1 |  |
| skill.summarize | duckdb | 1 | 1 | 77033 | 77033 | 2 |  |
| skill.summarize_limit | duckdb | 2 | 2 | 3424 | 2571 | 2 |  |
| skill.topn_dim | auto | 1 | 1 | 1822 | 1822 | 10 |  |
| skill.topn_dim | datafusion | 1 | 1 | 1033 | 1033 | 10 |  |
| skill.trend_gold | auto | 1 | 1 | 2068 | 2068 | 57 |  |
| skill.window_in_partition | datafusion | 1 | 1 | 1678 | 1678 | 1 |  |
| skill.window_in_partition | duckdb | 1 | 1 | 759 | 759 | 1 |  |
