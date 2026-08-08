"""Dead-letter rejects (CAT-161, spec §2.3, D6/D7)."""

import io
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest

from core.ingestion import write_dataframe
from core.ingestion_rejects import (
    RejectCapExceeded,
    RejectCollector,
    build_rejects_table,
    make_invalid_row_handler,
    rejects_identifier,
)


class TestCollector:
    def test_cap_overflow_raises_with_sample(self):
        c = RejectCollector(max_rows=3)
        for i in range(3):
            c.add(f"reason-{i % 2}", "raw", f"line {i}")
        with pytest.raises(RejectCapExceeded) as excinfo:
            c.add("reason-x", "raw", "line 3")
        assert excinfo.value.cap == 3
        assert excinfo.value.count == 4
        assert "reason-0" in excinfo.value.reasons_sample

    def test_raw_record_truncated_to_64kb(self):
        c = RejectCollector(max_rows=10)
        c.add("r", "x" * (70 * 1024), "line 1")
        assert len(c.raw_records[0]) == 64 * 1024

    def test_masked_build_nulls_raw(self):
        c = RejectCollector(max_rows=10, source_file="f.csv")
        c.add("bad", "raw-text", "line 5")
        t = build_rejects_table(
            c, source_type="csv", job_id=None, mask_raw_record=True
        )
        assert t.column("raw_record").to_pylist() == [None]
        assert t.column("reject_reason").to_pylist() == ["bad"]
        assert t.column("row_locator").to_pylist() == ["line 5"]


class TestCsvParseRejects:
    def test_invalid_rows_captured_good_rows_kept(self):
        import pyarrow.csv as pacsv

        from core.ingestion_uploads import read_spooled_table

        payload = b"id,v\n1,a\n2,b,EXTRA,COLS\n3,c\n"
        collector = RejectCollector(max_rows=10, source_file="x.csv")
        t = read_spooled_table(
            io.BytesIO(payload), "csv",
            invalid_row_handler=make_invalid_row_handler(collector),
        )
        assert t.num_rows == 2
        assert collector.count == 1
        assert "line" in collector.locators[0]
        assert "2,b,EXTRA,COLS" in collector.raw_records[0]

    def test_via_read_stream_auto(self):
        from core.ingestion_formats import read_stream_auto

        payload = b"id,v\n1,a\nbroken,row,here\n"
        collector = RejectCollector(max_rows=10)
        t = read_stream_auto(
            io.BytesIO(payload), "x.csv",
            invalid_row_handler=make_invalid_row_handler(collector),
        )
        assert t.num_rows == 1
        assert collector.count == 1


def _sql_stub(tmp_path, with_identifier=True):
    from pyiceberg.catalog.sql import SqlCatalog

    cat = SqlCatalog(
        "test",
        uri=f"sqlite:///{tmp_path}/cat.db",
        warehouse=f"file://{tmp_path}/wh",
    )
    cat.create_namespace(("lake", "demo"))
    schema = pa.schema([
        pa.field("id", pa.int64(), nullable=False),
        pa.field("v", pa.string()),
    ])
    tbl = cat.create_table(("lake", "demo", "t"), schema=schema)
    if with_identifier:
        with tbl.update_schema() as upd:
            upd.set_identifier_fields("id")

    class Stub:
        def get_table(self, ident):
            return cat.load_table(ident)

        def create_table_from_arrow(self, ns, name, schema, **kw):
            parts = tuple(ns.split(".")) + (name,)
            cat.create_table(parts, schema=schema)
            return f"{ns}.{name}"

        def invalidate_table_cache(self, ident=None):
            pass

    stub = Stub()
    stub._cat = cat
    return stub


class TestNullKeyRejectCapture:
    @patch("core.ingestion_rejects.table_has_masking_policy", return_value=False)
    @patch("core.ingestion.publish_ingestion_event")
    def test_null_keys_rejected_good_rows_committed(self, _, __, tmp_path):
        stub = _sql_stub(tmp_path)
        df = pa.table({"id": [1, None, 2], "v": ["a", "bad", "b"]})
        collector = RejectCollector(max_rows=10, source_file="f.json")

        result = write_dataframe(
            stub, "lake.demo.t", df, "upsert",
            source_type="json", rejects=collector,
        )
        assert result.rows == 2
        assert result.rejected_rows == 1
        assert result.rejects_persist_failed is False

        main = stub.get_table("lake.demo.t").scan().to_arrow()
        assert main.num_rows == 2

        rej = stub.get_table(rejects_identifier("lake.demo.t")).scan().to_arrow()
        assert rej.num_rows == 1
        row = rej.to_pylist()[0]
        assert "NULL" in row["reject_reason"]
        assert row["raw_record"] is not None and "bad" in row["raw_record"]
        assert row["source_file"] == "f.json"

    @patch("core.ingestion.publish_ingestion_event")
    def test_without_collector_null_keys_still_422(self, _, tmp_path):
        from core.ingestion import UpsertKeyError

        stub = _sql_stub(tmp_path)
        df = pa.table({"id": [1, None], "v": ["a", "b"]})
        with pytest.raises(UpsertKeyError):
            write_dataframe(stub, "lake.demo.t", df, "upsert", source_type="t")

    @patch("core.ingestion_rejects.table_has_masking_policy", return_value=True)
    @patch("core.ingestion.publish_ingestion_event")
    def test_shield_masked_parent_metadata_only(self, _, __, tmp_path):
        stub = _sql_stub(tmp_path)
        df = pa.table({"id": [1, None], "v": ["a", "secret"]})
        collector = RejectCollector(max_rows=10)
        result = write_dataframe(
            stub, "lake.demo.t", df, "upsert",
            source_type="json", rejects=collector,
        )
        assert result.rejected_rows == 1
        rej = stub.get_table(rejects_identifier("lake.demo.t")).scan().to_arrow()
        row = rej.to_pylist()[0]
        assert row["raw_record"] is None  # D6: metadata-only
        assert row["reject_reason"]  # accounting kept
        assert row["row_locator"]

    @patch("core.ingestion_rejects.table_has_masking_policy", return_value=False)
    @patch("core.ingestion.publish_ingestion_event")
    def test_rejects_persist_failure_downgrades_to_warning(
        self, mock_pub, __, tmp_path
    ):
        stub = _sql_stub(tmp_path)
        df = pa.table({"id": [1, None], "v": ["a", "b"]})
        collector = RejectCollector(max_rows=10)
        with patch(
            "core.ingestion_rejects.persist_rejects",
            side_effect=RuntimeError("rejects table broken"),
        ):
            result = write_dataframe(
                stub, "lake.demo.t", df, "upsert",
                source_type="json", rejects=collector,
            )
        # main table committed; request did NOT fail
        assert result.rows == 1
        assert result.rejected_rows == 1
        assert result.rejects_persist_failed is True
        main = stub.get_table("lake.demo.t").scan().to_arrow()
        assert main.num_rows == 1
        # ingestion.rejected event carries the flag
        rejected_calls = [
            c for c in mock_pub.call_args_list if "rejected" in c.args[0]
        ]
        assert rejected_calls
        assert rejected_calls[0].kwargs["rejects_persist_failed"] is True

    @patch("core.ingestion_rejects.table_has_masking_policy", return_value=False)
    @patch("core.ingestion.publish_ingestion_event")
    def test_rejected_event_fires_with_counts(self, mock_pub, __, tmp_path):
        stub = _sql_stub(tmp_path)
        df = pa.table({"id": [1, None], "v": ["a", "b"]})
        collector = RejectCollector(max_rows=10)
        write_dataframe(
            stub, "lake.demo.t", df, "upsert",
            source_type="json", rejects=collector,
        )
        rejected_calls = [
            c for c in mock_pub.call_args_list if "rejected" in c.args[0]
        ]
        assert len(rejected_calls) == 1
        assert rejected_calls[0].kwargs["rejected_rows"] == 1

    @patch("core.ingestion.publish_ingestion_event")
    def test_cap_overflow_aborts_pre_commit(self, _, tmp_path):
        stub = _sql_stub(tmp_path)
        df = pa.table({
            "id": [None, None, None, 1],
            "v": ["a", "b", "c", "good"],
        })
        collector = RejectCollector(max_rows=2)
        with pytest.raises(RejectCapExceeded):
            write_dataframe(
                stub, "lake.demo.t", df, "upsert",
                source_type="json", rejects=collector,
            )
        # nothing landed in either table
        assert stub.get_table("lake.demo.t").scan().to_arrow().num_rows == 0
        with pytest.raises(Exception):
            stub.get_table(rejects_identifier("lake.demo.t"))

    @patch("core.ingestion_rejects.table_has_masking_policy", return_value=False)
    @patch("core.ingestion.publish_ingestion_event")
    def test_all_rows_rejected_still_persists_rejects(self, _, __, tmp_path):
        stub = _sql_stub(tmp_path)
        df = pa.table({"id": pa.array([None, None], type=pa.int64()), "v": ["a", "b"]})
        collector = RejectCollector(max_rows=10)
        result = write_dataframe(
            stub, "lake.demo.t", df, "upsert",
            source_type="json", rejects=collector,
        )
        assert result.rows == 0
        assert result.rejected_rows == 2
        rej = stub.get_table(rejects_identifier("lake.demo.t")).scan().to_arrow()
        assert rej.num_rows == 2


class TestMaskingPolicyLookup:
    def test_matching_mask_policy(self):
        from core import ingestion_rejects as ir

        ir.reset_policy_cache()
        policy = MagicMock(
            is_enabled=True, policy_type="mask",
            catalog_pattern="*", namespace_pattern="*", table_pattern="cust*",
            masking_columns=["email"],
        )
        client = MagicMock()
        client.list_policies.return_value = [policy]
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch("core.data_policies.client.get_shield_client", return_value=client):
            assert ir.table_has_masking_policy("c.n.customers") is True
            assert ir.table_has_masking_policy("c.n.orders") is False

    def test_shield_down_fails_closed(self):
        from core import ingestion_rejects as ir

        ir.reset_policy_cache()
        with patch("config.settings.is_feature_enabled", return_value=True), \
             patch(
                 "core.data_policies.client.get_shield_client",
                 side_effect=RuntimeError("down"),
             ):
            assert ir.table_has_masking_policy("c.n.t") is True

    def test_flag_off_is_unmasked(self):
        from core import ingestion_rejects as ir

        ir.reset_policy_cache()
        with patch("config.settings.is_feature_enabled", return_value=False):
            assert ir.table_has_masking_policy("c.n.t2") is False
