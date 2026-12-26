#!/usr/bin/env python
"""Load downloaded NYC TLC files into the lake: bronze trips + gold aggregates.

Usage: ingest.py [--data DIR] [--datasets yellow,green] [--gold-only] [--restart]

Bronze (nyc.tlc_raw, tier bronze):
  yellow_trips / green_trips  every raw row, unified schema (schema.py),
                              partitioned by source_month, one append per month
  taxi_zones                  TLC zone lookup (location_id -> borough/zone)
Gold (nyc.tlc, tier gold), rebuilt from per-month aggregates on every run:
  daily_summary, hourly_profile, zone_monthly, borough_flows (aggregates.py)
  load_audit                  per month: source rows vs rows kept by the gold
                              cleaning rules

Re-entrant: months already appended are recorded in <data>/ledger.json and
skipped; per-month aggregates are cached under <data>/agg/. --restart clears
the ledger so the first month overwrites the bronze tables again.

Env: CATALYST_EMAIL / CATALYST_PASSWORD, optional CATALYST_API.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import polars as pl
import requests

from aggregates import GOLD_TABLES, ZONE_TABLES, clean
from schema import normalize, unmapped

API = os.environ.get("CATALYST_API", "https://catalyst-api.atom.splittingatom.io")
CATALOG = "nyc"
BRONZE_NS, GOLD_NS = "tlc_raw", "tlc"
PARTITION = json.dumps([{"source_column": "source_month", "transform": "identity"}])


def log(msg: str) -> None:
    print(f"[nyctlc] {msg}", flush=True)


class Session:
    """Catalyst JWT, refreshed every 40 min (login is rate-limited)."""

    def __init__(self) -> None:
        self.token, self.at = "", 0.0

    def headers(self) -> dict:
        if time.time() - self.at > 2400:
            self.token, self.at = self._login(), time.time()
        return {"Authorization": f"Bearer {self.token}"}

    @staticmethod
    def _login() -> str:
        email, password = os.environ.get("CATALYST_EMAIL"), os.environ.get("CATALYST_PASSWORD")
        if not email or not password:
            raise SystemExit("set CATALYST_EMAIL and CATALYST_PASSWORD")
        for attempt in range(6):
            r = requests.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=30)
            if r.status_code == 429:
                time.sleep(30 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()["access_token"]
        raise SystemExit("login still rate-limited after retries")


def post_parquet(session: Session, df: pl.DataFrame, endpoint: str, params: dict, filename: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / filename
        df.write_parquet(path, compression="zstd")
        with open(path, "rb") as f:
            r = requests.post(
                f"{API}{endpoint}", params=params, headers=session.headers(),
                files={"files": (filename, f, "application/octet-stream")}, timeout=1800,
            )
    if r.status_code >= 400:
        raise RuntimeError(f"{filename}: HTTP {r.status_code} {r.text[:500]}")
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if body.get("errors"):
        raise RuntimeError(f"{filename}: {body['errors']}")


def upload_table(session: Session, df: pl.DataFrame, namespace: str, quality: str, table: str) -> None:
    """Replace a whole small table (zones, gold aggregates)."""
    post_parquet(session, df, "/ingest/bulk",
                 {"domain": CATALOG, "database": namespace, "quality": quality, "mode": "overwrite"},
                 f"{table}.parquet")
    log(f"{CATALOG}.{namespace}.{table}: {df.height} rows")


def load_zones(data: Path) -> pl.DataFrame:
    z = pl.read_csv(data / "raw" / "taxi_zone_lookup.csv")
    return z.select(
        pl.col("LocationID").cast(pl.Int32).alias("location_id"),
        pl.col("Borough").alias("borough"),
        pl.col("Zone").alias("zone"),
        pl.col("service_zone"),
    )


def load_month(session: Session, path: Path, dataset: str, month: str, mode: str,
               zones: pl.DataFrame, agg_dir: Path) -> dict:
    raw = pl.read_parquet(path)
    extra = unmapped(raw, dataset)
    if extra:  # a new TLC column: decide its mapping in schema.py rather than drop it
        raise SystemExit(f"{path.name}: unmapped columns {extra}; add them to schema.py")
    df = normalize(raw, dataset, month)
    post_parquet(session, df, "/ingest/bulk/merge",
                 {"domain": CATALOG, "database": BRONZE_NS, "quality": "bronze",
                  "table_name": f"{dataset}_trips", "mode": mode, "partition_by": PARTITION},
                 f"{dataset}_{month}.parquet")
    kept = clean(df)
    for name, fn in GOLD_TABLES.items():
        fn(kept, dataset).write_parquet(agg_dir / name / f"{dataset}_{month}.parquet")
    for name, fn in ZONE_TABLES.items():
        fn(kept, dataset, zones).write_parquet(agg_dir / name / f"{dataset}_{month}.parquet")
    return {"source_month": month, "taxi_type": dataset, "source_rows": raw.height,
            "loaded_rows": df.height, "clean_rows": kept.height}


def publish_gold(session: Session, agg_dir: Path) -> None:
    for name in [*GOLD_TABLES, *ZONE_TABLES]:
        parts = sorted((agg_dir / name).glob("*.parquet"))
        if parts:
            upload_table(session, pl.concat([pl.read_parquet(p) for p in parts], how="diagonal_relaxed"),
                         GOLD_NS, "gold", name)
    audit = pl.read_ndjson(agg_dir / "load_audit.jsonl").with_columns(
        pl.col("source_month").str.to_date("%Y-%m"),
        (100 * (1 - pl.col("clean_rows") / pl.col("source_rows"))).round(3).alias("pct_excluded_from_gold"),
    ).sort("taxi_type", "source_month")
    upload_table(session, audit, GOLD_NS, "gold", "load_audit")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=Path("data/nyctlc"))
    ap.add_argument("--datasets", default="yellow,green")
    ap.add_argument("--gold-only", action="store_true", help="only republish gold from cached aggregates")
    ap.add_argument("--restart", action="store_true", help="forget the ledger; overwrite bronze")
    args = ap.parse_args()

    agg_dir = args.data / "agg"
    for name in [*GOLD_TABLES, *ZONE_TABLES]:
        (agg_dir / name).mkdir(parents=True, exist_ok=True)
    ledger_path = args.data / "ledger.json"
    ledger = {} if args.restart or not ledger_path.exists() else json.loads(ledger_path.read_text())
    if args.restart:
        (agg_dir / "load_audit.jsonl").unlink(missing_ok=True)

    session = Session()
    zones = load_zones(args.data)
    if not args.gold_only:
        upload_table(session, zones, BRONZE_NS, "bronze", "taxi_zones")
        for dataset in args.datasets.split(","):
            done = ledger.setdefault(dataset, [])
            for path in sorted((args.data / "raw" / dataset).glob(f"{dataset}_tripdata_*.parquet")):
                month = path.stem.rsplit("_", 1)[1]
                if month in done:
                    continue
                mode = "append" if done else "overwrite"
                audit = load_month(session, path, dataset, month, mode, zones, agg_dir)
                done.append(month)
                ledger_path.write_text(json.dumps(ledger, indent=1))
                with open(agg_dir / "load_audit.jsonl", "a") as f:
                    f.write(json.dumps(audit) + "\n")
                log(f"{dataset} {month}: {audit['loaded_rows']} rows ({mode}), "
                    f"{audit['clean_rows']} kept for gold")
    publish_gold(session, agg_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
