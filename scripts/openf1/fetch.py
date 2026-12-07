#!/usr/bin/env python
"""Download one OpenF1 season to local parquet files (one per endpoint).

Usage: fetch.py [--year 2026] [--out DIR]

OpenF1 (https://openf1.org) is free for historical data with no key, limited to
3 req/s and 30 req/min, so requests are spaced ~2.1s apart. Per-meeting JSON
responses are cached under <out>/raw/ so a re-run only fetches what is missing.

High-frequency telemetry (car_data, location) is deliberately excluded: it is
~3.7 Hz per car and would dwarf everything else for season-results analysis.

Data license: CC BY-NC-SA 4.0 (non-commercial) — demo/analysis use only.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import polars as pl
import requests

BASE = "https://api.openf1.org/v1"
MIN_INTERVAL_S = 2.1  # stays under 30 req/min
SEASON_ENDPOINTS = ["meetings", "sessions"]  # filtered by year
MEETING_ENDPOINTS = [
    "drivers", "session_result", "starting_grid", "laps", "pit", "stints",
    "race_control", "weather", "position", "intervals", "overtakes",
    "team_radio", "championship_drivers", "championship_teams",
]
_last_call = [0.0]


class TooMuchData(Exception):
    """OpenF1 answers 422 when a query would return too many rows."""


def log(msg: str) -> None:
    print(f"[openf1] {msg}", flush=True)


def get(endpoint: str, params: dict, raw_query: str = "") -> list[dict]:
    """GET with spacing + retry on 429/5xx. A 404 means 'no data' for OpenF1.

    raw_query is appended verbatim, for comparison filters such as
    `date>=...&date<...` that requests' params encoding would mangle.
    """
    url = f"{BASE}/{endpoint}"
    if raw_query:
        url += "?" + raw_query
    for attempt in range(6):
        wait = MIN_INTERVAL_S - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            r = requests.get(url, params=params, timeout=180)
        except requests.RequestException as exc:
            log(f"{endpoint} {params} network error {exc}; retrying")
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code == 404:
            return []
        if r.status_code == 422:
            raise TooMuchData(f"{endpoint} {params} {raw_query}")
        if r.status_code == 429 or r.status_code >= 500:
            backoff = 15 * (attempt + 1)
            log(f"{endpoint} {params} -> {r.status_code}; backing off {backoff}s")
            time.sleep(backoff)
            continue
        r.raise_for_status()
        body = r.json()
        if not isinstance(body, list):
            raise RuntimeError(f"{endpoint} {params}: unexpected body {str(body)[:200]}")
        return body
    raise RuntimeError(f"{endpoint} {params}: gave up after retries")


def cached(raw_dir: Path, name: str, endpoint: str, params: dict) -> list[dict]:
    path = raw_dir / f"{name}.json"
    if path.exists():
        return json.loads(path.read_text())
    rows = get(endpoint, params)
    path.write_text(json.dumps(rows))
    log(f"{name}: {len(rows)} rows")
    return rows


def to_frame(rows: list[dict]) -> pl.DataFrame:
    """Build a frame tolerant of OpenF1's mixed-type fields.

    Some fields switch type between sessions (e.g. gap_to_leader is a float in
    races, "+1 LAP" strings for lapped cars, and a [q1, q2, q3] list in
    qualifying). Any column that is not uniformly scalar-numeric/bool/str is
    stored as a JSON string so the schema is stable and nothing is dropped.
    """
    columns: dict[str, list] = {}
    for row in rows:
        for key in row:
            columns.setdefault(key, [])
    data = {k: [row.get(k) for row in rows] for k in columns}
    out = {}
    for name, values in data.items():
        kinds = {type(v) for v in values if v is not None}
        if kinds <= {int}:
            out[name] = pl.Series(name, values, dtype=pl.Int64)
        elif kinds <= {int, float}:
            out[name] = pl.Series(name, values, dtype=pl.Float64)
        elif kinds <= {bool}:
            out[name] = pl.Series(name, values, dtype=pl.Boolean)
        elif kinds <= {str}:
            out[name] = pl.Series(name, values, dtype=pl.Utf8)
        else:
            out[name] = pl.Series(
                name,
                [None if v is None else json.dumps(v) for v in values],
                dtype=pl.Utf8,
            )
    df = pl.DataFrame(out)
    for col in ("date", "date_start", "date_end"):
        if col in df.columns and df.schema[col] == pl.Utf8:
            df = df.with_columns(
                pl.col(col).str.to_datetime(time_zone="UTC", strict=False)
            )
    return df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--out", type=Path, default=Path("data/openf1"))
    args = ap.parse_args()

    out = args.out / str(args.year)
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)

    tables: dict[str, list[dict]] = {}
    for ep in SEASON_ENDPOINTS:
        tables[ep] = cached(raw, ep, ep, {"year": args.year})
    meetings = sorted(tables["meetings"], key=lambda m: m["date_start"])
    log(f"{len(meetings)} meetings, {len(tables['sessions'])} sessions")

    for ep in MEETING_ENDPOINTS:
        rows: list[dict] = []
        for m in meetings:
            key = m["meeting_key"]
            rows.extend(cached(raw, f"{ep}__{key}", ep, {"meeting_key": key}))
        tables[ep] = rows

    summary = {}
    for name, rows in tables.items():
        if not rows:
            log(f"{name}: no rows, skipped")
            continue
        df = to_frame(rows)
        df.write_parquet(out / f"{name}.parquet")
        summary[name] = {"rows": df.height, "columns": df.width}
        log(f"wrote {name}.parquet ({df.height} rows x {df.width} cols)")
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
