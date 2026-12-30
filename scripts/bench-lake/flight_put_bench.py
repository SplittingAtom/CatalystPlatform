#!/usr/bin/env python3
"""Arrow Flight DoPut against POST /ingest/{ns}/{table}/parquet (CAT-166).

Both start from the same Arrow table in memory and end when the server reports
the commit, so the REST time includes writing the Parquet file. Appends to
existing empty tables with the data's schema; use throwaway ones.

    BENCH_API_KEY=... python scripts/bench-lake/flight_put_bench.py \\
        --flight grpc://localhost:8816 --api http://localhost:8000 --runs 3 \\
        catalog.ns.table=data.parquet [...]
"""
import argparse
import http.client
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import pyarrow.flight as flight
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))
from flight_upload import upload  # noqa: E402

BOUNDARY = "catalyst-bench"


def rest_upload(api, key, table, data):
    """Returns (seconds writing Parquet, seconds in the request, file bytes)."""
    namespace, name = table.rsplit(".", 1)
    with tempfile.NamedTemporaryFile(suffix=".parquet") as f:
        start = time.perf_counter()
        pq.write_table(data, f.name, compression="zstd")
        encode = time.perf_counter() - start
        size = os.path.getsize(f.name)
        head = (f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="data.parquet"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        tail = f"\r\n--{BOUNDARY}--\r\n".encode()
        url = urlsplit(api)
        cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        conn = cls(url.netloc, timeout=600, blocksize=1 << 20)
        start = time.perf_counter()
        conn.putrequest("POST", f"/ingest/{namespace}/{name}/parquet?mode=append")
        conn.putheader("X-API-Key", key)
        conn.putheader("Content-Type", f"multipart/form-data; boundary={BOUNDARY}")
        conn.putheader("Content-Length", str(len(head) + size + len(tail)))
        conn.endheaders()
        conn.send(head)
        conn.send(f)
        conn.send(tail)
        answer = conn.getresponse()
        body = answer.read()
        if answer.status != 200:
            raise RuntimeError(f"REST {answer.status}: {body[:300]!r}")
        return encode, time.perf_counter() - start, size


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--flight", required=True)
    p.add_argument("--api", required=True)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("target", nargs="+", help="catalog.ns.table=file.parquet")
    args = p.parse_args()
    key = os.environ["BENCH_API_KEY"]
    client = flight.connect(args.flight)
    out = []
    for target in args.target:
        table, path = target.split("=", 1)
        data = pq.read_table(path).combine_chunks()
        put, rest, encode, size = [], [], [], 0
        for _ in range(args.runs):  # alternate, so drift hits both alike
            start = time.perf_counter()
            result = upload(client, key, table, data.to_reader())
            put.append(time.perf_counter() - start)
            assert result["rows"] == data.num_rows, result
            enc, request, size = rest_upload(args.api, key, table, data)
            encode.append(enc)
            rest.append(enc + request)
        a, b = statistics.median(put), statistics.median(rest)
        row = {"table": table, "rows": data.num_rows, "columns": data.num_columns,
               "arrow_mb": round(data.nbytes / 1e6), "parquet_mb": round(size / 1e6),
               "doput_s": [round(x, 2) for x in put], "rest_s": [round(x, 2) for x in rest],
               "of_which_encode_s": round(statistics.median(encode), 2),
               "doput_mb_s": round(data.nbytes / 1e6 / a), "rest_mb_s": round(data.nbytes / 1e6 / b),
               "speedup": round(b / a, 2)}
        out.append(row)
        print(json.dumps(row), flush=True)
    return out


if __name__ == "__main__":
    main()
