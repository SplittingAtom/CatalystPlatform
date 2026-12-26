"""BI round 1: big partitioned fact (nyc.tlc_raw.yellow_trips, 201M rows, 57 monthly
partitions on source_month), gold rollups (nyc.tlc.*), TPC-DS star joins, small tables."""
YT = "nyc.tlc_raw.yellow_trips"
M = "DATE '2025-06-01'"
DF = ["datafusion"]
BOTH = ["duckdb", "datafusion"]

CASES = [
    # --- BI1: single-month KPI on a 201M-row fact: how to express the time filter
    {"id": "bi1.kpi.a_partition_date_literal", "engines": BOTH,
     "sql": f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue, avg(trip_distance) AS avg_mi FROM {YT} WHERE source_month = {M}"},
    {"id": "bi1.kpi.b_partition_string_literal", "engines": BOTH,
     "sql": f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue, avg(trip_distance) AS avg_mi FROM {YT} WHERE source_month = '2025-06-01'"},
    {"id": "bi1.kpi.c_event_time_range", "engines": BOTH,
     "sql": f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue, avg(trip_distance) AS avg_mi FROM {YT} WHERE pickup_datetime >= TIMESTAMP '2025-06-01' AND pickup_datetime < TIMESTAMP '2025-07-01'"},
    {"id": "bi1.kpi.d_function_on_column", "engines": DF,
     "sql": f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue, avg(trip_distance) AS avg_mi FROM {YT} WHERE date_trunc('month', pickup_datetime) = TIMESTAMP '2025-06-01'"},
    {"id": "bi1.kpi.e_partition_plus_event_time", "engines": BOTH,
     "sql": f"SELECT count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} WHERE source_month = {M} AND pickup_datetime >= TIMESTAMP '2025-06-10' AND pickup_datetime < TIMESTAMP '2025-06-17'"},
    {"id": "bi1.kpi.f_count_star_with_filter", "engines": BOTH,
     "sql": f"SELECT count(*) AS trips FROM {YT} WHERE source_month = {M}"},

    # --- BI2: all-history monthly trend: raw vs gold
    {"id": "bi2.trend.a_raw_group_partition_col", "engines": DF,
     "sql": f"SELECT source_month, count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} GROUP BY source_month ORDER BY source_month"},
    {"id": "bi2.trend.b_raw_group_date_trunc", "engines": DF, "reps": 2,
     "sql": f"SELECT date_trunc('month', pickup_datetime) AS m, count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} GROUP BY 1 ORDER BY 1"},
    {"id": "bi2.trend.c_gold_rollup", "engines": BOTH,
     "sql": "SELECT source_month, sum(trips) AS trips, sum(total_usd) AS revenue FROM nyc.tlc.zone_monthly WHERE taxi_type = 'yellow' GROUP BY source_month ORDER BY source_month"},

    # --- BI3: fact x dimension (top pickup zones, one month)
    {"id": "bi3.zones.a_join_then_agg", "engines": BOTH,
     "sql": f"SELECT z.borough, z.zone, count(t.vendor_id) AS trips, sum(t.total_amount) AS revenue FROM {YT} t JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = t.pu_location_id WHERE t.source_month = {M} GROUP BY z.borough, z.zone ORDER BY trips DESC LIMIT 10"},
    {"id": "bi3.zones.b_agg_then_join", "engines": BOTH,
     "sql": f"WITH f AS (SELECT pu_location_id, count(vendor_id) AS trips, sum(total_amount) AS revenue FROM {YT} WHERE source_month = {M} GROUP BY pu_location_id) SELECT z.borough, z.zone, f.trips, f.revenue FROM f JOIN nyc.tlc_raw.taxi_zones z ON z.location_id = f.pu_location_id ORDER BY f.trips DESC LIMIT 10"},
    {"id": "bi3.zones.c_gold", "engines": BOTH,
     "sql": "SELECT borough, zone, trips, total_usd AS revenue FROM nyc.tlc.zone_monthly WHERE source_month = DATE '2025-06-01' AND taxi_type = 'yellow' ORDER BY trips DESC LIMIT 10"},

    # --- BI4: distinct counts and percentiles (one month; DF also all-history)
    {"id": "bi4.distinct.a_exact_month", "engines": BOTH,
     "sql": f"SELECT count(DISTINCT pu_location_id) AS zones, count(DISTINCT CAST(pickup_datetime AS DATE)) AS days FROM {YT} WHERE source_month = {M}"},
    {"id": "bi4.distinct.b_approx_month_df", "engines": DF,
     "sql": f"SELECT approx_distinct(pu_location_id) AS zones FROM {YT} WHERE source_month = {M}"},
    {"id": "bi4.distinct.b_approx_month_duck", "engines": ["duckdb"],
     "sql": f"SELECT approx_count_distinct(pu_location_id) AS zones FROM {YT} WHERE source_month = {M}"},
    {"id": "bi4.median.a_exact", "engines": BOTH,
     "sql": f"SELECT median(fare_amount) AS p50 FROM {YT} WHERE source_month = {M}"},
    {"id": "bi4.median.b_approx_df", "engines": DF,
     "sql": f"SELECT approx_percentile_cont(fare_amount, 0.5) AS p50, approx_percentile_cont(fare_amount, 0.95) AS p95 FROM {YT} WHERE source_month = {M}"},
    {"id": "bi4.median.b_approx_duck", "engines": ["duckdb"],
     "sql": f"SELECT approx_quantile(fare_amount, 0.5) AS p50, approx_quantile(fare_amount, 0.95) AS p95 FROM {YT} WHERE source_month = {M}"},
    {"id": "bi4.distinct.c_exact_all_df", "engines": DF, "reps": 2,
     "sql": f"SELECT count(DISTINCT pu_location_id) AS zones FROM {YT}"},
    {"id": "bi4.distinct.d_approx_all_df", "engines": DF, "reps": 2,
     "sql": f"SELECT approx_distinct(pu_location_id) AS zones FROM {YT}"},

    # --- BI5: top-N detail rows
    {"id": "bi5.topn.a_order_limit_month", "engines": BOTH,
     "sql": f"SELECT pickup_datetime, pu_location_id, do_location_id, trip_distance, total_amount FROM {YT} WHERE source_month = {M} ORDER BY total_amount DESC LIMIT 10"},
    {"id": "bi5.topn.b_select_star_month", "engines": BOTH,
     "sql": f"SELECT * FROM {YT} WHERE source_month = {M} ORDER BY total_amount DESC LIMIT 10"},

    # --- TPC-DS star join (Q3-like): brand revenue for a manufacturer in November
    {"id": "ds1.q3.a_classic_join_sf10", "engines": DF,
     "sql": "SELECT d.d_year, i.i_brand_id, i.i_brand, sum(ss.ss_ext_sales_price) AS sum_agg FROM tpcds.sf10.date_dim d JOIN tpcds.sf10.store_sales ss ON d.d_date_sk = ss.ss_sold_date_sk JOIN tpcds.sf10.item i ON ss.ss_item_sk = i.i_item_sk WHERE i.i_manufact_id = 128 AND d.d_moy = 11 GROUP BY d.d_year, i.i_brand, i.i_brand_id ORDER BY d.d_year, sum_agg DESC, i.i_brand_id LIMIT 100"},
    {"id": "ds1.q3.b_semijoin_in_sf10", "engines": DF,
     "sql": "SELECT d.d_year, i.i_brand_id, i.i_brand, sum(ss.ss_ext_sales_price) AS sum_agg FROM tpcds.sf10.store_sales ss JOIN tpcds.sf10.date_dim d ON d.d_date_sk = ss.ss_sold_date_sk JOIN tpcds.sf10.item i ON ss.ss_item_sk = i.i_item_sk WHERE ss.ss_item_sk IN (SELECT i_item_sk FROM tpcds.sf10.item WHERE i_manufact_id = 128) AND ss.ss_sold_date_sk IN (SELECT d_date_sk FROM tpcds.sf10.date_dim WHERE d_moy = 11) AND i.i_manufact_id = 128 AND d.d_moy = 11 GROUP BY d.d_year, i.i_brand, i.i_brand_id ORDER BY d.d_year, sum_agg DESC, i.i_brand_id LIMIT 100"},
    {"id": "ds1.q3.c_classic_join_sf1", "engines": BOTH,
     "sql": "SELECT d.d_year, i.i_brand_id, i.i_brand, sum(ss.ss_ext_sales_price) AS sum_agg FROM tpcds.sf1.date_dim d JOIN tpcds.sf1.store_sales ss ON d.d_date_sk = ss.ss_sold_date_sk JOIN tpcds.sf1.item i ON ss.ss_item_sk = i.i_item_sk WHERE i.i_manufact_id = 128 AND d.d_moy = 11 GROUP BY d.d_year, i.i_brand, i.i_brand_id ORDER BY d.d_year, sum_agg DESC, i.i_brand_id LIMIT 100"},
    {"id": "ds1.q3.d_narrow_cte_sf1", "engines": BOTH,
     "sql": "WITH ss AS (SELECT ss_sold_date_sk, ss_item_sk, ss_ext_sales_price FROM tpcds.sf1.store_sales), d AS (SELECT d_date_sk, d_year FROM tpcds.sf1.date_dim WHERE d_moy = 11), i AS (SELECT i_item_sk, i_brand_id, i_brand FROM tpcds.sf1.item WHERE i_manufact_id = 128) SELECT d.d_year, i.i_brand_id, i.i_brand, sum(ss.ss_ext_sales_price) AS sum_agg FROM ss JOIN d ON d.d_date_sk = ss.ss_sold_date_sk JOIN i ON ss.ss_item_sk = i.i_item_sk GROUP BY ALL ORDER BY d.d_year, sum_agg DESC, i.i_brand_id LIMIT 100"},

    # --- small tables (dashboards on gold / reference data)
    {"id": "sm1.lahman.agg", "engines": BOTH,
     "sql": "SELECT year_id, count(player_id) AS players, sum(h) AS hits, sum(hr) AS hr FROM mlb.lahman.batting WHERE year_id >= 2000 GROUP BY year_id ORDER BY year_id"},
    {"id": "sm1.lahman.join", "engines": BOTH,
     "sql": "SELECT p.name_first, p.name_last, sum(b.hr) AS hr FROM mlb.lahman.batting b JOIN mlb.lahman.people p ON p.player_id = b.player_id WHERE b.year_id = 2019 GROUP BY p.name_first, p.name_last ORDER BY hr DESC LIMIT 10"},
    {"id": "sm2.smallfiles.agg", "engines": BOTH,
     "sql": "SELECT device_class, count(entity_id) AS n, count(DISTINCT entity_id) AS entities FROM home.assistant.states GROUP BY device_class ORDER BY n DESC LIMIT 20"},
]
