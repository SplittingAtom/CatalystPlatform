"""Unified target schema for NYC TLC Yellow and Green trip records.

TLC's monthly files drift over the years: integer columns flip between Int32,
Int64 and Float64 (passenger_count / RatecodeID are floats in 2022), the
airport fee is `airport_fee` in some years and `Airport_fee` in others,
`cbd_congestion_fee` starts in 2025 (Manhattan congestion pricing),
`request_source` appears in 2026, and 2022 timestamps are nanoseconds.
`normalize` maps any month onto one fixed schema so every month appends
cleanly to the same Iceberg table. Yellow and Green share column names
(pickup_datetime rather than tpep_/lpep_) so they can be unioned.
"""
from datetime import date

import polars as pl

# target name -> (dtype, source names in priority order)
COMMON: dict[str, tuple[pl.DataType, list[str]]] = {
    "vendor_id": (pl.Int32, ["VendorID"]),
    "pickup_datetime": (pl.Datetime("us"), ["tpep_pickup_datetime", "lpep_pickup_datetime"]),
    "dropoff_datetime": (pl.Datetime("us"), ["tpep_dropoff_datetime", "lpep_dropoff_datetime"]),
    "passenger_count": (pl.Int32, ["passenger_count"]),
    "trip_distance": (pl.Float64, ["trip_distance"]),
    "ratecode_id": (pl.Int32, ["RatecodeID"]),
    "store_and_fwd_flag": (pl.Utf8, ["store_and_fwd_flag"]),
    "pu_location_id": (pl.Int32, ["PULocationID"]),
    "do_location_id": (pl.Int32, ["DOLocationID"]),
    "payment_type": (pl.Int32, ["payment_type"]),
    "fare_amount": (pl.Float64, ["fare_amount"]),
    "extra": (pl.Float64, ["extra"]),
    "mta_tax": (pl.Float64, ["mta_tax"]),
    "tip_amount": (pl.Float64, ["tip_amount"]),
    "tolls_amount": (pl.Float64, ["tolls_amount"]),
    "improvement_surcharge": (pl.Float64, ["improvement_surcharge"]),
    "total_amount": (pl.Float64, ["total_amount"]),
    "congestion_surcharge": (pl.Float64, ["congestion_surcharge"]),
    "cbd_congestion_fee": (pl.Float64, ["cbd_congestion_fee"]),
    "request_source": (pl.Utf8, ["request_source"]),
}
DATASET_EXTRA: dict[str, dict[str, tuple[pl.DataType, list[str]]]] = {
    "yellow": {"airport_fee": (pl.Float64, ["airport_fee", "Airport_fee"])},
    "green": {
        "ehail_fee": (pl.Float64, ["ehail_fee"]),
        "trip_type": (pl.Int32, ["trip_type"]),
    },
}


def target_schema(dataset: str) -> dict[str, tuple[pl.DataType, list[str]]]:
    if dataset not in DATASET_EXTRA:
        raise ValueError(f"unsupported dataset {dataset!r}")
    return {**COMMON, **DATASET_EXTRA[dataset]}


def normalize(df: pl.DataFrame, dataset: str, month: str) -> pl.DataFrame:
    """Map one raw monthly file onto the fixed schema, plus `source_month`.

    Missing source columns become typed nulls; unknown new source columns are
    reported by the caller (see `unmapped`) rather than silently dropped.
    """
    exprs = []
    for name, (dtype, sources) in target_schema(dataset).items():
        present = [s for s in sources if s in df.columns]
        expr = pl.coalesce([pl.col(s) for s in present]) if present else pl.lit(None)
        exprs.append(expr.cast(dtype, strict=False).alias(name))
    y, m = map(int, month.split("-"))
    exprs.append(pl.lit(date(y, m, 1)).alias("source_month"))
    return df.select(exprs)


def unmapped(df: pl.DataFrame, dataset: str) -> list[str]:
    known = {s for _, srcs in target_schema(dataset).values() for s in srcs}
    return [c for c in df.columns if c not in known]
