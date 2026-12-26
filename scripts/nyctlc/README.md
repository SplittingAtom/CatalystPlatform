# NYC TLC → Catalyst: Yellow + Green taxi trip dataset

Loads the NYC Taxi & Limousine Commission trip records
([source page](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page))
into the lake. First load: **Yellow and Green trips, Jan 2022 – Sep 2026**
(TLC publishes with a ~2-month lag), 204.7M rows. Tracked in Hadron CAT-308;
same pattern as `scripts/openf1` (CAT-305).

The older `nyc.taxi.*` Yellow tables (2022–2025, split unevenly) are separate
and untouched by this loader.

## What lands where

| Layer | Table | Contents |
|---|---|---|
| Bronze `nyc.tlc_raw` | `yellow_trips` | every raw row (201.4M), unified schema, **partitioned by `source_month`** |
| | `green_trips` | every raw row (3.26M), same layout + `ehail_fee`, `trip_type` |
| | `taxi_zones` | 265 TLC zones: `location_id` → `borough`, `zone`, `service_zone` |
| Gold `nyc.tlc` | `daily_summary` | per day × taxi type |
| | `hourly_profile` | per month × taxi type × ISO weekday (1=Mon) × hour |
| | `zone_monthly` | per month × taxi type × pickup zone (with zone/borough names) |
| | `borough_flows` | per month × taxi type × pickup borough × drop-off borough |
| | `load_audit` | per month: source rows, loaded rows, rows kept for gold, % excluded |

Every gold table has the same measures: `trips`, `passengers`, `distance_mi`,
`duration_min`, `fare_usd`, `tip_usd`, `total_usd`, `cbd_fee_usd`,
`card_trips` / `card_tip_usd` / `card_fare_usd`, plus the ratios
`avg_distance_mi`, `avg_duration_min`, `avg_total_usd`, `avg_speed_mph`,
`card_tip_pct`. Sums can be re-aggregated across rows; recompute ratios from
the sums (e.g. `sum(card_tip_usd) / sum(card_fare_usd)`), don't average them.

## Why gold is tables, not views

A view over ~200M bronze rows would scan bronze through the api's DuckDB
path on every query, which can OOM the api pod. So gold is aggregated
locally (polars) while loading and published as small tables. To query
bronze directly, **always filter on `source_month`** (partition pruning).

## Unified schema (`schema.py`)

TLC files drift: integer columns flip between Int32/Int64/Float64,
`airport_fee` vs `Airport_fee`, `cbd_congestion_fee` from 2025 (congestion
pricing), `request_source` from 2026, ns timestamps in 2022. Every month is
mapped onto one fixed schema; Yellow and Green share names
(`pickup_datetime`, not `tpep_`/`lpep_`). An unknown new column stops the
load (`unmapped columns ...`), so you can choose its mapping in `schema.py`.

## Gold cleaning rules (`aggregates.py`)

Bronze keeps every row. Gold drops trips where the pickup falls outside the
file's month (clock errors), the duration is ≤ 0 or > 6 h, the distance is
outside 0–200 mi, or `total_amount` is outside $0–$1,000 (refunds and voids
are negative). That excludes 1.8% of Yellow and 0.9% of Green overall; the
worst single month is 4.6% (`load_audit`).

## Running it

```bash
cd scripts/nyctlc
export CATALYST_EMAIL=... CATALYST_PASSWORD=...   # ingest rights
DATA=~/nyctlc-data                                # ~3.2 GB for 2022-01..2026-09

../../.venv/bin/python fetch.py --start 2022-01 --end 2026-09 --out $DATA   # ~10 min
../../.venv/bin/python ingest.py --data $DATA                               # ~25 min
```

**Adding new months** (e.g. when TLC publishes Oct 2026): rerun `fetch.py`
with a later `--end`. Unpublished months answer 403 and are skipped. Then
rerun `ingest.py`. `ledger.json` skips months already appended, and gold is
rebuilt from the cached per-month aggregates. `--restart` forgets the ledger
and overwrites bronze from the first month; `--gold-only` just republishes
gold.

If an ingest dies during an upload, check that month's bronze count against
`load_audit` before re-running. The ledger is written only after a successful
upload, so a commit whose response was lost would be appended twice.

## Example queries

```sql
-- Yellow trips, revenue and tip rate by year
SELECT year(trip_date) AS yr, sum(trips) AS trips, sum(total_usd) AS revenue,
       100 * sum(card_tip_usd) / sum(card_fare_usd) AS card_tip_pct
FROM nyc.tlc.daily_summary WHERE taxi_type = 'yellow' GROUP BY 1 ORDER BY 1;

-- Busiest pickup zones in 2026
SELECT zone, borough, sum(trips) AS trips FROM nyc.tlc.zone_monthly
WHERE year(source_month) = 2026 GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10;

-- Raw trips: always filter the partition column
SELECT * FROM nyc.tlc_raw.yellow_trips
WHERE source_month = DATE '2026-09-01' AND pu_location_id = 132 LIMIT 100;
```
