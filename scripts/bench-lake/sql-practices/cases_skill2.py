YT = "nyc.tlc_raw.yellow_trips"
CASES = [
 {"id": "skill.summarize_limit", "engines": ["duckdb"], "reps": 2, "sql": f"SUMMARIZE (SELECT trip_distance, fare_amount FROM {YT} WHERE source_month = '2025-06-01' LIMIT 2000000000)"},
 {"id": "skill.subquery_where_paren_only", "engines": ["duckdb"], "reps": 1, "sql": f"SELECT count(vendor_id) AS n FROM (SELECT vendor_id FROM {YT} WHERE source_month = '2025-06-01') AS s"},
 {"id": "skill.subquery_where_limit", "engines": ["duckdb"], "reps": 2, "sql": f"SELECT count(vendor_id) AS n FROM (SELECT vendor_id FROM {YT} WHERE source_month = '2025-06-01' LIMIT 2000000000) AS s"},
]
