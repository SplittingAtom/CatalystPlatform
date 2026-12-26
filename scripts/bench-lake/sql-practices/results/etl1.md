| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| etl1.silver.a_month_one_shot | default | 1 | 1 | 27126 | 27126 | 1000000 | full month in one CTAS |
| etl1.silver.a_verify | duckdb | 1 | 1 | 1342 | 1342 | 1 |  |
| etl1.silver.b_day_create_partitioned | default | 1 | 1 | 22422 | 22422 | 125859 | day 1 create, partition by pickup_date |
| etl1.src.count_month | datafusion | 1 | 1 | 2414 | 2414 | 1 |  |
