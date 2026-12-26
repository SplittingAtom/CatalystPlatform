YT = "nyc.tlc_raw.yellow_trips"
B = ["duckdb", "datafusion"]
CASES = [
 {"id": "doc.profile", "engines": B, "reps": 2, "sql": f"""SELECT count(fare_amount) AS non_null, count(DISTINCT payment_type) AS distinct_payment_types,
  min(fare_amount) AS min_fare, max(fare_amount) AS max_fare, median(fare_amount) AS p50_fare,
  sum(CASE WHEN fare_amount < 0 THEN 1 ELSE 0 END) AS negative_fares FROM {YT} WHERE source_month = '2025-06-01'"""},
 {"id": "doc.dq", "engines": B, "reps": 2, "sql": f"""SELECT count(vendor_id) AS rows_, count(vendor_id) - count(passenger_count) AS null_passenger_count,
  sum(CASE WHEN dropoff_datetime <= pickup_datetime THEN 1 ELSE 0 END) AS bad_durations,
  sum(CASE WHEN total_amount < 0 THEN 1 ELSE 0 END) AS negative_totals,
  min(pickup_datetime) AS first_pickup, max(pickup_datetime) AS last_pickup FROM {YT} WHERE source_month = '2025-06-01'"""},
 # DuckDB variant OOM-killed a duckdb-query pod on 2026-12-11 (2 tables + subquery in WHERE => full
 # materialization of 201M rows). Never re-enable it on DuckDB.
 {"id": "doc.orphans", "engines": ["datafusion"], "reps": 2, "sql": f"""SELECT count(t.vendor_id) AS orphans FROM {YT} t WHERE t.source_month = '2025-06-01'
  AND NOT EXISTS (SELECT 1 FROM nyc.tlc_raw.taxi_zones z WHERE z.location_id = t.pu_location_id)"""},
 {"id": "doc.timetravel", "engines": B, "reps": 1, "sql": "SELECT count(player_id) AS n FROM mlb.lahman.batting FOR SYSTEM_TIME AS OF '2026-01-01T00:00:00'"},
 {"id": "doc.etl_template_day", "engines": ["duckdb"], "reps": 2, "sql": """SELECT count(vendor_id) AS n FROM (SELECT vendor_id, pickup_datetime,
  CAST(pickup_datetime AS DATE) AS pickup_date, date_diff('minute', pickup_datetime, dropoff_datetime) AS duration_min, source_month FROM (
  SELECT vendor_id, pickup_datetime, dropoff_datetime, source_month FROM nyc.tlc_raw.yellow_trips WHERE source_month = '2025-06-01'
  AND pickup_datetime >= '2025-06-15T00:00:00' AND pickup_datetime < '2025-06-16T00:00:00' AND trip_distance > 0 AND trip_distance < 200
  AND total_amount >= 0 AND total_amount < 1000 LIMIT 2000000000) AS src WHERE dropoff_datetime > pickup_datetime) AS s"""},
]
