CASES = [
 {"id":"probe.months","engines":["datafusion"],"reps":1,"sql":"SELECT source_month, count(vendor_id) AS n FROM nyc.tlc_raw.yellow_trips GROUP BY source_month ORDER BY source_month"},
 {"id":"probe.gold_daily","engines":["duckdb"],"reps":1,"sql":"SELECT min(trip_date), max(trip_date), count(trip_date), count(DISTINCT taxi_type) FROM nyc.tlc.daily_summary"},
 {"id":"probe.ss10","engines":["datafusion"],"reps":1,"sql":"SELECT min(ss_sold_date_sk), max(ss_sold_date_sk), count(ss_item_sk) FROM tpcds.sf10.store_sales"},
]
