#!/usr/bin/env python3
"""Load a locally-generated TPC-H parquet dataset into the Catalyst lake via the
platform's OWN ingestion API (no pyiceberg side-door) — Workstream E.2.

For each TPC-H table:
  1. Derive an Iceberg field list from the parquet schema, normalising types the
     platform's create-table path can't express (decimal128 -> double). This keeps
     the created table schema and the appended data in agreement.
  2. Create the table via  POST {API}/tables  (idempotent — 400 "exists" is fine).
  3. Stream the parquet in row-group batches, accumulate ~chunk-rows per chunk,
     cast decimals to float64, and upload each chunk as a parquet file via
     POST {API}/ingest/{catalog.namespace}/{table}/parquet?mode=...
     The FIRST chunk of each table uses mode=overwrite (so re-runs are clean),
     every later chunk uses mode=append.

Chunking is required: the parquet route reads the whole upload into memory
(ingestion.py), so a single 1.6 GB lineitem upload would OOM the API pod.

Immutable style: builds new arrow tables per chunk; never mutates inputs.

Usage:
  .venv/bin/python scripts/bench-lake/load_tpch.py \
      --sf-dir ~/catalyst-bench-data/tpch_sf10 \
      --catalog bench --namespace bench_tpch --quality bronze \
      --chunk-rows 5000000
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time

import pyarrow as pa
import pyarrow.parquet as pq
import requests

# Fixed TPC-H load order: dimensions first, big facts last. Names are the parquet
# basenames (without .parquet) and become the Iceberg table names verbatim.
TPCH_TABLES = [
    "region",
    "nation",
    "supplier",
    "customer",
    "part",
    "partsupp",
    "orders",
    "lineitem",
]


def _login(api: str, email: str, password: str) -> str:
    r = requests.post(
        f"{api}/auth/login",
        json={"email": email, "password": password},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def _normalize_type(arrow_type: pa.DataType) -> tuple[str, pa.DataType | None]:
    """Map an arrow type to (iceberg_data_type_string, cast_target_or_None).

    cast_target is the arrow type each chunk column must be cast to so the
    uploaded data matches the created Iceberg schema. None => no cast needed.
    Mirrors core/catalog.py TYPE_MAP / arrow_type_to_iceberg, but decimals
    (which that path would silently turn into 'string') are widened to double.
    """
    if pa.types.is_decimal(arrow_type):
        return "double", pa.float64()
    if pa.types.is_timestamp(arrow_type):
        return "timestamp", None
    if pa.types.is_date(arrow_type):
        return "date", None
    if pa.types.is_boolean(arrow_type):
        return "boolean", None
    if pa.types.is_int64(arrow_type) or pa.types.is_uint64(arrow_type) or pa.types.is_uint32(arrow_type):
        return "long", None
    if pa.types.is_integer(arrow_type):
        return "integer", None
    if pa.types.is_float64(arrow_type):
        return "double", None
    if pa.types.is_floating(arrow_type):
        return "double", pa.float64()
    if pa.types.is_binary(arrow_type) or pa.types.is_large_binary(arrow_type):
        return "binary", None
    return "string", None


def _plan_schema(schema: pa.Schema) -> tuple[list[dict], dict[str, pa.DataType]]:
    """Return (field_defs_for_create, {col_name: cast_target}) from a parquet schema."""
    field_defs: list[dict] = []
    casts: dict[str, pa.DataType] = {}
    for field in schema:
        ice_type, cast_target = _normalize_type(field.type)
        field_defs.append({"name": field.name, "data_type": ice_type, "nullable": True})
        if cast_target is not None:
            casts[field.name] = cast_target
    return field_defs, casts


def _cast_batch(tbl: pa.Table, casts: dict[str, pa.DataType]) -> pa.Table:
    """Return a new table with the given columns cast to their target types."""
    if not casts:
        return tbl
    for name, target in casts.items():
        idx = tbl.schema.get_field_index(name)
        col = tbl.column(idx).cast(target)
        tbl = tbl.set_column(idx, name, col)
    return tbl


def _create_table(api: str, token: str, catalog: str, namespace: str, quality: str,
                  table: str, field_defs: list[dict]) -> str:
    body = {
        "catalog": {"name": catalog},
        "namespace": {"name": namespace, "quality": quality},
        "table": {"name": table, "fields": field_defs, "partition_by": []},
    }
    r = requests.post(
        f"{api}/tables",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
        timeout=60,
    )
    if r.status_code == 200:
        return f"created {r.json().get('table_identifier')}"
    detail = ""
    try:
        detail = json.dumps(r.json())
    except Exception:
        detail = r.text[:200]
    # Treat "already exists" as success (idempotent re-run).
    if r.status_code == 400 and "exist" in detail.lower():
        return "exists"
    raise RuntimeError(f"create_table {table} HTTP {r.status_code}: {detail[:300]}")


def _upload_chunk(api: str, token: str, ns_path: str, table: str, tbl: pa.Table,
                  mode: str, timeout: int) -> int:
    """Write `tbl` to an in-memory parquet buffer and POST it. Retries on 429/5xx."""
    buf = io.BytesIO()
    pq.write_table(tbl, buf, compression="zstd")
    data = buf.getvalue()
    url = f"{api}/ingest/{ns_path}/{table}/parquet"
    for attempt in range(5):
        files = {"file": (f"{table}.parquet", io.BytesIO(data), "application/octet-stream")}
        r = requests.post(
            url,
            params={"mode": mode},
            files=files,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        )
        if r.status_code == 200:
            return int(r.json().get("rows_ingested", tbl.num_rows))
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 4:
            wait = 3.0 * (attempt + 1)
            print(f"    [retry {attempt+1}] HTTP {r.status_code}, waiting {wait:.0f}s", flush=True)
            time.sleep(wait)
            continue
        raise RuntimeError(f"upload {table} HTTP {r.status_code}: {r.text[:300]}")
    raise RuntimeError(f"upload {table}: exhausted retries")


def _iter_chunks(pf: pq.ParquetFile, casts: dict[str, pa.DataType], chunk_rows: int):
    """Yield cast pa.Tables of up to chunk_rows, streamed via row-group batches."""
    batches: list[pa.RecordBatch] = []
    acc = 0
    for batch in pf.iter_batches(batch_size=262144):
        batches.append(batch)
        acc += batch.num_rows
        if acc >= chunk_rows:
            yield _cast_batch(pa.Table.from_batches(batches), casts)
            batches, acc = [], 0
    if batches:
        yield _cast_batch(pa.Table.from_batches(batches), casts)


def load_table(api: str, token: str, catalog: str, namespace: str, quality: str,
               table: str, path: str, chunk_rows: int, timeout: int) -> dict:
    pf = pq.ParquetFile(path)
    total_rows = pf.metadata.num_rows
    field_defs, casts = _plan_schema(pf.schema_arrow)
    ns_path = f"{catalog}.{namespace}"

    create_status = _create_table(api, token, catalog, namespace, quality, table, field_defs)
    print(f"  [{table}] {create_status}; {total_rows:,} rows, chunk={chunk_rows:,}", flush=True)

    ingested = 0
    t0 = time.time()
    for i, chunk in enumerate(_iter_chunks(pf, casts, chunk_rows)):
        mode = "overwrite" if i == 0 else "append"
        n = _upload_chunk(api, token, ns_path, table, chunk, mode, timeout)
        ingested += n
        print(f"    chunk {i} mode={mode} rows={n:,} total={ingested:,}/{total_rows:,} "
              f"({time.time()-t0:.0f}s)", flush=True)
    return {"table": table, "rows": ingested, "expected": total_rows, "seconds": time.time() - t0}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sf-dir", required=True, help="dir of TPC-H *.parquet files")
    ap.add_argument("--catalog", default=os.environ.get("BENCH_CATALOG", "bench"))
    ap.add_argument("--namespace", default="bench_tpch")
    ap.add_argument("--quality", default="bronze")
    ap.add_argument("--chunk-rows", type=int, default=5_000_000)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--tables", default=",".join(TPCH_TABLES),
                    help="comma list; default all in load order")
    ap.add_argument("--api", default=os.environ.get("API", "https://catalyst-api.atom.splittingatom.io"))
    ap.add_argument("--email", default=os.environ.get("BENCH_EMAIL", "claude@splittingatom.com"))
    ap.add_argument("--password", default=os.environ.get("BENCH_PASSWORD") or os.environ.get("CATALYST_TEST_PASSWORD"))
    ap.add_argument("--out", default=None, help="optional manifest JSON path")
    args = ap.parse_args()
    if not args.password:
        ap.error("set BENCH_PASSWORD or CATALYST_TEST_PASSWORD, or pass --password")

    sf_dir = os.path.expanduser(args.sf_dir)
    tables = [t.strip() for t in args.tables.split(",") if t.strip()]
    token = _login(args.api, args.email, args.password)

    print(f"[load_tpch] {args.catalog}.{args.namespace} <- {sf_dir} ({len(tables)} tables)", flush=True)
    results = []
    for table in tables:
        path = os.path.join(sf_dir, f"{table}.parquet")
        if not os.path.exists(path):
            print(f"  [{table}] SKIP: {path} missing", flush=True)
            results.append({"table": table, "error": "file missing"})
            continue
        try:
            # A JWT lives ~1h; re-mint before the big facts to be safe.
            if table in ("orders", "lineitem"):
                token = _login(args.api, args.email, args.password)
            results.append(load_table(args.api, token, args.catalog, args.namespace,
                                      args.quality, table, path, args.chunk_rows, args.timeout))
        except Exception as e:  # noqa: BLE001 - record and continue to next table
            print(f"  [{table}] ERROR: {type(e).__name__}: {str(e)[:300]}", flush=True)
            results.append({"table": table, "error": f"{type(e).__name__}: {str(e)[:300]}"})

    manifest = {"catalog": args.catalog, "namespace": args.namespace, "results": results}
    print("\n[load_tpch] summary:")
    for r in results:
        if "error" in r:
            print(f"  {r['table']:10s} ERROR {r['error'][:80]}")
        else:
            ok = "OK" if r["rows"] == r["expected"] else "ROW-COUNT-MISMATCH"
            print(f"  {r['table']:10s} {r['rows']:>12,}/{r['expected']:<12,} {r['seconds']:6.0f}s {ok}")

    if args.out:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w") as f:
            json.dump(manifest, f, indent=2)
        print(f"[load_tpch] manifest -> {args.out}")

    return 0 if all("error" not in r for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
