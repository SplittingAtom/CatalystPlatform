YT = "nyc.tlc_raw.yellow_trips"
B = ["duckdb", "datafusion"]
def c(i, sql, e=B): return {"id": f"skill.{i}", "engines": e, "reps": 1, "sql": sql}
CASES = [
 c("window_in_partition", f"SELECT count(vendor_id) AS trips FROM {YT} WHERE source_month = '2025-06-01' AND pickup_datetime >= '2025-06-10T00:00:00' AND pickup_datetime < '2025-06-17T00:00:00'"),
 c("split_valid", f"SELECT count(vendor_id) AS valid_trips FROM (SELECT vendor_id, pickup_datetime, dropoff_datetime FROM {YT} WHERE source_month = '2025-06-01' LIMIT 2000000000) AS s WHERE dropoff_datetime > pickup_datetime", ["duckdb"]),
 c("topn_dim", f"SELECT z.borough, z.zone, f.trips FROM (SELECT pu_location_id, count(vendor_id) AS trips FROM {YT} WHERE source_month = '2025-06-01' GROUP BY pu_location_id) AS f JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = f.pu_location_id ORDER BY f.trips DESC LIMIT 10", ["datafusion", "auto"]),
 c("latest_per_key", "SELECT player_id, year_id, team_id FROM mlb.lahman.batting QUALIFY row_number() OVER (PARTITION BY player_id ORDER BY year_id DESC, stint DESC) = 1 LIMIT 1000"),
 c("percentiles", f"SELECT median(fare_amount) AS p50, percentile_cont(0.95) WITHIN GROUP (ORDER BY fare_amount) AS p95 FROM {YT} WHERE source_month = '2025-06-01'"),
 c("summarize", f"SUMMARIZE (SELECT trip_distance, fare_amount FROM {YT} WHERE source_month = '2025-06-01')", ["duckdb"]),
 c("trend_gold", "SELECT source_month, sum(trips) AS trips FROM nyc.tlc.zone_monthly WHERE taxi_type = 'yellow' GROUP BY source_month ORDER BY source_month", ["auto"]),
 c("count_fast", "SELECT COUNT(*) FROM nyc.tlc_raw.yellow_trips", ["auto"]),
]
