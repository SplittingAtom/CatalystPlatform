#!/usr/bin/env python3
"""Append Arrow data to an existing Catalyst table over Arrow Flight (DoPut).

See docs/ingestion/flight-put.md. Uploads must be enabled on flight-rust, and its
gRPC port is reachable only from inside the cluster.

    pip install pyarrow

    export CATALYST_API_KEY=...
    python flight_upload.py sales.raw.orders orders.parquet

From a program, `upload` takes anything that yields Arrow record batches: a
table's `to_reader()`, a Parquet file, or an ADBC cursor's `fetch_record_batch()`.
"""

import argparse
import json
import os

import pyarrow as pa
import pyarrow.flight as flight
import pyarrow.parquet as pq

# One message may hold at most 64 MB, so split batches well below that.
MAX_BATCH_BYTES = 16 * 1024 * 1024


def split(batch):
    """Cut a batch into slices of at most about MAX_BATCH_BYTES."""
    rows = max(1, batch.num_rows * MAX_BATCH_BYTES // max(batch.nbytes, 1))
    for start in range(0, batch.num_rows, rows):
        yield batch.slice(start, rows)


def upload(client, api_key, table, reader, timeout=600):
    """Append every batch of `reader` to `table` ("catalog.namespace.table") in one commit.

    Returns {"rows": ..., "files": ..., "snapshot_id": ...}. If the source fails
    midway, nothing is committed and its error is raised.
    """
    namespace, name = table.rsplit(".", 1)
    descriptor = flight.FlightDescriptor.for_command(
        json.dumps({"namespace": namespace, "table": name, "mode": "append"}).encode()
    )
    options = flight.FlightCallOptions(
        headers=[(b"x-api-key", api_key.encode())], timeout=timeout
    )
    writer, results = client.do_put(descriptor, reader.schema, options=options)
    try:
        for batch in reader:
            for part in split(batch):
                writer.write_batch(part)
    except BaseException:
        abort(writer)
        raise
    writer.done_writing()
    result = results.read()
    writer.close()  # raises the server's error, if there was one
    return json.loads(result.to_pybytes())


def abort(writer):
    """End an upload without committing it.

    pyarrow cannot cancel a call, and closing or dropping the writer ends the
    stream normally, which commits what was sent. A message without data makes
    the server refuse the upload instead.
    """
    try:
        writer.write_metadata(b"abort")
        writer.close()
    except (pa.ArrowException, OSError):
        pass  # the refusal, or a call that had already failed


def main():
    parser = argparse.ArgumentParser(description="Append a Parquet file to a Catalyst table")
    parser.add_argument("table", help="catalog.namespace.table")
    parser.add_argument("file", help="Parquet file with exactly the table's columns")
    parser.add_argument("--server", default="grpc://flight-rust.catalyst:8816")
    args = parser.parse_args()

    source = pq.ParquetFile(args.file)
    reader = pa.RecordBatchReader.from_batches(source.schema_arrow, source.iter_batches())
    with flight.connect(args.server) as client:
        print(upload(client, os.environ["CATALYST_API_KEY"], args.table, reader))


if __name__ == "__main__":
    main()
