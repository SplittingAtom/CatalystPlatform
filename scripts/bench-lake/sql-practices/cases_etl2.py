"""ETL round 2: decompose CTAS cost (source read vs write), split-WHERE fix, partitioned writes, chunk size."""
YT = "nyc.tlc_raw.yellow_trips"

COLS_RAW = ("vendor_id, pickup_datetime, dropoff_datetime, passenger_count, trip_distance, pu_location_id, "
            "do_location_id, payment_type, fare_amount, tip_amount, total_amount, source_month")
DERIVED = """vendor_id, pickup_datetime, dropoff_datetime,
    CAST(pickup_datetime AS DATE) AS pickup_date,
    CAST(passenger_count AS INTEGER) AS passenger_count,
    trip_distance, pu_location_id, do_location_id, payment_type,
    fare_amount, tip_amount, total_amount,
    date_diff('minute', pickup_datetime, dropoff_datetime) AS duration_min,
    source_month"""


def pushable(lo, hi):
    # every conjunct is `col OP literal` with plain string literals -> pyiceberg can push it all
    return (f"source_month = '2025-06-01' AND pickup_datetime >= '{lo}' AND pickup_datetime < '{hi}' "
            "AND trip_distance > 0 AND trip_distance < 200 AND total_amount >= 0 AND total_amount < 1000")


def silver_mixed(lo, hi):
    # the round-1 shape: one WHERE with a col-vs-col predicate -> pushdown lost
    return f"SELECT {DERIVED} FROM {YT} WHERE {pushable(lo, hi)} AND dropoff_datetime > pickup_datetime"


def silver_split(lo, hi):
    # first WHERE (inner) is fully pushable; the non-pushable rule lives in the outer WHERE
    return (f"SELECT {DERIVED} FROM (SELECT {COLS_RAW} FROM {YT} WHERE {pushable(lo, hi)}) AS src "
            "WHERE dropoff_datetime > pickup_datetime")


def ctas(cid, sql, target, mode="create", partition_by=None, note=""):
    extra = {"target_table": target, "mode": mode}
    if partition_by:
        extra["partition_by"] = partition_by
    return {"id": cid, "engines": ["default"], "reps": 1, "endpoint": "/query/ctas", "extra": extra, "sql": sql, "note": note}


def q(cid, sql, engines=("duckdb",), reps=3):
    return {"id": cid, "engines": list(engines), "reps": reps, "sql": sql}


DAY = ("2025-06-02", "2025-06-03")
WEEK = ("2025-06-09", "2025-06-16")
PART_DAY = [{"source_column": "pickup_date", "transform": "identity"}]

CASES = [
    # source-read cost only (aggregate over the exact silver SELECT; nothing written)
    q("etl2.read.a_day_mixed_where", f"SELECT count(vendor_id) AS n, sum(duration_min) AS d FROM ({silver_mixed(*DAY)}) AS s"),
    q("etl2.read.b_day_split_where", f"SELECT count(vendor_id) AS n, sum(duration_min) AS d FROM ({silver_split(*DAY)}) AS s"),
    q("etl2.read.c_week_split_where", f"SELECT count(vendor_id) AS n, sum(duration_min) AS d FROM ({silver_split(*WEEK)}) AS s"),
    # write cost
    ctas("etl2.ctas.a_day_split_unpartitioned", silver_split(*DAY), "sqlbench.trips_cleaned.y_day_unpart"),
    ctas("etl2.ctas.b_day_split_part_day", silver_split(*DAY), "sqlbench.trips_cleaned.y_day_part", partition_by=PART_DAY),
    ctas("etl2.ctas.c_week_split_unpartitioned", silver_split(*WEEK), "sqlbench.trips_cleaned.y_week_unpart"),
    ctas("etl2.ctas.d_week_split_part_day", silver_split(*WEEK), "sqlbench.trips_cleaned.y_week_part", partition_by=PART_DAY),
    ctas("etl2.ctas.e_week_split_part_month", silver_split(*WEEK), "sqlbench.trips_cleaned.y_week_part_m",
         partition_by=[{"source_column": "pickup_date", "transform": "month"}]),
]
