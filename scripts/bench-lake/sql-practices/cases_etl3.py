"""ETL round 3: chunked month load under the 1M cap, verification, gold builds, split-WHERE control."""
import importlib.util
import os

_spec = importlib.util.spec_from_file_location("e2", os.path.join(os.path.dirname(__file__), "cases_etl2.py"))
e2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e2)
YT, ctas, q, silver_split = e2.YT, e2.ctas, e2.q, e2.silver_split

SILVER = "sqlbench.trips_cleaned.yellow_trips"
PART = [{"source_column": "pickup_date", "transform": "day"}]
CHUNKS = [("2025-06-01", "2025-06-08"), ("2025-06-08", "2025-06-15"), ("2025-06-15", "2025-06-22"),
          ("2025-06-22", "2025-06-29"), ("2025-06-29", "2025-07-01")]

GOLD_SELECT = """SELECT pickup_date, pu_location_id,
       count(vendor_id) AS trips, sum(total_amount) AS revenue, sum(tip_amount) AS tips,
       avg(trip_distance) AS avg_distance_mi, avg(duration_min) AS avg_duration_min
FROM {src} GROUP BY pickup_date, pu_location_id"""

CASES = [
    # control: fallback cannot rescue source_month (not date-named) + a col-vs-col conjunct
    q("etl3.ctrl.a_partition_plus_colcol_mixed",
      f"SELECT count(vendor_id) AS n FROM {YT} WHERE source_month = '2025-06-01' AND dropoff_datetime > pickup_datetime", reps=1),
    q("etl3.ctrl.b_partition_plus_colcol_split",
      f"SELECT count(vendor_id) AS n FROM (SELECT vendor_id, pickup_datetime, dropoff_datetime FROM {YT} WHERE source_month = '2025-06-01') AS s WHERE dropoff_datetime > pickup_datetime", reps=3),
    # chunked silver month: create with first chunk, append the rest
    *[ctas(f"etl3.silver.chunk{i}", silver_split(lo, hi), SILVER, mode="create" if i == 0 else "append",
           partition_by=PART if i == 0 else None, note=f"{lo}..{hi}") for i, (lo, hi) in enumerate(CHUNKS)],
    q("etl3.silver.verify_count", f"SELECT COUNT(*) FROM {SILVER}", reps=1),
    q("etl3.silver.verify_by_day", f"SELECT pickup_date, count(vendor_id) AS n FROM {SILVER} GROUP BY pickup_date ORDER BY pickup_date", reps=1),
    # gold: from silver (small, clean) vs straight from bronze
    ctas("etl3.gold.a_from_silver", GOLD_SELECT.format(src=SILVER), "sqlbench.trips.zone_daily_from_silver"),
    ctas("etl3.gold.b_from_bronze_split",
         GOLD_SELECT.format(src="(" + silver_split("2025-06-01", "2025-07-01") + ") AS s"),
         "sqlbench.trips.zone_daily_from_bronze"),
    q("etl3.gold.verify", "SELECT sum(trips) AS trips, count(pickup_date) AS rows_ FROM sqlbench.trips.zone_daily_from_silver", reps=1),
    q("etl3.gold.verify_b", "SELECT sum(trips) AS trips, count(pickup_date) AS rows_ FROM sqlbench.trips.zone_daily_from_bronze", reps=1),
    # silver read benefits: day filter on day-partitioned silver vs bronze
    q("etl3.read.a_silver_day", f"SELECT pu_location_id, count(vendor_id) AS n, sum(total_amount) AS rev FROM {SILVER} WHERE pickup_date = '2025-06-15' GROUP BY pu_location_id ORDER BY n DESC LIMIT 5", ("duckdb", "datafusion")),
    q("etl3.read.b_bronze_day", f"SELECT pu_location_id, count(vendor_id) AS n, sum(total_amount) AS rev FROM {YT} WHERE source_month = '2025-06-01' AND pickup_datetime >= '2025-06-15' AND pickup_datetime < '2025-06-16' GROUP BY pu_location_id ORDER BY n DESC LIMIT 5", ("duckdb", "datafusion")),
]
