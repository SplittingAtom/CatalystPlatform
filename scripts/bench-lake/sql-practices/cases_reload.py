import importlib.util, os
_s = importlib.util.spec_from_file_location("e2", os.path.join(os.path.dirname(__file__), "cases_etl2.py")); e2 = importlib.util.module_from_spec(_s); _s.loader.exec_module(e2)
SPLIT_LIMIT = e2.silver_split("2025-06-15T00:00:00", "2025-06-16T00:00:00").replace(") AS src", " LIMIT 2000000000) AS src")
CASES = [
  e2.q("reload.a_count_after_delete", "SELECT count(vendor_id) AS n FROM sqlbench.trips_cleaned.yellow_trips WHERE pickup_date = '2025-06-15'", reps=1),
  e2.ctas("reload.b_append_day", SPLIT_LIMIT, "sqlbench.trips_cleaned.yellow_trips", mode="append"),
  e2.q("reload.c_total_after", "SELECT COUNT(*) FROM sqlbench.trips_cleaned.yellow_trips", reps=1),
]
