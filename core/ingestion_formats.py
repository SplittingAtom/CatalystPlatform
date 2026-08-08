"""Unified ingest format detection + readers (spec §2.2).

One dispatch path for every ingest site (HTTP single/bulk/merge, server
files, scheduler) — replaces three duplicated extension chains. Detection
sniffs magic bytes first (the right reader wins on a wrong extension) with
the filename extension as the tie-break for text formats. Gzip wraps the
streaming readers; Excel decodes whole-file under the 64 MB non-streamable
cap (D5). Avro/ORC are explicitly deferred.
"""

from __future__ import annotations

import gzip
import io
from typing import Any, Optional

import pyarrow as pa

from core.ingestion_uploads import (
    NON_STREAMABLE_MAX_MB,
    UploadTooLargeError,
    read_spooled_table,
)

_MAGIC_PARQUET = b"PAR1"
_MAGIC_GZIP = b"\x1f\x8b"
_MAGIC_ZIP = b"PK\x03\x04"
_MAGIC_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MAGIC_ARROW = b"ARROW1"

_TEXT_EXTENSION_FORMATS = {
    "csv": "csv",
    "tsv": "csv",
    "json": "json",
    "ndjson": "json",
    "jsonl": "json",
}
_EXTENSION_FORMATS = {
    **_TEXT_EXTENSION_FORMATS,
    "parquet": "parquet",
    "arrow": "arrow",
    "feather": "arrow",
    "xlsx": "excel",
    "xls": "excel",
}


def _extension_of(filename: Optional[str]) -> tuple[Optional[str], bool]:
    """(inner extension, gz_suffix) from a filename; None when unknown."""
    if not filename:
        return None, False
    name = filename.lower()
    gz = name.endswith(".gz")
    if gz:
        name = name[:-3]
    ext = name.rsplit(".", 1)[-1] if "." in name else None
    return ext, gz


def _sniff_text(sample: bytes) -> str:
    """csv vs line-delimited json from a decompressed head sample."""
    stripped = sample.lstrip()
    if stripped.startswith(b"{"):
        return "json"
    if stripped.startswith(b"["):
        return "json_array"
    return "csv"


def detect_format(filename: Optional[str], sample: bytes) -> tuple[str, bool]:
    """Detect (format, is_gzipped) from magic bytes, extension as tie-break.

    Formats: csv, json (line-delimited), json_array (unsupported, caller
    raises with guidance), parquet, arrow, excel.
    """
    if sample.startswith(_MAGIC_PARQUET):
        return "parquet", False
    if sample.startswith(_MAGIC_ARROW):
        return "arrow", False
    if sample.startswith(_MAGIC_ZIP) or sample.startswith(_MAGIC_OLE2):
        return "excel", False
    if sample.startswith(_MAGIC_GZIP):
        ext, _ = _extension_of(filename)
        inner = _TEXT_EXTENSION_FORMATS.get(ext or "")
        if inner:
            return inner, True
        # no usable extension hint — sniff the decompressed head
        try:
            head = gzip.decompress(sample) if len(sample) < 4096 else b""
        except Exception:
            head = b""
        if not head:
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(sample)) as gf:
                    head = gf.read(256)
            except Exception:
                head = b""
        return _sniff_text(head), True

    ext, _ = _extension_of(filename)
    if ext in _EXTENSION_FORMATS:
        fmt = _EXTENSION_FORMATS[ext]
        # text extensions defer to content when it clearly disagrees
        if fmt == "csv" and sample.lstrip().startswith((b"{", b"[")):
            return _sniff_text(sample), False
        if fmt == "json" and sample.lstrip().startswith(b"["):
            return "json_array", False
        return fmt, False

    sniffed = _sniff_text(sample)
    if sniffed == "csv" and ext is not None:
        # a recognized-but-unsupported extension with no content signal is
        # an unsupported format, not a CSV — never silently mis-ingest .txt
        return "unknown", False
    return sniffed, False


def _read_json_array(stream: Any, non_streamable_max_bytes: int) -> pa.Table:
    """Single-document JSON array of records, capped per D5."""
    import json as _json

    payload = stream.read(non_streamable_max_bytes + 1)
    if len(payload) > non_streamable_max_bytes:
        raise UploadTooLargeError(
            non_streamable_max_bytes,
            "single-document JSON decodes whole-file",
        )
    records = _json.loads(payload)
    if not isinstance(records, list) or (
        records and not isinstance(records[0], dict)
    ):
        raise ValueError(
            "Single-document JSON must be an array of objects — or use "
            "NDJSON (one JSON object per line)"
        )
    if not records:
        raise ValueError("Empty JSON array upload")
    return pa.Table.from_pylist(records)


def _read_excel(
    stream: Any,
    sheet_name: Optional[str],
    non_streamable_max_bytes: int,
) -> pa.Table:
    """Whole-file Excel decode via fastexcel (Calamine), capped per D5."""
    import fastexcel

    payload = stream.read(non_streamable_max_bytes + 1)
    if len(payload) > non_streamable_max_bytes:
        raise UploadTooLargeError(
            non_streamable_max_bytes,
            "Excel decodes whole-file; the non-streamable cap applies",
        )
    reader = fastexcel.read_excel(payload)
    sheet = reader.load_sheet(sheet_name if sheet_name is not None else 0)
    data = sheet.to_arrow()
    if isinstance(data, pa.Table):
        return data
    return pa.Table.from_batches([data])


def read_stream_auto(
    stream: Any,
    filename: Optional[str],
    *,
    delimiter: str = ",",
    sheet_name: Optional[str] = None,
    non_streamable_max_bytes: int = NON_STREAMABLE_MAX_MB * 1024 * 1024,
    invalid_row_handler: Optional[Any] = None,
) -> pa.Table:
    """Detect and decode a binary stream (spool or file handle) to Arrow.

    The single dispatch path for every ingest site. Gzip composes with the
    batched readers (the decompressing stream feeds them directly).
    """
    sample = stream.read(64)
    stream.seek(0)
    fmt, compressed = detect_format(filename, sample)

    if fmt == "unknown":
        raise ValueError(f"Unsupported file format: {filename}")
    if fmt == "json_array":
        # Whole-document decode is inherent — the non-streamable cap is the
        # protection (D5). Preserves the pre-existing scheduler capability
        # of ingesting a single JSON array of records.
        return _read_json_array(stream, non_streamable_max_bytes)
    if fmt == "excel":
        return _read_excel(stream, sheet_name, non_streamable_max_bytes)

    if compressed:
        decompressed = gzip.GzipFile(fileobj=stream, mode="rb")
        return read_spooled_table(
            _SeeklessWrapper(decompressed), fmt, delimiter=delimiter,
            invalid_row_handler=invalid_row_handler,
        )
    return read_spooled_table(
        stream, fmt, delimiter=delimiter,
        invalid_row_handler=invalid_row_handler,
    )


class _SeeklessWrapper:
    """Give gzip streams the seek(0) the spooled readers expect.

    A GzipFile only rewinds to the start; read_spooled_table only ever
    seeks to 0 before reading, which GzipFile.rewind() provides.
    """

    def __init__(self, inner: Any):
        self._inner = inner

    def seek(self, pos: int, whence: int = 0) -> int:
        if pos == 0 and whence == 0:
            self._inner.rewind()
            return 0
        raise io.UnsupportedOperation("gzip streams only support seek(0)")

    def read(self, size: int = -1) -> bytes:
        return self._inner.read(size)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
