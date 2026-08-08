"""Upload size limits + spooled, batched decode (CAT-159, spec §2.1, D5)."""

import asyncio
import io

import pyarrow as pa
import pyarrow.csv as pacsv
import pytest

from core.ingestion_uploads import (
    NON_STREAMABLE_MAX_MB,
    UploadTooLargeError,
    check_content_length,
    read_spooled_table,
    spool_upload,
)


class FakeUpload:
    """Minimal async UploadFile stand-in."""

    def __init__(self, payload: bytes, chunk: int = 1 << 16):
        self._buf = io.BytesIO(payload)
        self._chunk = chunk

    async def read(self, size: int = -1) -> bytes:
        return self._buf.read(self._chunk if size == -1 else size)


def _run(coro):
    return asyncio.run(coro)


class TestContentLengthGuard:
    def test_over_limit_raises_with_limit_in_message(self):
        with pytest.raises(UploadTooLargeError) as excinfo:
            check_content_length(str(600 * 1024 * 1024), max_bytes=512 * 1024 * 1024)
        assert "512" in str(excinfo.value)

    def test_under_limit_passes(self):
        check_content_length(str(1024), max_bytes=512 * 1024 * 1024)

    def test_absent_or_junk_header_passes(self):
        check_content_length(None, max_bytes=100)
        check_content_length("not-a-number", max_bytes=100)


class TestSpoolHardStop:
    def test_streaming_over_limit_hard_stops(self):
        payload = b"x" * (2 * 1024 * 1024)
        with pytest.raises(UploadTooLargeError) as excinfo:
            _run(spool_upload(FakeUpload(payload), max_bytes=1024 * 1024))
        assert "1" in str(excinfo.value)  # limit quoted (MB)

    def test_under_limit_round_trips(self):
        payload = b"id,v\n1,a\n2,b\n"
        spool = _run(spool_upload(FakeUpload(payload), max_bytes=1024))
        assert spool.read() == payload


class TestSpooledDecode:
    def _spool(self, payload: bytes):
        return _run(spool_upload(FakeUpload(payload), max_bytes=1 << 30))

    def test_csv_batched_equals_whole_file(self):
        rows = "\n".join(f"{i},v{i}" for i in range(5000))
        payload = f"id,v\n{rows}\n".encode()
        spool = self._spool(payload)
        batched = read_spooled_table(spool, "csv")
        whole = pacsv.read_csv(io.BytesIO(payload))
        assert batched.num_rows == whole.num_rows == 5000
        assert batched.to_pydict() == whole.to_pydict()

    def test_csv_delimiter(self):
        spool = self._spool(b"id|v\n1|a\n")
        t = read_spooled_table(spool, "csv", delimiter="|")
        assert t.column_names == ["id", "v"]

    def test_parquet_batched(self):
        buf = io.BytesIO()
        src = pa.table({"id": list(range(1000)), "v": ["x"] * 1000})
        import pyarrow.parquet as pq

        pq.write_table(buf, src) if False else pq.write_table(src, buf)
        spool = self._spool(buf.getvalue())
        t = read_spooled_table(spool, "parquet")
        assert t.num_rows == 1000
        assert t.to_pydict() == src.to_pydict()

    def test_ndjson_chunked(self):
        payload = b"\n".join(b'{"id": %d}' % i for i in range(3000)) + b"\n"
        spool = self._spool(payload)
        t = read_spooled_table(spool, "json", batch_bytes=16 * 1024)
        assert t.num_rows == 3000
        assert sorted(t.column("id").to_pylist()) == list(range(3000))

    def test_arrow_ipc(self):
        src = pa.table({"id": [1, 2, 3]})
        sink = io.BytesIO()
        with pa.ipc.new_file(sink, src.schema) as w:
            w.write_table(src)
        spool = self._spool(sink.getvalue())
        t = read_spooled_table(spool, "arrow")
        assert t.num_rows == 3

    def test_unknown_format_raises(self):
        spool = self._spool(b"data")
        with pytest.raises(ValueError):
            read_spooled_table(spool, "xml")


class TestSingleSnapshotPerRequest:
    def test_multibatch_csv_write_is_one_snapshot(self, tmp_path):
        from unittest.mock import patch

        from pyiceberg.catalog.sql import SqlCatalog

        from core.ingestion import write_dataframe

        cat = SqlCatalog(
            "test",
            uri=f"sqlite:///{tmp_path}/cat.db",
            warehouse=f"file://{tmp_path}/wh",
        )
        cat.create_namespace(("l", "d"))

        rows = "\n".join(f"{i},v{i}" for i in range(50_000))
        payload = f"id,v\n{rows}\n".encode()
        spool = _run(spool_upload(FakeUpload(payload), max_bytes=1 << 30))
        df = read_spooled_table(spool, "csv", csv_block_bytes=64 * 1024)
        assert df.column("id").num_chunks > 1  # genuinely multi-batch

        cat.create_table(("l", "d", "snap"), schema=df.schema)

        class Stub:
            def get_table(self, ident):
                return cat.load_table(ident)

            def invalidate_table_cache(self, ident=None):
                pass

        with patch("core.ingestion.publish_ingestion_event"):
            write_dataframe(Stub(), "l.d.snap", df, "append", source_type="t")

        table = cat.load_table(("l", "d", "snap"))
        assert len(list(table.snapshots())) == 1
        assert table.scan().to_arrow().num_rows == 50_000
