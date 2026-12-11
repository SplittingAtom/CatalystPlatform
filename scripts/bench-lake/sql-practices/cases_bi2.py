"""BI round 2: rerun BI1 remainder with the verified-good forms (string literals, no FILTER before WHERE,
DuckDB joins filter in ON, no CTEs for DataFusion)."""
YT = "nyc.tlc_raw.yellow_trips"
M = "source_month = '2025-06-01'"
DF, DK, BOTH = ["datafusion"], ["duckdb"], ["duckdb", "datafusion"]


def q(cid, sql, engines=BOTH, reps=3):
    return {"id": cid, "engines": list(engines), "reps": reps, "sql": sql}


CASES = [
    # KPI variants not yet measured
    q("bi1.kpi.d_function_on_column", f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} WHERE date_trunc('month', pickup_datetime) = '2025-06-01T00:00:00'", DF, 2),
    q("bi1.kpi.e_partition_plus_event_time", f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} WHERE {M} AND pickup_datetime >= '2025-06-10T00:00:00' AND pickup_datetime < '2025-06-17T00:00:00'"),
    q("bi1.kpi.f_count_star_with_filter", f"SELECT count(*) AS trips FROM {YT} WHERE {M}"),
    q("bi1.kpi.g_count_col_with_filter", f"SELECT count(vendor_id) AS trips FROM {YT} WHERE {M}"),
    q("bi1.kpi.h_auto_route", f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} WHERE {M}", ["auto"]),
    # trend: raw full history vs gold
    q("bi2.trend.a_raw_group_partition_col", f"SELECT source_month, count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} GROUP BY source_month ORDER BY source_month", DF),
    q("bi2.trend.b_raw_group_date_trunc", f"SELECT date_trunc('month', pickup_datetime) AS m, count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} GROUP BY 1 ORDER BY 1", DF, 2),
    q("bi2.trend.c_gold_rollup", "SELECT source_month, sum(trips) AS trips, sum(total_usd) AS revenue FROM nyc.tlc.zone_monthly WHERE taxi_type = 'yellow' GROUP BY source_month ORDER BY source_month"),
    q("bi2.trend.d_raw_12_months_in_list", f"SELECT source_month, count(vendor_id) AS trips FROM {YT} WHERE source_month BETWEEN '2025-01-01' AND '2025-12-01' GROUP BY source_month ORDER BY source_month"),
    # fact x dim (one month)
    q("bi3.zones.a_join_where_df", f"SELECT z.borough, z.zone, count(t.vendor_id) AS trips FROM {YT} t JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = t.pu_location_id WHERE t.source_month = '2025-06-01' GROUP BY z.borough, z.zone ORDER BY trips DESC LIMIT 10", DF),
    q("bi3.zones.b_join_filter_in_on", f"SELECT z.borough, z.zone, count(t.vendor_id) AS trips FROM {YT} t JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = t.pu_location_id AND t.source_month = '2025-06-01' GROUP BY z.borough, z.zone ORDER BY trips DESC LIMIT 10", DF),
    q("bi3.zones.c_agg_subquery_then_join", f"SELECT z.borough, z.zone, f.trips FROM (SELECT pu_location_id, count(vendor_id) AS trips FROM {YT} WHERE {M} GROUP BY pu_location_id) f JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = f.pu_location_id ORDER BY f.trips DESC LIMIT 10"),
    q("bi3.zones.d_gold", "SELECT borough, zone, trips FROM nyc.tlc.zone_monthly WHERE source_month = '2025-06-01' AND taxi_type = 'yellow' ORDER BY trips DESC LIMIT 10"),
    # distinct / percentiles, one month
    q("bi4.distinct.a_exact", f"SELECT count(DISTINCT pu_location_id) AS zones FROM {YT} WHERE {M}"),
    q("bi4.distinct.b_approx_df", f"SELECT approx_distinct(pu_location_id) AS zones FROM {YT} WHERE {M}", DF),
    q("bi4.distinct.b_approx_duck", f"SELECT approx_count_distinct(pu_location_id) AS zones FROM {YT} WHERE {M}", DK),
    q("bi4.pct.a_median", f"SELECT median(fare_amount) AS p50 FROM {YT} WHERE {M}"),
    q("bi4.pct.b_percentile_cont_portable", f"SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY fare_amount) AS p95 FROM {YT} WHERE {M}"),
    q("bi4.pct.c_approx_df", f"SELECT approx_percentile_cont(fare_amount, 0.95) AS p95 FROM {YT} WHERE {M}", DF),
    q("bi4.pct.c_approx_duck", f"SELECT approx_quantile(fare_amount, 0.95) AS p95 FROM {YT} WHERE {M}", DK),
    q("bi4.distinct.c_exact_all_df", f"SELECT count(DISTINCT pu_location_id) AS zones FROM {YT}", DF, 2),
    q("bi4.distinct.d_approx_all_df", f"SELECT approx_distinct(pu_location_id) AS zones FROM {YT}", DF, 2),
    # top-N detail rows
    q("bi5.topn.a_named_cols", f"SELECT pickup_datetime, pu_location_id, do_location_id, trip_distance, total_amount FROM {YT} WHERE {M} ORDER BY total_amount DESC LIMIT 10"),
    q("bi5.topn.b_select_star", f"SELECT * FROM {YT} WHERE {M} ORDER BY total_amount DESC LIMIT 10"),
    q("bi5.topn.c_full_history_df", f"SELECT pickup_datetime, pu_location_id, total_amount FROM {YT} ORDER BY total_amount DESC LIMIT 10", DF, 2),
    # small-table dashboards: which engine?
    q("sm1.lahman.agg", "SELECT year_id, count(player_id) AS players, sum(h) AS hits, sum(hr) AS hr FROM mlb.lahman.batting WHERE year_id >= 2000 GROUP BY year_id ORDER BY year_id", BOTH, 5),
    q("sm1.lahman.join_on", "SELECT p.name_first, p.name_last, sum(b.hr) AS hr FROM mlb.lahman.batting b JOIN mlb.lahman.people p ON p.player_id = b.player_id AND b.year_id = 2019 GROUP BY p.name_first, p.name_last ORDER BY hr DESC LIMIT 10", BOTH, 5),
    q("sm1.gold.daily", "SELECT trip_date, trips, total_usd FROM nyc.tlc.daily_summary WHERE taxi_type = 'yellow' AND trip_date >= '2025-06-01' ORDER BY trip_date LIMIT 100", BOTH, 5),
    q("sm1.auto.daily", "SELECT trip_date, trips, total_usd FROM nyc.tlc.daily_summary WHERE taxi_type = 'yellow' AND trip_date >= '2025-06-01' ORDER BY trip_date LIMIT 100", ["auto"], 5),
]
