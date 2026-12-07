"""Gold aggregates computed per monthly file while loading.

Views over ~200M raw rows would scan bronze through the api's DuckDB path
(OOM risk), so gold is materialized as small tables instead. Each function
takes one normalized month and returns rows that are simply concatenated
across months — no aggregate spans two files, because every trip is assigned
to its source month and `clean` drops pickups outside that month.

Bronze keeps every raw row; only gold applies `clean`.
"""
import polars as pl

# Cleaning rules for gold (documented in README). Raw TLC data has clock
# errors (pickups in 2002/2088), zero/negative durations, refunds and voids
# as negative amounts, and implausible distances/fares.
MAX_DURATION_MIN = 360
MAX_DISTANCE_MI = 200
MAX_TOTAL_USD = 1000


def clean(df: pl.DataFrame) -> pl.DataFrame:
    start = pl.col("source_month").cast(pl.Datetime("us"))
    duration = (pl.col("dropoff_datetime") - pl.col("pickup_datetime")).dt.total_seconds() / 60
    return (
        df.with_columns(duration.alias("duration_min"))
        .filter(
            (pl.col("pickup_datetime") >= start)
            & (pl.col("pickup_datetime") < start.dt.offset_by("1mo"))
            & (pl.col("duration_min") > 0)
            & (pl.col("duration_min") <= MAX_DURATION_MIN)
            & pl.col("trip_distance").is_between(0, MAX_DISTANCE_MI)
            & pl.col("total_amount").is_between(0, MAX_TOTAL_USD)
        )
    )


def _measures() -> list[pl.Expr]:
    card = (pl.col("payment_type") == 1) & (pl.col("fare_amount") > 0)
    return [
        pl.len().alias("trips"),
        pl.col("passenger_count").sum().alias("passengers"),
        pl.col("trip_distance").sum().alias("distance_mi"),
        pl.col("duration_min").sum().alias("duration_min"),
        pl.col("fare_amount").sum().alias("fare_usd"),
        pl.col("tip_amount").sum().alias("tip_usd"),
        pl.col("total_amount").sum().alias("total_usd"),
        pl.col("cbd_congestion_fee").sum().alias("cbd_fee_usd"),
        card.sum().alias("card_trips"),
        pl.when(card).then(pl.col("tip_amount")).sum().alias("card_tip_usd"),
        pl.when(card).then(pl.col("fare_amount")).sum().alias("card_fare_usd"),
    ]


def _ratios(df: pl.DataFrame) -> pl.DataFrame:
    return df.with_columns(
        (pl.col("distance_mi") / pl.col("trips")).round(3).alias("avg_distance_mi"),
        (pl.col("duration_min") / pl.col("trips")).round(2).alias("avg_duration_min"),
        (pl.col("total_usd") / pl.col("trips")).round(2).alias("avg_total_usd"),
        (pl.col("distance_mi") / (pl.col("duration_min") / 60)).round(2).alias("avg_speed_mph"),
        (100 * pl.col("card_tip_usd") / pl.col("card_fare_usd")).round(2).alias("card_tip_pct"),
    )


def daily_summary(clean_df: pl.DataFrame, taxi_type: str) -> pl.DataFrame:
    out = clean_df.group_by(pl.col("pickup_datetime").dt.date().alias("trip_date")).agg(_measures())
    return _ratios(out).with_columns(pl.lit(taxi_type).alias("taxi_type")).sort("trip_date")


def zone_monthly(clean_df: pl.DataFrame, taxi_type: str, zones: pl.DataFrame) -> pl.DataFrame:
    out = clean_df.group_by("source_month", "pu_location_id").agg(_measures())
    out = _ratios(out).join(
        zones.rename({"location_id": "pu_location_id"}), on="pu_location_id", how="left"
    )
    return out.with_columns(pl.lit(taxi_type).alias("taxi_type"))


def borough_flows(clean_df: pl.DataFrame, taxi_type: str, zones: pl.DataFrame) -> pl.DataFrame:
    z = zones.select("location_id", "borough")
    out = (
        clean_df.join(z.rename({"location_id": "pu_location_id", "borough": "pu_borough"}),
                      on="pu_location_id", how="left")
        .join(z.rename({"location_id": "do_location_id", "borough": "do_borough"}),
              on="do_location_id", how="left")
        .group_by("source_month", "pu_borough", "do_borough")
        .agg(_measures())
    )
    return _ratios(out).with_columns(pl.lit(taxi_type).alias("taxi_type"))


def hourly_profile(clean_df: pl.DataFrame, taxi_type: str) -> pl.DataFrame:
    out = clean_df.group_by(
        "source_month",
        pl.col("pickup_datetime").dt.weekday().alias("iso_weekday"),  # 1=Mon .. 7=Sun
        pl.col("pickup_datetime").dt.hour().alias("hour"),
    ).agg(_measures())
    return _ratios(out).with_columns(pl.lit(taxi_type).alias("taxi_type"))


GOLD_TABLES = {
    "daily_summary": daily_summary,
    "hourly_profile": hourly_profile,
}
ZONE_TABLES = {
    "zone_monthly": zone_monthly,
    "borough_flows": borough_flows,
}
