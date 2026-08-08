"""Bounded-memory upload handling for ingest endpoints (spec §2.1, D5).

Uploads are never held whole in RAM: bytes stream in chunks into a
SpooledTemporaryFile (spilling to disk past ~64 MB) with a hard size stop,
then decode in batches. Batches concatenate zero-copy into one Arrow table
so every request still commits exactly one Iceberg snapshot.
"""

from __future__ import annotations

import io
import tempfile
from typing import Any, Optional

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.json as pajson
import pyarrow.parquet as papq

# Chunk size for streaming copies from the wire into the spool.
READ_CHUNK_BYTES = 1024 * 1024
# Spool keeps files below this threshold in memory, larger spill to disk.
SPOOL_THRESHOLD_BYTES = 64 * 1024 * 1024
# Whole-file decode is inherent to some formats (Excel, single-document
# JSON); they get this hardcoded cap instead of the streaming limit (D5).
NON_STREAMABLE_MAX_MB = 64
# Default chunk size for line-based (NDJSON) batched parsing.
NDJSON_BATCH_BYTES = 32 * 1024 * 1024


class UploadTooLargeError(Exception):
    """Upload exceeds the configured size limit — maps to HTTP 413."""

    def __init__(self, limit_bytes: int, detail: str = ""):
        self.limit_mb = limit_bytes // (1024 * 1024)
        message = (
            f"Upload exceeds the {self.limit_mb} MB limit"
            f"{f' ({detail})' if detail else ''}"
        )
        super().__init__(message)


def check_content_length(content_length: Optional[str], max_bytes: int) -> None:
    """Early 413 from the request's Content-Length header when present.

    The header covers the whole request body (multipart framing included),
    so anything over limit + 1 MB slack cannot contain a within-limit file.
    Absent or malformed headers pass — the streaming hard-stop still guards.
    """
    if not content_length:
        return
    try:
        length = int(content_length)
    except (TypeError, ValueError):
        return
    if length > max_bytes + 1024 * 1024:
        raise UploadTooLargeError(max_bytes, "declared Content-Length")


async def spool_upload(upload: Any, max_bytes: int) -> tempfile.SpooledTemporaryFile:
    """Stream an UploadFile into a spool, hard-stopping past max_bytes.

    Returns the spool rewound to offset 0. The caller owns closing it.
    """
    spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_THRESHOLD_BYTES)
    total = 0
    try:
        while True:
            chunk = await upload.read(READ_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise UploadTooLargeError(max_bytes, "streaming hard-stop")
            spool.write(chunk)
    except Exception:
        spool.close()
        raise
    spool.seek(0)
    return spool


def _read_csv_batched(
    spool: Any,
    delimiter: str,
    block_bytes: Optional[int] = None,
    invalid_row_handler: Optional[Any] = None,
) -> pa.Table:
    read_options = (
        pacsv.ReadOptions(block_size=block_bytes) if block_bytes else None
    )
    reader = pacsv.open_csv(
        spool,
        read_options=read_options,
        parse_options=pacsv.ParseOptions(
            delimiter=delimiter, invalid_row_handler=invalid_row_handler
        ),
    )
    batches = [b for b in reader]
    return pa.Table.from_batches(batches)


def _read_parquet_batched(spool: Any) -> pa.Table:
    pf = papq.ParquetFile(spool)
    batches = list(pf.iter_batches())
    if not batches:
        return pf.schema_arrow.empty_table()
    return pa.Table.from_batches(batches)


def _read_ndjson_chunked(spool: Any, batch_bytes: int) -> pa.Table:
    """Chunked line reads -> pa.json.read_json per chunk -> zero-copy concat."""
    tables: list[pa.Table] = []
    leftover = b""
    while True:
        block = spool.read(batch_bytes)
        if not block:
            break
        block = leftover + block
        # cut at the last complete line; carry the remainder forward
        cut = block.rfind(b"\n")
        if cut < 0:
            leftover = block
            continue
        chunk, leftover = block[: cut + 1], block[cut + 1 :]
        if chunk.strip():
            tables.append(pajson.read_json(io.BytesIO(chunk)))
    if leftover.strip():
        tables.append(pajson.read_json(io.BytesIO(leftover)))
    if not tables:
        raise ValueError("Empty NDJSON upload")
    if len(tables) == 1:
        return tables[0]
    return pa.concat_tables(tables, promote_options="default")


def _read_arrow_ipc_spool(spool: Any) -> pa.Table:
    try:
        return pa.ipc.open_file(spool).read_all()
    except pa.ArrowInvalid:
        spool.seek(0)
        return pa.ipc.open_stream(spool).read_all()


def read_spooled_table(
    spool: Any,
    fmt: str,
    *,
    delimiter: str = ",",
    batch_bytes: int = NDJSON_BATCH_BYTES,
    csv_block_bytes: Optional[int] = None,
    invalid_row_handler: Optional[Any] = None,
) -> pa.Table:
    """Decode a spooled upload into an Arrow table via batched readers.

    Supported fmt values: csv, parquet, json/ndjson/jsonl (line-delimited),
    arrow/feather.
    """
    spool.seek(0)
    if fmt == "csv":
        return _read_csv_batched(
            spool, delimiter, csv_block_bytes, invalid_row_handler
        )
    if fmt == "parquet":
        return _read_parquet_batched(spool)
    if fmt in ("json", "ndjson", "jsonl"):
        return _read_ndjson_chunked(spool, batch_bytes)
    if fmt in ("arrow", "feather"):
        return _read_arrow_ipc_spool(spool)
    raise ValueError(f"Unsupported upload format: {fmt}")
