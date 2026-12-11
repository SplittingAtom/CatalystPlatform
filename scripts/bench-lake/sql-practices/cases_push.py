"""DuckDB pushdown rules: literal formats, first-WHERE capture, FILTER hijack, LIMIT terminator."""
YT = "nyc.tlc_raw.yellow_trips"
DK = ["duckdb"]
M = "source_month = '2025-06-01'"


def q(cid, sql, engines=DK, reps=2):
    return {"id": cid, "engines": list(engines), "reps": reps, "sql": sql}


CASES = [
    # read-after-write retry of the CTAS table that 'did not exist' right after creation
    q("push.raw.verify_b_retry", "SELECT sum(trips) AS trips, count(pickup_date) AS rows_ FROM sqlbench.trips.zone_daily_from_bronze", reps=1),
    # timestamp literal formats (day slice inside the partition)
    q("push.ts.a_iso_T", f"SELECT count(vendor_id) AS n FROM {YT} WHERE {M} AND pickup_datetime >= '2025-06-15T00:00:00' AND pickup_datetime < '2025-06-16T00:00:00'"),
    q("push.ts.b_space", f"SELECT count(vendor_id) AS n FROM {YT} WHERE {M} AND pickup_datetime >= '2025-06-15 00:00:00' AND pickup_datetime < '2025-06-16 00:00:00'", reps=1),
    q("push.ts.c_timestamp_keyword", f"SELECT count(vendor_id) AS n FROM {YT} WHERE {M} AND pickup_datetime >= TIMESTAMP '2025-06-15' AND pickup_datetime < TIMESTAMP '2025-06-16'", reps=1),
    # FILTER (WHERE ...) before the main WHERE hijacks extraction?
    q("push.filter.a_filter_clause", f"SELECT count(vendor_id) FILTER (WHERE tip_amount > 0) AS tipped, count(vendor_id) AS n FROM {YT} WHERE {M}", reps=1),
    q("push.filter.b_case_when", f"SELECT sum(CASE WHEN tip_amount > 0 THEN 1 ELSE 0 END) AS tipped, count(vendor_id) AS n FROM {YT} WHERE {M}"),
    # split filters: the inner (pushable) WHERE needs a clause keyword after it
    q("push.split.a_no_terminator", f"SELECT count(vendor_id) AS n FROM (SELECT vendor_id, pickup_datetime, dropoff_datetime FROM {YT} WHERE {M}) AS s WHERE dropoff_datetime > pickup_datetime", reps=1),
    q("push.split.b_limit_terminator", f"SELECT count(vendor_id) AS n FROM (SELECT vendor_id, pickup_datetime, dropoff_datetime FROM {YT} WHERE {M} LIMIT 2000000000) AS s WHERE dropoff_datetime > pickup_datetime"),
    q("push.split.c_cte_limit", f"WITH s AS (SELECT vendor_id, pickup_datetime, dropoff_datetime FROM {YT} WHERE {M} LIMIT 2000000000) SELECT count(vendor_id) AS n FROM s WHERE dropoff_datetime > pickup_datetime"),
    q("push.split.d_case_in_agg", f"SELECT sum(CASE WHEN dropoff_datetime > pickup_datetime THEN 1 ELSE 0 END) AS n FROM {YT} WHERE {M}"),
    # aliases / case
    q("push.alias.a_qualified_col", f"SELECT count(t.vendor_id) AS n FROM {YT} AS t WHERE t.source_month = '2025-06-01'", reps=1),
    q("push.alias.b_unqualified_col", f"SELECT count(t.vendor_id) AS n FROM {YT} AS t WHERE source_month = '2025-06-01'"),
    q("push.case.a_upper_col", f"SELECT count(vendor_id) AS n FROM {YT} WHERE SOURCE_MONTH = '2025-06-01'", reps=1),
    # IN-list over partitions and BETWEEN
    q("push.multi.a_in_list", f"SELECT source_month, count(vendor_id) AS n FROM {YT} WHERE source_month IN ('2025-05-01', '2025-06-01') GROUP BY source_month"),
    q("push.multi.b_between", f"SELECT source_month, count(vendor_id) AS n FROM {YT} WHERE source_month BETWEEN '2025-05-01' AND '2025-06-01' GROUP BY source_month"),
    # decimal literal scale (tpcds ss_ext_sales_price is decimal(7,2)) on a mid-size table
    q("push.dec.a_scale_match", "SELECT count(ss_item_sk) AS n FROM tpcds.sf1.store_sales WHERE ss_ext_sales_price > 1000.00", reps=1),
    q("push.dec.b_scale_mismatch", "SELECT count(ss_item_sk) AS n FROM tpcds.sf1.store_sales WHERE ss_ext_sales_price > 1000.5", reps=1),
]
