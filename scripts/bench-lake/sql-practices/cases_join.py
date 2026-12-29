"""Joins on DuckDB (CAT-93 theory) + DataFusion, dedupe, small-file compaction."""
BOTH = ["duckdb", "datafusion"]
DK = ["duckdb"]


def q(cid, sql, engines=BOTH, reps=2):
    return {"id": cid, "engines": list(engines), "reps": reps, "sql": sql}


def ctas(cid, sql, target, mode="create", note=""):
    return {"id": cid, "engines": ["default"], "reps": 1, "endpoint": "/query/ctas",
            "extra": {"target_table": target, "mode": mode}, "sql": sql, "note": note}


B, P = "mlb.lahman.batting", "mlb.lahman.people"
SS, DD, IT = "tpcds.sf1.store_sales", "tpcds.sf1.date_dim", "tpcds.sf1.item"

CASES = [
    # --- small join, where do filters go?
    q("join.sm.a_where_qualified", f"SELECT p.name_last, sum(b.hr) AS hr FROM {B} b JOIN {P} p ON p.player_id = b.player_id WHERE b.year_id = 2019 GROUP BY p.name_last ORDER BY hr DESC LIMIT 5"),
    q("join.sm.b_where_unqualified_one_side", f"SELECT p.name_last, sum(b.hr) AS hr FROM {B} b JOIN {P} p ON p.player_id = b.player_id WHERE year_id = 2019 GROUP BY p.name_last ORDER BY hr DESC LIMIT 5"),
    q("join.sm.c_filter_in_on", f"SELECT p.name_last, sum(b.hr) AS hr FROM {B} b JOIN {P} p ON p.player_id = b.player_id AND b.year_id = 2019 GROUP BY p.name_last ORDER BY hr DESC LIMIT 5"),
    q("join.sm.d_cte_prefilter_limit", f"WITH b AS (SELECT player_id, hr FROM {B} WHERE year_id = 2019 LIMIT 2000000000) SELECT p.name_last, sum(b.hr) AS hr FROM b JOIN {P} p ON p.player_id = b.player_id GROUP BY p.name_last ORDER BY hr DESC LIMIT 5"),
    q("join.sm.e_no_filter", f"SELECT p.name_last, sum(b.hr) AS hr FROM {B} b JOIN {P} p ON p.player_id = b.player_id GROUP BY p.name_last ORDER BY hr DESC LIMIT 5"),
    # --- star join, fact 2.88M (DuckDB explicit; auto would route to DF)
    q("join.star.a_where_qualified", f"SELECT d.d_year, i.i_brand, sum(ss.ss_ext_sales_price) AS s FROM {SS} ss JOIN {DD} d ON d.d_date_sk = ss.ss_sold_date_sk JOIN {IT} i ON i.i_item_sk = ss.ss_item_sk WHERE i.i_manufact_id = 128 AND d.d_moy = 11 GROUP BY d.d_year, i.i_brand ORDER BY s DESC LIMIT 10"),
    q("join.star.b_filters_in_on", f"SELECT d.d_year, i.i_brand, sum(ss.ss_ext_sales_price) AS s FROM {SS} ss JOIN {DD} d ON d.d_date_sk = ss.ss_sold_date_sk AND d.d_moy = 11 JOIN {IT} i ON i.i_item_sk = ss.ss_item_sk AND i.i_manufact_id = 128 GROUP BY d.d_year, i.i_brand ORDER BY s DESC LIMIT 10"),
    q("join.star.c_agg_fact_first_on_filters", f"WITH f AS (SELECT ss_sold_date_sk, ss_item_sk, sum(ss_ext_sales_price) AS s FROM {SS} GROUP BY ss_sold_date_sk, ss_item_sk) SELECT d.d_year, i.i_brand, sum(f.s) AS s FROM f JOIN {DD} d ON d.d_date_sk = f.ss_sold_date_sk AND d.d_moy = 11 JOIN {IT} i ON i.i_item_sk = f.ss_item_sk AND i.i_manufact_id = 128 GROUP BY d.d_year, i.i_brand ORDER BY s DESC LIMIT 10"),
    q("join.star.d_semijoin_in", f"SELECT d.d_year, i.i_brand, sum(ss.ss_ext_sales_price) AS s FROM {SS} ss JOIN {DD} d ON d.d_date_sk = ss.ss_sold_date_sk AND d.d_moy = 11 JOIN {IT} i ON i.i_item_sk = ss.ss_item_sk AND i.i_manufact_id = 128 GROUP BY d.d_year, i.i_brand ORDER BY s DESC LIMIT 10", ["datafusion"]),
    # --- DataFusion only on sf10 (28.8M fact): join form vs pre-agg
    q("join.star10.a_where", f"SELECT d.d_year, i.i_brand, sum(ss.ss_ext_sales_price) AS s FROM tpcds.sf10.store_sales ss JOIN tpcds.sf10.date_dim d ON d.d_date_sk = ss.ss_sold_date_sk JOIN tpcds.sf10.item i ON i.i_item_sk = ss.ss_item_sk WHERE i.i_manufact_id = 128 AND d.d_moy = 11 GROUP BY d.d_year, i.i_brand ORDER BY s DESC LIMIT 10", ["datafusion"], 3),
    q("join.star10.b_literal_keys", "SELECT d.d_year, i.i_brand, sum(ss.ss_ext_sales_price) AS s FROM tpcds.sf10.store_sales ss JOIN tpcds.sf10.date_dim d ON d.d_date_sk = ss.ss_sold_date_sk JOIN tpcds.sf10.item i ON i.i_item_sk = ss.ss_item_sk WHERE i.i_manufact_id = 128 AND d.d_moy = 11 AND ss.ss_sold_date_sk BETWEEN 2450815 AND 2452642 GROUP BY d.d_year, i.i_brand ORDER BY s DESC LIMIT 10", ["datafusion"], 3),
    q("join.star10.c_customer_dim", "SELECT c.c_birth_country, count(ss.ss_ticket_number) AS n, sum(ss.ss_net_paid) AS paid FROM tpcds.sf10.store_sales ss JOIN tpcds.sf10.customer c ON c.c_customer_sk = ss.ss_customer_sk GROUP BY c.c_birth_country ORDER BY paid DESC LIMIT 10", ["datafusion"], 2),
    # --- dedupe (silver month, 4.05M rows; DuckDB on a 1-day slice, DF whole month)
    q("dedup.a_count_dupes_df", "SELECT count(vendor_id) - count(DISTINCT (vendor_id, pickup_datetime, dropoff_datetime, pu_location_id, do_location_id, total_amount)) AS dupes FROM sqlbench.trips_cleaned.yellow_trips", ["datafusion"], 1),
    q("dedup.b_qualify_day", "SELECT count(vendor_id) AS n FROM (SELECT vendor_id, pickup_datetime, dropoff_datetime, pu_location_id, do_location_id, total_amount FROM sqlbench.trips_cleaned.yellow_trips WHERE pickup_date = '2025-06-15' QUALIFY row_number() OVER (PARTITION BY vendor_id, pickup_datetime, dropoff_datetime, pu_location_id, do_location_id, total_amount ORDER BY total_amount) = 1)", DK),
    q("dedup.c_distinct_day", "SELECT count(vendor_id) AS n FROM (SELECT DISTINCT vendor_id, pickup_datetime, dropoff_datetime, pu_location_id, do_location_id, total_amount FROM sqlbench.trips_cleaned.yellow_trips WHERE pickup_date = '2025-06-15')", DK),
    q("dedup.d_groupby_day", "SELECT count(vendor_id) AS n FROM (SELECT vendor_id, pickup_datetime, dropoff_datetime, pu_location_id, do_location_id, total_amount, count(vendor_id) AS c FROM sqlbench.trips_cleaned.yellow_trips WHERE pickup_date = '2025-06-15' GROUP BY ALL)", DK),
    q("dedup.e_rownumber_subquery_df", "SELECT count(vendor_id) AS n FROM (SELECT vendor_id, row_number() OVER (PARTITION BY vendor_id, pickup_datetime, dropoff_datetime, pu_location_id, do_location_id, total_amount ORDER BY total_amount) AS rn FROM sqlbench.trips_cleaned.yellow_trips) x WHERE rn = 1", ["datafusion"], 1),
    q("dedup.f_distinct_df", "SELECT count(vendor_id) AS n FROM (SELECT DISTINCT vendor_id, pickup_datetime, dropoff_datetime, pu_location_id, do_location_id, total_amount FROM sqlbench.trips_cleaned.yellow_trips) x", ["datafusion"], 1),
    # --- small files: 354k rows in 483 files, then compact via CTAS and compare
    q("files.a_small_files_agg", "SELECT device_class, count(entity_id) AS n FROM home.assistant.states GROUP BY device_class ORDER BY n DESC LIMIT 5", BOTH, 3),
    ctas("files.b_compact_ctas", "SELECT entity_id, state, last_changed, last_updated, friendly_name, unit_of_measurement, device_class FROM home.assistant.states", "sqlbench.trips_cleaned.ha_states_compacted"),
]
