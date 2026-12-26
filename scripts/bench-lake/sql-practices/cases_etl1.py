"""ETL round 1: bronze nyc.tlc_raw.yellow_trips -> silver sqlbench.trips_cleaned -> gold sqlbench.trips.
CTAS always runs its source SELECT on DuckDB (no engine routing)."""
YT = "nyc.tlc_raw.yellow_trips"
D = ["default"]

SILVER_COLS = """
    vendor_id,
    pickup_datetime,
    dropoff_datetime,
    CAST(pickup_datetime AS DATE) AS pickup_date,
    CAST(passenger_count AS INTEGER) AS passenger_count,
    trip_distance,
    pu_location_id,
    do_location_id,
    payment_type,
    fare_amount,
    tip_amount,
    total_amount,
    date_diff('minute', pickup_datetime, dropoff_datetime) AS duration_min,
    source_month"""
SILVER_WHERE = """source_month = '2025-06-01'
  AND pickup_datetime >= '2025-06-01' AND pickup_datetime < '2025-07-01'
  AND dropoff_datetime > pickup_datetime
  AND trip_distance > 0 AND trip_distance < 200
  AND total_amount >= 0 AND total_amount < 1000"""


def ctas(cid, sql, target, mode="create", partition_by=None, note=""):
    extra = {"target_table": target, "mode": mode}
    if partition_by:
        extra["partition_by"] = partition_by
    return {"id": cid, "engines": D, "reps": 1, "endpoint": "/query/ctas", "extra": extra, "sql": sql, "note": note}


def q(cid, sql, engines=("duckdb", "datafusion"), reps=1):
    return {"id": cid, "engines": list(engines), "reps": reps, "sql": sql}


CASES = [
    # source size we are about to transform
    q("etl1.src.count_month", f"SELECT count(vendor_id) AS n FROM {YT} WHERE {SILVER_WHERE}", ("datafusion",)),
    # E1: one-shot month CTAS (does the 1M result cap truncate a write?)
    ctas("etl1.silver.a_month_one_shot", f"SELECT {SILVER_COLS} FROM {YT} WHERE {SILVER_WHERE}",
         "sqlbench.trips_cleaned.yellow_2025_06_oneshot", note="full month in one CTAS"),
    q("etl1.silver.a_verify", "SELECT count(*) AS n FROM sqlbench.trips_cleaned.yellow_2025_06_oneshot", ("duckdb",)),
    # E2: one day CTAS create (sizing a per-day slice), partitioned by day
    ctas("etl1.silver.b_day_create_partitioned",
         f"SELECT {SILVER_COLS} FROM {YT} WHERE {SILVER_WHERE.replace("< '2025-07-01'", "< '2025-06-02'")}",
         "sqlbench.trips_cleaned.yellow_daily", partition_by=[{"source_column": "pickup_date", "transform": "identity"}],
         note="day 1 create, partition by pickup_date"),
]
