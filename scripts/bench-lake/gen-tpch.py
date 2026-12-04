#!/usr/bin/env python3
"""Generate TPC-H parquet locally via DuckDB's tpch extension.

Deterministic, no download. Writes one parquet file per table to
$BENCH_DATA_DIR/tpch_sf<SF>/. Part of the frozen benchmark contract.

Usage:  .venv/bin/python scripts/bench-lake/gen-tpch.py <scale_factor>
"""
import os
import sys
import time
import duckdb

TABLES = ["lineitem", "orders", "customer", "part", "partsupp", "supplier", "nation", "region"]


def main() -> int:
    sf = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0
    data_dir = os.environ.get("BENCH_DATA_DIR", os.path.expanduser("~/catalyst-bench-data"))
    sf_tag = str(sf).rstrip("0").rstrip(".") if "." in str(sf) else str(sf)
    out_dir = os.path.join(data_dir, f"tpch_sf{sf_tag}")
    os.makedirs(out_dir, exist_ok=True)

    con = duckdb.connect()
    con.execute("INSTALL tpch; LOAD tpch;")
    t0 = time.time()
    print(f"[gen-tpch] dbgen sf={sf} -> {out_dir}", flush=True)
    con.execute(f"CALL dbgen(sf={sf})")
    print(f"[gen-tpch] dbgen done in {time.time()-t0:.1f}s", flush=True)

    manifest = []
    for tbl in TABLES:
        path = os.path.join(out_dir, f"{tbl}.parquet")
        con.execute(
            f"COPY {tbl} TO '{path}' (FORMAT parquet, COMPRESSION zstd)"
        )
        rows = con.execute(f"SELECT count(*) FROM {tbl}").fetchall()[0][0]
        size = os.path.getsize(path)
        manifest.append((tbl, rows, size))
        print(f"[gen-tpch] {tbl:9s} rows={rows:>12,} size={size/1e6:8.1f} MB", flush=True)

    total = sum(m[2] for m in manifest)
    print(f"[gen-tpch] TOTAL parquet = {total/1e9:.2f} GB in {time.time()-t0:.1f}s", flush=True)
    print(f"[gen-tpch] out_dir={out_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
