# Arrow Flight uploads (DoPut)

`flight-rust` accepts Arrow data on its gRPC port (8816) and appends it to an existing Iceberg
table in one commit (CAT-165, spec §4.1). It is **off by default**: set `FLIGHT_PUT_ENABLED=true`
on the `flight-rust` deployment to turn it on. While off, DoPut answers `UNIMPLEMENTED`. The gRPC port
has no ingress, so uploads come from inside the cluster (`grpc://flight-rust.catalyst:8816`).

## The call

The first message carries a command descriptor, JSON with exactly these fields. Any other field is
refused.

```json
{"namespace": "catalog.namespace", "table": "table", "mode": "append"}
```

Send the credential as for a query (`authorization: Bearer …` or `x-api-key`). The answer is one
`PutResult` whose metadata is `{"rows": 50000, "files": 1, "snapshot_id": 123}`. An upload with no
rows commits nothing and has a null `snapshot_id`.

**Finish the stream only when all data was sent.** A stream that ends normally means "commit this".
A client that is killed or timed out commits nothing. But pyarrow has no way to cancel an upload:
closing the writer or the client, leaving a `with writer:` block through an exception, or just
dropping the writer all end the stream normally and **commit what was sent so far**. To give up on
an upload, send a message without data (`writer.write_metadata(b"abort")`); the server refuses it
and commits nothing. `upload()` below does this when its source fails.

## Clients

### pyarrow

[`examples/flight_upload.py`](../../examples/flight_upload.py) appends a Parquet file from the
command line, or any stream of record batches from a program:

```python
import pyarrow.flight as flight
from flight_upload import upload

with flight.connect("grpc://flight-rust.catalyst:8816") as client:
    upload(client, api_key, "sales.raw.orders", table.to_reader())
# {"rows": 50000, "files": 1, "snapshot_id": 123}
```

### From another database with ADBC

An ADBC cursor hands its result over as Arrow batches, so it can be streamed into an upload without
holding it all in memory:

```python
import adbc_driver_postgresql.dbapi as source   # or sqlite, snowflake, ...

with source.connect(uri) as conn, conn.cursor() as cur:
    cur.execute("SELECT id, customer, total FROM orders")
    upload(client, api_key, "sales.raw.orders", cur.fetch_record_batch())
```

The query must return exactly the table's columns and types; cast in the SQL where they differ.

**ADBC cannot write to Catalyst directly.** Its Flight driver (`adbc_driver_flightsql`, including
`adbc_ingest`) speaks Flight SQL, which `flight-rust` does not implement: `adbc_ingest` is refused
as an invalid descriptor, and queries through the driver fail too.

### Agents

1. Use a service account with contributor access to `ingestion` and `catalog` only.
2. Read the target's columns first (`GET /v1/catalyst/namespaces/{ns}/tables/{table}`) and shape the
   data to match. Uploads never create or alter a table.
3. Send one upload per logical batch, not one per row: each is a commit.
4. On `FAILED_PRECONDITION`, read `schema_diff=` in the message, fix the data and retry. On
   `ABORTED`, retry as is. On `UNKNOWN`, or if the connection drops after the last batch was sent,
   check the table's snapshots before retrying, or the rows may be loaded twice.
5. Confirm with the returned `rows` and `snapshot_id`.

There is no MCP tool for loading an Arrow table yet; it is a roadmap idea.

## Who may upload

Contributor access to both the `ingestion` and the `catalog` module. It is checked before data is
accepted, and again by the REST catalog at commit time, with the caller's own credential. The
server's catalog identity is used only to load the table and write files. Tables that Shield denies
to the caller look absent. A table with a row policy for the caller is refused.

## Schema

The upload must have exactly the table's columns, by name, in any order. Only lossless differences
are converted (large strings, smaller integers, second or millisecond timestamps). Nanosecond
timestamps, dictionary, view and unsigned types, and compressed batches are refused. Uploads never
change a table: alter it through the REST API first.

A mismatch is `FAILED_PRECONDITION` with the same `new_columns`, `missing_columns` and
`retyped_columns` as the REST API's 422, as JSON in the status details and after `schema_diff=` in
the message (pyarrow does not expose the details).

## Errors

| Status | Meaning |
|---|---|
| `ABORTED` | Other writers kept winning, or the table changed shape meanwhile. Nothing committed; retry. |
| `RESOURCE_EXHAUSTED` | A limit below, the rate limit, or no free upload slot. |
| `DEADLINE_EXCEEDED` | The client stalled. Nothing committed. |
| `UNKNOWN` | The catalog never confirmed the commit, which **may have been applied**. Look for a snapshot whose summary has the `catalyst.flight-put-id` named in the message before retrying. |

Files of a failed upload are deleted. They are kept after `UNKNOWN`, and a pod that dies mid-upload
leaves its files behind; neither is part of the table.

## Settings

| Variable | Default | Limits |
|---|---|---|
| `FLIGHT_PUT_MAX_MB` | 2048 | decoded data per upload |
| `FLIGHT_PUT_PARTITIONED_MAX_MB` | 256 | the same for partitioned tables, whose open files all sit in memory |
| `FLIGHT_PUT_MAX_PARTITIONS` | 100 | partitions per upload |
| `FLIGHT_PUT_MAX_ROWS` | 50000000 | rows per upload |
| `FLIGHT_PUT_MAX_CONCURRENT` | 2 | uploads at once, per pod |
| `FLIGHT_PUT_IDLE_TIMEOUT_SECONDS` | 60 | wait for the next message |
| `FLIGHT_PUT_TARGET_FILE_MB` | 128 | data file size |

One message may be up to `FLIGHT_MAX_MESSAGE_SIZE` (64 MB); send large tables in chunks. Each
upload counts against the caller's query rate limit.

## After the commit

`ingestion.completed` (`source_type: "flight"`) is published to `events:ingestion` as the caller,
best effort. The commit goes through the API, which drops its cached copy of the table, so REST
readers see the data at once. SQL through `flight-rust` sees it within
`FLIGHT_TABLE_REFRESH_SECONDS` (10). Outcomes are counted in `flight_puts_total`.

**Freshness.** If the API's cache invalidation is lost, for example between API replicas, a reader
can see the previous version until the cached copy expires. The contract is at most 60 seconds.

## Speed compared with the REST API

Measured on 2026-12-30 with `scripts/bench-lake/flight_put_bench.py` (CAT-166): the deployed
`flight-rust` release binary against `POST /ingest/{ns}/{table}/parquet`, each limited to 2 CPUs, on
one machine with a local MinIO. Medians of 5 runs, from an Arrow table in memory to the commit; the
REST time includes writing the Parquet file.

| Data | Arrow size | DoPut | REST | DoPut is |
|---|---|---|---|---|
| TPC-H lineitem, 3.0 M rows, 16 columns | 518 MB | 1.77 s | 2.84 s | 1.6x faster |
| Wide table, 250 k rows, 100 columns | 226 MB | 0.83 s | 1.06 s | 1.3x faster |

**The spec's target of 5x is not met.** Counting only the request, without the client's Parquet
writing, REST was slightly faster on both. Memory differs more: over the 10 uploads each, the
Flight server peaked at 582 MB and the API at 1,141 MB.

Choose DoPut when data is already in Arrow, is streamed, or is too large for the REST upload limit
(512 MB per file). Data travels uncompressed, about 5 to 7 times the size of the Parquet file here,
so over a slow network the REST route is likely to win. The test had no network between client and
server, and stand-ins for sign-in and Shield; the live cluster was not measured.
