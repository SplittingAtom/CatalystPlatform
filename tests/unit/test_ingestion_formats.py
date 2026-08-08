"""Unified format detection + readers (CAT-160, spec §2.2)."""

import gzip
import io

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from core.ingestion_formats import (
    detect_format,
    read_stream_auto,
)
from core.ingestion_uploads import UploadTooLargeError


def _xlsx_bytes() -> bytes:
    import polars as pl

    buf = io.BytesIO()
    pl.DataFrame({"id": [1, 2], "v": ["a", "b"]}).write_excel(buf)
    return buf.getvalue()


class TestDetection:
    def test_parquet_magic_beats_csv_extension(self):
        src = pa.table({"id": [1]})
        buf = io.BytesIO()
        pq.write_table(src, buf)
        fmt, compressed = detect_format("mislabeled.csv", buf.getvalue()[:64])
        assert fmt == "parquet"
        assert compressed is False

    def test_gzip_magic_with_inner_extension(self):
        payload = gzip.compress(b"id,v\n1,a\n")
        fmt, compressed = detect_format("data.csv.gz", payload[:64])
        assert fmt == "csv"
        assert compressed is True

    def test_gzip_wrong_extension_sniffs_inner(self):
        payload = gzip.compress(b"id,v\n1,a\n")
        fmt, compressed = detect_format("data.bin", payload[:64])
        assert fmt == "csv"
        assert compressed is True

    def test_xlsx_zip_magic(self):
        fmt, compressed = detect_format("report.xlsx", _xlsx_bytes()[:64])
        assert fmt == "excel"

    def test_ndjson_brace(self):
        fmt, _ = detect_format("data.txt", b'{"a": 1}\n')
        assert fmt == "json"

    def test_csv_fallback(self):
        fmt, _ = detect_format("data.csv", b"id,v\n1,a\n")
        assert fmt == "csv"


class TestReadStreamAuto:
    def test_gz_csv_round_trips_batched(self):
        rows = "\n".join(f"{i},v{i}" for i in range(2000))
        payload = gzip.compress(f"id,v\n{rows}\n".encode())
        t = read_stream_auto(io.BytesIO(payload), "data.csv.gz")
        assert t.num_rows == 2000

    def test_gz_ndjson(self):
        payload = gzip.compress(b'{"id": 1}\n{"id": 2}\n')
        t = read_stream_auto(io.BytesIO(payload), "x.ndjson.gz")
        assert t.num_rows == 2

    def test_wrong_extension_parquet(self):
        src = pa.table({"id": [1, 2, 3]})
        buf = io.BytesIO()
        pq.write_table(src, buf)
        t = read_stream_auto(io.BytesIO(buf.getvalue()), "actually.csv")
        assert t.num_rows == 3

    def test_excel_default_sheet(self):
        t = read_stream_auto(io.BytesIO(_xlsx_bytes()), "r.xlsx")
        assert t.num_rows == 2
        assert set(t.column_names) == {"id", "v"}

    def test_excel_sheet_selection(self):
        import polars as pl
        import xlsxwriter

        buf = io.BytesIO()
        wb = xlsxwriter.Workbook(buf, {"in_memory": True})
        pl.DataFrame({"a": [1]}).write_excel(wb, worksheet="first")
        pl.DataFrame({"b": [2, 3]}).write_excel(wb, worksheet="second")
        wb.close()
        t = read_stream_auto(io.BytesIO(buf.getvalue()), "r.xlsx", sheet_name="second")
        assert t.column_names == ["b"]
        assert t.num_rows == 2

    def test_excel_over_cap_rejected(self):
        big = io.BytesIO(_xlsx_bytes())
        with pytest.raises(UploadTooLargeError):
            read_stream_auto(big, "r.xlsx", non_streamable_max_bytes=10)

    def test_json_array_whole_doc_decode(self):
        t = read_stream_auto(io.BytesIO(b'[{"a": 1}, {"a": 2}]'), "doc.json")
        assert t.num_rows == 2

    def test_json_array_over_cap_rejected(self):
        with pytest.raises(UploadTooLargeError):
            read_stream_auto(
                io.BytesIO(b'[{"a": 1}, {"a": 2}]'), "doc.json",
                non_streamable_max_bytes=5,
            )


class TestSharedDispatchSites:
    def test_scheduler_reader_uses_shared_path_for_xlsx(self, tmp_path):
        from core.scheduler.executors import _read_single_file

        f = tmp_path / "wb.xlsx"
        f.write_bytes(_xlsx_bytes())
        df = _read_single_file(str(f))
        assert df.height == 2

    def test_scheduler_reader_gz_csv(self, tmp_path):
        f = tmp_path / "d.csv.gz"
        f.write_bytes(gzip.compress(b"id,at\n1,2026-08-01T00:00:00\n"))
        df = _read = __import__("core.scheduler.executors", fromlist=["_read_single_file"])._read_single_file(str(f))
        assert df.height == 1
        import polars as pl
        assert isinstance(df.schema["at"], pl.Datetime)


class TestGzOnSpool:
    def test_gz_from_spooled_tempfile(self):
        """GzipFile must open read-mode explicitly: SpooledTemporaryFile's
        w+b mode otherwise flips it to write mode and rewind() breaks
        (found live at Gate 2)."""
        import tempfile

        spool = tempfile.SpooledTemporaryFile(max_size=1024)
        spool.write(gzip.compress(b"id,v\n1,a\n2,b\n"))
        spool.seek(0)
        t = read_stream_auto(spool, "data.csv.gz")
        assert t.num_rows == 2
