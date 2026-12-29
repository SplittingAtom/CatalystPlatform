#!/usr/bin/env python
"""Download OpenF1 high-frequency telemetry (car_data, location) for a season.

Usage: telemetry.py [--year 2026] [--out DIR] [--endpoints car_data,location]

Run fetch.py first: the session list and per-session driver lists are read from
its raw cache (<out>/<year>/raw/sessions.json, drivers__<meeting>.json).

OpenF1 answers 422 "too much data" for a whole session, so telemetry is pulled
per (session, driver) — ~2,800 requests per endpoint for a full season, about
1.6 h each at the free tier's 30 req/min. Each response is written straight to
<out>/<year>/telemetry/<endpoint>/parts/<session>_<driver>.parquet (a missing
response is recorded as an empty `.none` marker), so the run is re-entrant: a
re-run resumes where it stopped. Parts are then merged into one parquet per
meeting, telemetry/<endpoint>/<endpoint>__<meeting>.parquet, which is the unit
ingest.py --telemetry appends (partitioned by meeting_key).
"""
import argparse
import io
import json
import sys
from pathlib import Path

import polars as pl

from datetime import datetime, timedelta

from fetch import TooMuchData, get, log

ENDPOINTS = ("car_data", "location")


def session_drivers(raw: Path) -> list[tuple[dict, list[int]]]:
    sessions = json.loads((raw / "sessions.json").read_text())
    out = []
    for s in sorted(sessions, key=lambda x: x["date_start"]):
        if s.get("is_cancelled"):
            continue
        drivers_file = raw / f"drivers__{s['meeting_key']}.json"
        if not drivers_file.exists():
            raise SystemExit(f"missing {drivers_file}; run fetch.py first")
        drivers = sorted({
            d["driver_number"] for d in json.loads(drivers_file.read_text())
            if d["session_key"] == s["session_key"]
        })
        out.append((s, drivers))
    return out


WINDOW_PAD = timedelta(hours=2)  # telemetry can start/end outside the scheduled times
MIN_WINDOW = timedelta(minutes=5)


def fetch_window(endpoint: str, params: dict, start: datetime, end: datetime) -> list[dict]:
    """Fetch [start, end); on 422 split the window in half and recurse."""
    fmt = "%Y-%m-%dT%H:%M:%S"
    query = f"date>={start.strftime(fmt)}&date<{end.strftime(fmt)}"
    try:
        return get(endpoint, params, raw_query=query)
    except TooMuchData:
        if end - start <= MIN_WINDOW:
            raise
        mid = start + (end - start) / 2
        return fetch_window(endpoint, params, start, mid) + fetch_window(endpoint, params, mid, end)


def fetch_part(endpoint: str, session: dict, driver: int, parts: Path) -> None:
    session_key = session["session_key"]
    stem = parts / f"{session_key}_{driver}"
    if stem.with_suffix(".parquet").exists() or stem.with_suffix(".none").exists():
        return
    params = {"session_key": session_key, "driver_number": driver}
    try:
        rows = get(endpoint, params)
    except TooMuchData:  # long sessions (9h testing days): split by time window
        start = datetime.fromisoformat(session["date_start"]).replace(tzinfo=None) - WINDOW_PAD
        end = datetime.fromisoformat(session["date_end"]).replace(tzinfo=None) + WINDOW_PAD
        rows = fetch_window(endpoint, params, start, end)
    if not rows:
        stem.with_suffix(".none").touch()
        return
    df = pl.read_json(io.BytesIO(json.dumps(rows).encode()), infer_schema_length=None)
    df = df.with_columns(pl.col("date").str.to_datetime(time_zone="UTC", strict=False))
    tmp = stem.with_suffix(".tmp")
    df.write_parquet(tmp)
    tmp.rename(stem.with_suffix(".parquet"))  # atomic: no half-written parts on resume


def merge_meeting(endpoint: str, meeting_key: int, session_keys: list[int], ep_dir: Path) -> None:
    target = ep_dir / f"{endpoint}__{meeting_key}.parquet"
    files = [p for sk in session_keys for p in sorted((ep_dir / "parts").glob(f"{sk}_*.parquet"))]
    if not files:
        log(f"{endpoint} meeting {meeting_key}: no data")
        return
    df = pl.concat([pl.read_parquet(f) for f in files], how="diagonal_relaxed")
    df.write_parquet(target)
    log(f"{endpoint} meeting {meeting_key}: {df.height} rows from {len(files)} parts")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--out", type=Path, default=Path("data/openf1"))
    ap.add_argument("--endpoints", default=",".join(ENDPOINTS))
    args = ap.parse_args()

    season = args.out / str(args.year)
    plan = session_drivers(season / "raw")
    total = sum(len(d) for _, d in plan)
    by_meeting: dict[int, list[int]] = {}
    for s, _ in plan:
        by_meeting.setdefault(s["meeting_key"], []).append(s["session_key"])

    for endpoint in args.endpoints.split(","):
        ep_dir = season / "telemetry" / endpoint
        (ep_dir / "parts").mkdir(parents=True, exist_ok=True)
        done = 0
        for s, drivers in plan:
            for drv in drivers:
                fetch_part(endpoint, s, drv, ep_dir / "parts")
                done += 1
            log(f"{endpoint}: {done}/{total} ({s['meeting_key']} {s['session_name']})")
        for meeting_key, session_keys in by_meeting.items():
            merge_meeting(endpoint, meeting_key, session_keys, ep_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
