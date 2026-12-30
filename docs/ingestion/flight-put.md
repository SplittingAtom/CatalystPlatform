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

**Finish the stream only when all data was sent.** A closed stream means "commit this". A client
that is killed, cancelled or timed out commits nothing, but `with writer:` in pyarrow closes the
stream normally even when your code raises, which commits what was sent so far. Prepare the data
before opening the writer.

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
