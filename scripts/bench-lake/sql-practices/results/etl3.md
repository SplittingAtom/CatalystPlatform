| case | engine | n | ok | median ms | min ms | rows | note/error |
|---|---|---|---|---|---|---|---|
| etl3.ctrl.a_partition_plus_colcol_mixed | duckdb | 1 | 1 | 68023 | 68023 | 1 |  |
| etl3.ctrl.b_partition_plus_colcol_split | duckdb | 3 | 3 | 80650 | 70762 | 1 |  |
| etl3.gold.a_from_silver | default | 1 | 1 | 4186 | 4186 | 7338 |  |
| etl3.gold.b_from_bronze_split | default | 1 | 1 | 22219 | 22219 | 7338 |  |
| etl3.gold.verify | duckdb | 1 | 1 | 919 | 919 | 1 |  |
| etl3.gold.verify_b | duckdb | 1 | 0 | None | None |  | Catalog Error: Table with name "sqlbench.trips.zone_daily_from_bronze" does not exist beca |
| etl3.read.a_silver_day | datafusion | 3 | 3 | 172 | 156 | 5 |  |
| etl3.read.a_silver_day | duckdb | 3 | 3 | 377 | 181 | 5 |  |
| etl3.read.b_bronze_day | datafusion | 3 | 3 | 595 | 586 | 5 |  |
| etl3.read.b_bronze_day | duckdb | 1 | 0 | None | None |  | Failed to load table nyc.tlc_raw.yellow_trips |
| etl3.silver.chunk0 | default | 1 | 1 | 7466 | 7466 | 984299 | 2025-06-01..2025-06-08 |
| etl3.silver.chunk1 | default | 1 | 1 | 20721 | 20721 | 960386 | 2025-06-08..2025-06-15 |
| etl3.silver.chunk2 | default | 1 | 1 | 17407 | 17407 | 919056 | 2025-06-15..2025-06-22 |
| etl3.silver.chunk3 | default | 1 | 1 | 19541 | 19541 | 959722 | 2025-06-22..2025-06-29 |
| etl3.silver.chunk4 | default | 1 | 1 | 3831 | 3831 | 228767 | 2025-06-29..2025-07-01 |
| etl3.silver.verify_by_day | duckdb | 1 | 1 | 3945 | 3945 | 30 |  |
| etl3.silver.verify_count | duckdb | 1 | 1 | 242 | 242 | 1 |  |
