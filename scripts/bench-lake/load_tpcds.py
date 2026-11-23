#!/usr/bin/env python3
"""Generate TPC-DS via DuckDB's tpcds extension and load it into the Catalyst
lake through the platform's own ingestion API (POST /tables + /ingest/.../parquet).

Unlike load_tpch.py, decimals are kept as native Iceberg decimal(p, s) — the
platform supports them since the CAT-115 fix, and widening to double breaks
exact predicates.

Usage:
  .venv/bin/python scripts/bench-lake/load_tpcds.py --sf 1 \
      --catalog tpcds --namespace sf1 --quality gold
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from load_tpch import _create_table, _iter_chunks, _login, _upload_chunk  # noqa: E402

TOKEN_REFRESH_SECS = 45 * 60

# Small dimensions first, big facts last.
TPCDS_TABLES = [
    "call_center", "catalog_page", "customer", "customer_address",
    "customer_demographics", "date_dim", "household_demographics", "income_band",
    "item", "promotion", "reason", "ship_mode", "store", "time_dim", "warehouse",
    "web_page", "web_site",
    "store_returns", "catalog_returns", "web_returns",
    "web_sales", "catalog_sales", "store_sales", "inventory",
]


def _iceberg_type(t: pa.DataType) -> tuple[str, pa.DataType | None]:
    """Map an arrow type to (iceberg type string, cast target or None)."""
    if pa.types.is_decimal(t):
        return f"decimal({t.precision}, {t.scale})", None
    if pa.types.is_date(t):
        return "date", None
    if pa.types.is_timestamp(t):
        return "timestamp", None
    if pa.types.is_boolean(t):
        return "boolean", None
    if pa.types.is_int64(t):
        return "long", None
    if pa.types.is_integer(t):
        return "integer", pa.int32()
    if pa.types.is_floating(t):
        return "double", pa.float64()
    return "string", (pa.string() if not pa.types.is_string(t) else None)


def generate(sf: float, out_dir: str) -> None:
    """Run dsdgen and write one zstd parquet per table (skips if already present)."""
    if all(os.path.exists(os.path.join(out_dir, f"{t}.parquet")) for t in TPCDS_TABLES):
        print(f"[tpcds] parquet already present in {out_dir}", flush=True)
        return
    os.makedirs(out_dir, exist_ok=True)
    con = duckdb.connect()
    con.execute("INSTALL tpcds; LOAD tpcds;")
    con.execute(f"CALL dsdgen(sf={sf})")
    for t in TPCDS_TABLES:
        path = os.path.join(out_dir, f"{t}.parquet")
        con.execute(f"COPY {t} TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
    print(f"[tpcds] generated sf={sf} -> {out_dir}", flush=True)


def load_table(args, token: str, table: str, path: str) -> dict:
    pf = pq.ParquetFile(path)
    fields, casts = [], {}
    for f in pf.schema_arrow:
        ice, cast = _iceberg_type(f.type)
        fields.append({"name": f.name, "data_type": ice, "nullable": True})
        if cast is not None:
            casts[f.name] = cast
    status = _create_table(args.api, token, args.catalog, args.namespace,
                           args.quality, table, fields)
    expected = pf.metadata.num_rows
    ingested = 0
    for i, chunk in enumerate(_iter_chunks(pf, casts, args.chunk_rows)):
        mode = "overwrite" if i == 0 else "append"
        ingested += _upload_chunk(args.api, token, f"{args.catalog}.{args.namespace}",
                                  table, chunk, mode, args.timeout)
    ok = "OK" if ingested == expected else "ROW-COUNT-MISMATCH"
    print(f"  {table:24s} {status:8s} {ingested:>11,}/{expected:<11,} {ok}", flush=True)
    return {"table": table, "rows": ingested, "expected": expected}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sf", type=float, default=1.0)
    ap.add_argument("--catalog", default="tpcds")
    ap.add_argument("--namespace", default=None, help="default: sf<N>")
    ap.add_argument("--quality", default="gold")
    ap.add_argument("--chunk-rows", type=int, default=3_000_000)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--tables", default=",".join(TPCDS_TABLES))
    ap.add_argument("--api", default=os.environ.get("API", "https://catalyst-api.atom.splittingatom.io"))
    ap.add_argument("--email", default=os.environ.get("BENCH_EMAIL", "claude@splittingatom.com"))
    ap.add_argument("--password", default=os.environ.get("BENCH_PASSWORD", "catalyst123"))
    ap.add_argument("--data-dir", default=os.environ.get(
        "BENCH_DATA_DIR", os.path.expanduser("~/catalyst-bench-data")))
    args = ap.parse_args()

    sf_tag = f"{args.sf:g}"
    args.namespace = args.namespace or f"sf{sf_tag}".replace(".", "_")
    out_dir = os.path.join(args.data_dir, f"tpcds_sf{sf_tag}")
    generate(args.sf, out_dir)

    print(f"[tpcds] loading {args.catalog}.{args.namespace} ({args.quality})", flush=True)
    results = []
    token, minted = _login(args.api, args.email, args.password), time.time()
    for table in [t.strip() for t in args.tables.split(",") if t.strip()]:
        try:
            # /auth/login is rate-limited; re-mint only before the ~1h JWT expires.
            if time.time() - minted > TOKEN_REFRESH_SECS:
                token, minted = _login(args.api, args.email, args.password), time.time()
            results.append(load_table(args, token, table, os.path.join(out_dir, f"{table}.parquet")))
        except Exception as e:  # noqa: BLE001 - record and continue
            print(f"  {table:24s} ERROR {type(e).__name__}: {str(e)[:300]}", flush=True)
            results.append({"table": table, "error": str(e)[:300]})

    failed = [r for r in results if "error" in r or r["rows"] != r["expected"]]
    print(f"[tpcds] done: {len(results) - len(failed)}/{len(results)} tables OK", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
