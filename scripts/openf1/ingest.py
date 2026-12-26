#!/usr/bin/env python
"""Upload the parquet files written by fetch.py into the Catalyst lake.

Usage: ingest.py [--year 2026] [--data DIR] [--only laps,pit,...]
       ingest.py --telemetry [--year 2026] [--data DIR] [--only car_data]

Each <endpoint>.parquet becomes bronze table f1.openf1_raw.<endpoint>, with a
`season` column added so later seasons can be appended to the same tables.
The first season uses mode=overwrite; pass --append to add another season.

--telemetry loads telemetry.py's per-meeting files instead: tables
f1.openf1_raw.car_data / location (~56M rows each for 2026), partitioned by
meeting_key and uploaded one meeting per request (the first replaces the table
unless --append, the rest append) so no single request is huge.

Env: CATALYST_EMAIL / CATALYST_PASSWORD (an account with ingest rights),
optional CATALYST_API (default: the k3s ingress).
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

API = os.environ.get("CATALYST_API", "https://catalyst-api.atom.splittingatom.io")
DOMAIN, DATABASE, QUALITY = "f1", "openf1_raw", "bronze"


def log(msg: str) -> None:
    print(f"[ingest] {msg}", flush=True)


def login() -> str:
    email = os.environ.get("CATALYST_EMAIL")
    password = os.environ.get("CATALYST_PASSWORD")
    if not email or not password:
        raise SystemExit("set CATALYST_EMAIL and CATALYST_PASSWORD")
    for attempt in range(6):  # /auth/login is rate-limited: log in once, back off on 429
        r = requests.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=30)
        if r.status_code == 429:
            time.sleep(30 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()["access_token"]
    raise SystemExit("login still rate-limited after retries")


def prepare(path: Path, season: int) -> pl.DataFrame:
    """Add `season` and store timestamps as naive UTC.

    /ingest/* creates the Iceberg table with `timestamp` (no zone) and then
    rejects tz-aware (`timestamptz`) data with a schema mismatch, so UTC-aware
    columns are converted to naive UTC first. All OpenF1 times are UTC.
    """
    df = pl.read_parquet(path)
    aware = [c for c, t in df.schema.items() if isinstance(t, pl.Datetime) and t.time_zone]
    # All-null columns read as polars Null, which Iceberg cannot store (the
    # ingest 500s). Seen with car_data.drs: DRS was abolished for 2026, so the
    # column is empty all season. OpenF1's empty fields are numeric elsewhere.
    empty = [c for c, t in df.schema.items() if t == pl.Null]
    return df.with_columns(
        *[pl.col(c).dt.convert_time_zone("UTC").dt.replace_time_zone(None) for c in aware],
        *[pl.col(c).cast(pl.Int64) for c in empty],
        pl.lit(season, dtype=pl.Int32).alias("season"),
    )


def upload(path: Path, table: str, season: int, mode: str, token: str) -> dict:
    df = prepare(path, season)
    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp) / f"{table}.parquet"  # ingest names the table after the file
        df.write_parquet(staged)
        with open(staged, "rb") as f:
            r = requests.post(
                f"{API}/ingest/bulk",
                params={"domain": DOMAIN, "database": DATABASE, "quality": QUALITY, "mode": mode},
                headers={"Authorization": f"Bearer {token}"},
                files={"files": (staged.name, f, "application/octet-stream")},
                timeout=900,
            )
    if r.status_code >= 400:
        raise RuntimeError(f"{table}: HTTP {r.status_code} {r.text[:500]}")
    body = r.json()
    if body.get("errors"):
        raise RuntimeError(f"{table}: {body['errors']}")
    return body["imported"][0]


def upload_telemetry(path: Path, table: str, season: int, mode: str, token: str) -> int:
    df = prepare(path, season)
    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp) / path.name
        df.write_parquet(staged)
        with open(staged, "rb") as f:
            r = requests.post(
                f"{API}/ingest/bulk/merge",
                params={
                    "domain": DOMAIN, "database": DATABASE, "quality": QUALITY,
                    "table_name": table, "mode": mode,
                    "partition_by": json.dumps([{"source_column": "meeting_key", "transform": "identity"}]),
                },
                headers={"Authorization": f"Bearer {token}"},
                files={"files": (staged.name, f, "application/octet-stream")},
                timeout=1800,
            )
    if r.status_code >= 400:
        raise RuntimeError(f"{path.name}: HTTP {r.status_code} {r.text[:500]}")
    return df.height


def ingest_telemetry(args: argparse.Namespace) -> int:
    token, token_at = login(), time.time()
    root = args.data / str(args.year) / "telemetry"
    tables = args.only.split(",") if args.only else ["car_data", "location"]
    for table in tables:
        files = sorted((root / table).glob(f"{table}__*.parquet"))
        if not files:
            log(f"{table}: no merged meeting files under {root / table}")
            return 1
        total = 0
        for i, path in enumerate(files):
            mode = "append" if (args.append or i > 0) else "overwrite"
            if time.time() - token_at > 2400:  # JWTs last ~1h; re-login rarely (rate-limited)
                token, token_at = login(), time.time()
            total += upload_telemetry(path, table, args.year, mode, token)
            log(f"{table}: {path.stem} ({mode}) -> {total} rows so far")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--data", type=Path, default=Path("data/openf1"))
    ap.add_argument("--only", default="", help="comma-separated endpoint names")
    ap.add_argument("--append", action="store_true", help="append (adding a later season)")
    ap.add_argument("--telemetry", action="store_true", help="load car_data/location")
    args = ap.parse_args()

    if args.telemetry:
        return ingest_telemetry(args)

    files = sorted((args.data / str(args.year)).glob("*.parquet"))
    if args.only:
        wanted = set(args.only.split(","))
        files = [f for f in files if f.stem in wanted]
    if not files:
        raise SystemExit(f"no parquet files under {args.data / str(args.year)}")

    token = login()
    mode = "append" if args.append else "overwrite"
    failures = []
    for path in files:
        try:
            res = upload(path, path.stem, args.year, mode, token)
            log(f"{DOMAIN}.{DATABASE}.{path.stem}: {res.get('rows')} rows ({mode})")
        except Exception as exc:  # keep going; report all failures at the end
            failures.append(path.stem)
            log(f"FAILED {exc}")
    if failures:
        log(f"failed tables: {', '.join(failures)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
