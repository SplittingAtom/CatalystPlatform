# OpenF1 → Catalyst: F1 season dataset

Loads a full Formula 1 season from the [OpenF1](https://openf1.org) public API
into the lake for analysis. First load: the **2026 season** (24 rounds, 2
cancelled; data through Abu Dhabi, 2026-12-06). Tracked in Hadron CAT-305.

> **License:** OpenF1 data is CC BY-NC-SA 4.0 — non-commercial. Use it for
> demos and analysis only; never ship it as product content.

## What lands where

| Layer | Objects |
|---|---|
| Bronze `f1.openf1_raw.*` | One table per OpenF1 endpoint, with a `season` column: `meetings`, `sessions`, `drivers`, `session_result`, `starting_grid`, `laps`, `pit`, `stints`, `race_control`, `weather`, `position`, `intervals`, `overtakes`, `team_radio`, `championship_drivers`, `championship_teams` |
| Bronze telemetry | `car_data` (speed/throttle/brake/rpm/gear/DRS) and `location` (x/y/z) at ~3.7 Hz per car — tens of millions of rows each, **partitioned by `meeting_key`** |
| Gold views `f1.openf1.*` | `race_results`, `qualifying_results`, `driver_standings`, `constructor_standings`, `championship_progression` (SQL in `views/`) |

Raw quirks kept in bronze (the views parse them): `session_result.position` is
a string (`RT`, nulls for non-classified); `duration` / `gap_to_leader` hold a
`[Q1, Q2, Q3]` JSON array for qualifying, `"+N LAPS"` for lapped cars.
Standings use OpenF1's official championship tables, which can differ by a
few points from summed per-race points (post-race penalties).

## Running it

```bash
cd scripts/openf1
export CATALYST_EMAIL=... CATALYST_PASSWORD=...   # account with ingest + views rights
OUT=~/openf1-data                                 # needs a few GB for telemetry

../../.venv/bin/python fetch.py --year 2026 --out $OUT       # ~15 min, results/timing
../../.venv/bin/python ingest.py --year 2026 --data $OUT     # 16 bronze tables
../../.venv/bin/python create_views.py                       # gold views (idempotent)

../../.venv/bin/python telemetry.py --year 2026 --out $OUT   # ~4 h, car_data + location
../../.venv/bin/python ingest.py --telemetry --year 2026 --data $OUT
```

Everything is re-entrant: `fetch.py` caches every response under
`$OUT/<year>/raw/`, and `telemetry.py` writes one part per (session, driver),
so a re-run resumes where it stopped. To add a later season, run the same
steps with `--year N` and `ingest.py --append`, then add a `season` filter to
the views.

## Querying the telemetry safely

`car_data` / `location` are large enough to OOM the api pod's DuckDB path
(see the lineitem incident). Always filter on `meeting_key` (partition
pruning), ideally also `session_key` and `driver_number`, and prefer the Rust
DataFusion engine for heavy scans.

## Gotchas learned building this

- OpenF1 free tier: 3 req/s, 30 req/min, no key. `fetch.get` spaces calls 2.1 s apart.
- `session_key` is not chronological — filter by `meeting_key`, not key ranges.
- Telemetry for a whole session returns **422 "too much data"**; even one
  driver's 9-hour testing day does. `telemetry.py` pulls per driver and, on
  422, splits the session (±2 h) into halving `date>=…&date<…` windows.
- `/ingest/bulk` creates `timestamp` columns and then rejects tz-aware data
  (CAT-307) — `ingest.py` converts to naive UTC first.
- View SQL: no apostrophes in comments, and use `QUALIFY` rather than an
  alias-qualified derived column (`a.rn`) — both break the api's regex table
  detection / column pruning (CAT-306, CAT-93).
- View definitions are cached by the query engine for 30 s after an update.
