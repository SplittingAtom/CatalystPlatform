# Engine suite: smoke.json

| query | rows | duckdb cold/warm ms | datafusion cold/warm ms | parity |
|---|---|---|---|---|
| point_filter | 10 | 315/226 | 162/161 | ✓ |
| grouped_agg_year | 10 | 196/220 | 122/109 | ✓ |
| career_leaders | 10 | 239/277 | 147/110 | ✓ |
| full_count | 1 | 287/412 | 915/801 | ✓ |
