| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| etl2.ctas.a_day_split_unpartitioned | default | 1 | 1 | 3517 | 3517 | 107054 |  |
| etl2.ctas.b_day_split_part_day | default | 1 | 1 | 4184 | 4184 | 107054 |  |
| etl2.ctas.c_week_split_unpartitioned | default | 1 | 1 | 6706 | 6706 | 945965 |  |
| etl2.ctas.d_week_split_part_day | default | 1 | 1 | 4614 | 4614 | 945965 |  |
| etl2.ctas.e_week_split_part_month | default | 1 | 1 | 4576 | 4576 | 945965 |  |
| etl2.read.a_day_mixed_where | duckdb | 3 | 3 | 10096 | 2877 | 1 |  |
| etl2.read.b_day_split_where | duckdb | 3 | 3 | 2606 | 2256 | 1 |  |
| etl2.read.c_week_split_where | duckdb | 3 | 3 | 3168 | 3055 | 1 |  |
