# Engine suite: tpch.json

| query | rows | duckdb cold/warm ms | datafusion cold/warm ms | parity |
|---|---|---|---|---|
| micro_scan_count | 1 | - | 101928/90506 | - |
| micro_scan_filter | 1 | - | 10046/9775 | - |
| micro_groupby | 4 | - | 17443/17850 | - |
| micro_join2 | 1 | - | 18802/15002 | - |
| tpch_q1 | 4 | - | 43827/42800 | - |
| tpch_q3 | 10 | - | 47374/45304 | - |
| tpch_q5 | - | - | ERR | - |
| tpch_q6 | - | - | ERR | - |
| tpch_q10 | - | - | ERR | - |
