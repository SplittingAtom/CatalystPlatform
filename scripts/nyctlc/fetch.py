#!/usr/bin/env python
"""Download NYC TLC trip record parquet files (one per dataset per month).

Usage: fetch.py [--start 2022-01] [--end 2026-09] [--datasets yellow,green] [--out DIR]

Source: https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page — files
live at https://d37ci6vzurychx.cloudfront.net/trip-data/<dataset>_tripdata_<YYYY-MM>.parquet
and are published monthly with a ~2-month lag. An unpublished month answers
403, which is reported and skipped, so --end can safely run ahead.

Re-entrant: a file is skipped when it exists with the size the CDN reports.
Downloads go to a .part file and are renamed when complete.
"""
import argparse
import sys
from pathlib import Path

import requests

BASE = "https://d37ci6vzurychx.cloudfront.net"
ZONES_URL = f"{BASE}/misc/taxi_zone_lookup.csv"


def log(msg: str) -> None:
    print(f"[nyctlc] {msg}", flush=True)


def months(start: str, end: str) -> list[str]:
    y, m = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def download(url: str, target: Path) -> str:
    """Return 'cached', 'downloaded' or 'unpublished'."""
    head = requests.head(url, timeout=60)
    if head.status_code in (403, 404):
        return "unpublished"
    head.raise_for_status()
    size = int(head.headers.get("content-length", -1))
    if target.exists() and target.stat().st_size == size:
        return "cached"
    part = target.with_suffix(target.suffix + ".part")
    for attempt in range(4):
        try:
            with requests.get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            if size >= 0 and part.stat().st_size != size:
                raise IOError(f"short read {part.stat().st_size}/{size}")
            part.rename(target)
            return "downloaded"
        except (requests.RequestException, IOError) as exc:
            log(f"{target.name}: attempt {attempt + 1} failed ({exc}); retrying")
    raise RuntimeError(f"{url}: gave up after retries")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2022-01")
    ap.add_argument("--end", default="2026-09")
    ap.add_argument("--datasets", default="yellow,green")
    ap.add_argument("--out", type=Path, default=Path("data/nyctlc"))
    args = ap.parse_args()

    raw = args.out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    download(ZONES_URL, raw / "taxi_zone_lookup.csv")

    missing = []
    for ds in args.datasets.split(","):
        for month in months(args.start, args.end):
            name = f"{ds}_tripdata_{month}.parquet"
            (raw / ds).mkdir(exist_ok=True)
            status = download(f"{BASE}/trip-data/{name}", raw / ds / name)
            if status == "unpublished":
                missing.append(name)
            log(f"{name}: {status}")
    if missing:
        log(f"not published (skipped): {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
