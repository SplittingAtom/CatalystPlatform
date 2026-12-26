CASES = [{"id": f"golddf.{i}", "engines": ["datafusion"], "reps": 1, "sql": s} for i, s in enumerate([
 "SELECT COUNT(*) FROM nyc.tlc.daily_summary",
 "SELECT trip_date FROM nyc.tlc.daily_summary LIMIT 1",
 "SELECT trips FROM nyc.tlc.daily_summary LIMIT 1",
 "SELECT passengers FROM nyc.tlc.daily_summary LIMIT 1",
 "SELECT taxi_type FROM nyc.tlc.daily_summary LIMIT 1",
 "SELECT fare_usd FROM nyc.tlc.daily_summary LIMIT 1",
 "SELECT location_id FROM nyc.tlc_raw.taxi_zones LIMIT 1",
])]
