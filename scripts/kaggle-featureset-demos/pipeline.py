#!/usr/bin/env python
"""Kaggle -> Catalyst -> Feature Store pipeline.

Usage: pipeline.py <spec.json> [--skip-download]

Spec fields:
  slug        Kaggle "owner/dataset" ref
  file        optional file name inside the dataset zip (else: largest .csv)
  table       target table name (kaggle.datasets.<table>)
  entity      feature entity name
  entity_desc entity description
  keys        list of key column names (post-normalization); "row_id" => synthesized
  event       {"col": name} | {"year_col": name} | null (=> synthesized as_of)
  features    optional explicit feature column list; default = numeric non-key cols (cap 12)
  desc        feature view description
  tags        list of tags
"""
import io
import json
import re
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import polars as pl
import requests

API = "https://catalyst-api.atom.splittingatom.io"
SCRATCH = Path(__file__).parent
DATA = SCRATCH / "data"
DATA.mkdir(exist_ok=True)
ROW_CAP = 100_000
NULLS = ["", "NA", "N/A", "n/a", "?", "null", "NULL", "None", "-", "--", "nan", "NaN"]


def log(msg: str) -> None:
    print(f"[pipeline] {msg}", flush=True)


def normalize(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    s = re.sub(r"[^a-zA-Z0-9]", "_", s)
    s = s.lower()
    s = re.sub(r"_+", "_", s).strip("_")
    if s and s[0].isdigit():
        s = "c_" + s
    return s or "column"


_TOKEN: dict = {"value": None, "at": 0.0}


def get_token() -> str:
    import os
    import time

    if _TOKEN["value"] and time.time() - _TOKEN["at"] < 2400:
        return _TOKEN["value"]
    email = os.environ.get("CATALYST_EMAIL")
    password = os.environ.get("CATALYST_PASSWORD")
    if not email or not password:
        raise RuntimeError("set CATALYST_EMAIL and CATALYST_PASSWORD in the environment")
    for attempt in range(6):
        r = requests.post(
            f"{API}/auth/login",
            json={"email": email, "password": password},
            timeout=30,
        )
        if r.status_code == 429:
            wait = 30 * (attempt + 1)
            log(f"login rate-limited; waiting {wait}s")
            time.sleep(wait)
            continue
        r.raise_for_status()
        _TOKEN["value"] = r.json()["access_token"]
        _TOKEN["at"] = time.time()
        return _TOKEN["value"]
    raise RuntimeError("login still rate-limited after retries")


def download(slug: str, file_name: str | None) -> Path:
    safe = slug.replace("/", "__")
    out = DATA / f"{safe}.zip"
    if out.exists() and out.stat().st_size > 0:
        log(f"cached {out.name}")
        return out
    url = f"https://www.kaggle.com/api/v1/datasets/download/{slug}"
    if file_name:
        url += f"?fileName={requests.utils.quote(file_name)}"
    log(f"downloading {url}")
    with requests.get(url, stream=True, timeout=300, headers={"User-Agent": "Mozilla/5.0"}) as r:
        r.raise_for_status()
        with open(out, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    log(f"downloaded {out.stat().st_size} bytes")
    return out


def extract_csv(zpath: Path, file_name: str | None) -> Path:
    raw = zpath.read_bytes()
    if raw[:2] != b"PK":  # not a zip -> raw csv
        p = DATA / (zpath.stem + ".csv")
        p.write_bytes(raw)
        return p
    zf = zipfile.ZipFile(io.BytesIO(raw))
    names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
    if not names:
        raise RuntimeError(f"no csv found in {zpath.name}: {zf.namelist()[:10]}")
    if file_name:
        matches = [n for n in names if n.split("/")[-1] == file_name or n == file_name]
        if not matches:
            raise RuntimeError(f"{file_name} not in zip: {names[:10]}")
        pick = matches[0]
    else:
        pick = max(names, key=lambda n: zf.getinfo(n).file_size)
    log(f"extracting {pick}")
    tgt = DATA / (zpath.stem + "__" + normalize(pick.split("/")[-1]) + ".csv")
    tgt.write_bytes(zf.read(pick))
    return tgt


def load_frame(csv_path: Path) -> pl.DataFrame:
    try:
        df = pl.read_csv(
            csv_path, infer_schema_length=10000, null_values=NULLS,
            encoding="utf8-lossy", ignore_errors=True, truncate_ragged_lines=True,
        )
    except Exception as e:
        log(f"strict read failed ({e}); retrying all-string")
        df = pl.read_csv(
            csv_path, infer_schema=False, null_values=NULLS,
            encoding="utf8-lossy", truncate_ragged_lines=True,
        )
    # normalize + dedupe column names
    seen: dict[str, int] = {}
    new_names = []
    for c in df.columns:
        n = normalize(c)
        if n in seen:
            seen[n] += 1
            n = f"{n}_{seen[n]}"
        else:
            seen[n] = 1
        new_names.append(n)
    df.columns = new_names
    return df


def apply_renames(df: pl.DataFrame, spec: dict) -> pl.DataFrame:
    renames = spec.get("rename") or {}
    renames = {a: b for a, b in renames.items() if a in df.columns}
    return df.rename(renames) if renames else df


def prepare(df: pl.DataFrame, spec: dict) -> tuple[pl.DataFrame, str, list[str]]:
    """Returns (df, event_col, keys)."""
    keys = spec["keys"]
    event = spec.get("event")

    # synthesized row key
    if keys == "row_id" or keys == ["row_id"]:
        df = df.with_row_index("row_id").with_columns(pl.col("row_id").cast(pl.Int64))
        keys = ["row_id"]
    for k in keys:
        if k not in df.columns:
            raise RuntimeError(f"key column '{k}' missing; have {df.columns[:20]}")

    # event time
    if event and event.get("col"):
        ec = event["col"]
        if ec not in df.columns:
            raise RuntimeError(f"event col '{ec}' missing; have {df.columns[:20]}")
        dt = df.schema[ec]
        if dt == pl.Datetime or isinstance(dt, pl.Datetime):
            df = df.with_columns(pl.col(ec).dt.cast_time_unit("us"))
        elif dt == pl.Date:
            df = df.with_columns(pl.col(ec).cast(pl.Datetime("us")))
        else:
            fmt = event.get("fmt")
            expr = pl.col(ec).cast(pl.Utf8).str.strip_chars()
            parsed = df.with_columns(
                expr.str.to_datetime(format=fmt, strict=False, time_unit="us").alias("__ev")
            )
            frac_null = parsed["__ev"].null_count() / max(len(parsed), 1)
            if frac_null > 0.5:
                parsed = df.with_columns(
                    expr.str.to_date(format=fmt, strict=False).cast(pl.Datetime("us")).alias("__ev")
                )
                frac_null = parsed["__ev"].null_count() / max(len(parsed), 1)
            if frac_null > 0.5:
                raise RuntimeError(f"could not parse event col '{ec}' as datetime ({frac_null:.0%} null)")
            df = parsed.drop(ec).rename({"__ev": ec})
        df = df.filter(pl.col(ec).is_not_null())
        event_col = ec
    elif event and event.get("year_col"):
        yc = event["year_col"]
        df = df.filter(pl.col(yc).is_not_null())
        yr = pl.col(yc).cast(pl.Float64, strict=False).cast(pl.Int32, strict=False)
        df = df.with_columns(yr.alias("__yr")).filter(
            pl.col("__yr").is_between(1000, 2030)
        )
        df = df.with_columns(
            pl.datetime(pl.col("__yr"), 7, 1, time_unit="us").alias("season_ts")
        ).drop("__yr")
        event_col = "season_ts"
    else:
        # deterministic spread over 2025-07-01 .. 2026-06-30
        n = len(df)
        base = datetime(2025, 7, 1)
        span = 365 * 24 * 3600
        df = df.with_row_index("__i").with_columns(
            (pl.lit(base) + pl.duration(seconds=(pl.col("__i") * span / max(n, 1)).cast(pl.Int64)))
            .dt.cast_time_unit("us")
            .alias("as_of")
        ).drop("__i")
        event_col = "as_of"

    # drop rows with null keys
    for k in keys:
        df = df.filter(pl.col(k).is_not_null())

    if len(df) > ROW_CAP:
        df = df.head(ROW_CAP)
        log(f"capped to {ROW_CAP} rows")
    return df, event_col, keys


def pick_features(df: pl.DataFrame, spec: dict, keys: list[str], event_col: str) -> list[str]:
    if spec.get("features"):
        feats = spec["features"]
        missing = [f for f in feats if f not in df.columns]
        if missing:
            raise RuntimeError(f"feature cols missing: {missing}; have {df.columns[:25]}")
        return feats
    exclude = set(keys) | {event_col}
    numeric = [c for c, t in df.schema.items() if t.is_numeric() and c not in exclude]
    if len(numeric) >= 2:
        return numeric[:12]
    other = [c for c in df.columns if c not in exclude and c not in numeric]
    return (numeric + other)[:12]


def ingest(df: pl.DataFrame, table: str, token: str) -> dict:
    pq_path = DATA / f"{table}.parquet"
    df.write_parquet(pq_path)
    log(f"uploading {pq_path.name} ({pq_path.stat().st_size} bytes, {len(df)} rows)")
    with open(pq_path, "rb") as f:
        r = requests.post(
            f"{API}/ingest/bulk",
            params={"domain": "kaggle", "database": "datasets", "quality": "gold"},
            headers={"Authorization": f"Bearer {token}"},
            files={"files": (f"{table}.parquet", f, "application/octet-stream")},
            timeout=600,
        )
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise RuntimeError(f"ingest errors: {body['errors']}")
    imported = body["imported"][0]
    log(f"ingested {imported['rows']} rows -> {imported['table']}")
    return imported


def register(spec: dict, event_col: str, keys: list[str], features: list[str], token: str) -> dict:
    h = {"Authorization": f"Bearer {token}"}
    # entity (tolerate already-exists)
    r = requests.post(
        f"{API}/features/entities",
        json={"name": spec["entity"], "description": spec.get("entity_desc"), "key_columns": keys},
        headers=h, timeout=60,
    )
    if r.status_code == 201:
        log(f"entity '{spec['entity']}' created")
    elif r.status_code in (400, 409) and "exist" in r.text.lower():
        log(f"entity '{spec['entity']}' already exists")
    else:
        raise RuntimeError(f"entity create failed {r.status_code}: {r.text[:300]}")

    view_name = spec.get("view") or f"{spec['table']}_features"
    body = {
        "name": view_name,
        "entity": spec["entity"],
        "table": {"namespace": "kaggle.datasets", "name": spec["table"]},
        "event_time_column": event_col,
        "feature_columns": [{"name": f} for f in features],
        "description": spec.get("desc"),
        "owner": "claude",
        "tags": ["kaggle"] + spec.get("tags", []),
    }
    r = requests.post(f"{API}/features/views", json=body, headers=h, timeout=120)
    if r.status_code == 201:
        out = r.json()
        warn = out.get("warnings") or []
        log(f"view '{view_name}' registered ({len(features)} features)"
            + (f" warnings={[w['code'] for w in warn]}" if warn else ""))
        return out
    raise RuntimeError(f"view create failed {r.status_code}: {r.text[:500]}")


def run(spec: dict) -> None:
    token = get_token()
    z = download(spec["slug"], spec.get("dl_file"))
    csvp = extract_csv(z, spec.get("file"))
    df = load_frame(csvp)
    df = apply_renames(df, spec)
    log(f"loaded {len(df)} rows x {len(df.columns)} cols")
    df, event_col, keys = prepare(df, spec)
    features = pick_features(df, spec, keys, event_col)
    ingest(df, spec["table"], token)
    register(spec, event_col, keys, features, token)
    log(f"DONE {spec['table']}")


if __name__ == "__main__":
    spec_file = sys.argv[1]
    spec = json.loads(Path(spec_file).read_text())
    run(spec)
