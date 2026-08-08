"""mode=upsert at the write_dataframe() choke point (CAT-157, spec §1.1).

D1: Iceberg identifier fields are the key authority; per-request
key_columns override; neither → UpsertKeyError (422 at the HTTP layer).
D2: non-partition-aligned keys warn-but-proceed.
D3: NULL in any key column fails the whole request.
"""

from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest

from core.ingestion import UpsertKeyError, WriteResult, write_dataframe


def _df(ids=(1, 2, 3), vals=("a", "b", "c")) -> pa.Table:
    return pa.table({"id": list(ids), "v": list(vals)})


def _catalog_with_table(identifier_fields=(), partition_sources=()):
    catalog = MagicMock()
    table = MagicMock()
    schema = MagicMock()
    schema.identifier_field_names.return_value = set(identifier_fields)
    table.schema.return_value = schema

    spec = MagicMock()
    if partition_sources:
        fields = []
        for name in partition_sources:
            pf = MagicMock()
            pf.source_id = hash(name) % 1000
            fields.append(pf)

        def find_field(fid):
            m = MagicMock()
            m.name = [n for n in partition_sources if hash(n) % 1000 == fid][0]
            return m

        schema.find_field.side_effect = find_field
        spec.fields = fields
    else:
        spec.fields = []
    table.spec.return_value = spec

    upsert_result = MagicMock()
    upsert_result.rows_updated = 1
    upsert_result.rows_inserted = 2
    table.upsert.return_value = upsert_result

    catalog.get_table.return_value = table
    return catalog, table


class TestKeyResolution:
    @patch("core.ingestion.publish_ingestion_event")
    def test_explicit_key_columns_win(self, _):
        catalog, table = _catalog_with_table(identifier_fields=("other",))
        write_dataframe(
            catalog, "c.n.t", _df(), "upsert",
            key_columns=["id"], source_type="test",
        )
        assert table.upsert.call_args.kwargs["join_cols"] == ["id"]

    @patch("core.ingestion.publish_ingestion_event")
    def test_identifier_fields_fallback(self, _):
        catalog, table = _catalog_with_table(identifier_fields=("id",))
        write_dataframe(catalog, "c.n.t", _df(), "upsert", source_type="test")
        assert table.upsert.call_args.kwargs["join_cols"] == ["id"]

    def test_neither_declared_raises(self):
        catalog, table = _catalog_with_table(identifier_fields=())
        with pytest.raises(UpsertKeyError, match="identifier fields"):
            write_dataframe(catalog, "c.n.t", _df(), "upsert", source_type="test")
        table.upsert.assert_not_called()

    def test_key_column_missing_from_frame_raises(self):
        catalog, table = _catalog_with_table()
        with pytest.raises(UpsertKeyError, match="missing"):
            write_dataframe(
                catalog, "c.n.t", _df(), "upsert",
                key_columns=["nope"], source_type="test",
            )
        table.upsert.assert_not_called()


class TestNullKeys:
    def test_null_key_fails_whole_request(self):
        catalog, table = _catalog_with_table()
        df = pa.table({"id": [1, None, None], "v": ["a", "b", "c"]})
        with pytest.raises(UpsertKeyError) as excinfo:
            write_dataframe(
                catalog, "c.n.t", df, "upsert",
                key_columns=["id"], source_type="test",
            )
        assert "id" in str(excinfo.value)
        assert "2" in str(excinfo.value)  # row count in message
        assert excinfo.value.columns == ["id"]
        table.upsert.assert_not_called()
        catalog.invalidate_table_cache.assert_not_called()


class TestBatchDedupe:
    @patch("core.ingestion.publish_ingestion_event")
    def test_duplicate_keys_deduped_keep_last(self, _):
        catalog, table = _catalog_with_table()
        df = pa.table({"id": [1, 2, 1], "v": ["old", "b", "new"]})
        write_dataframe(
            catalog, "c.n.t", df, "upsert",
            key_columns=["id"], source_type="test",
        )
        sent = table.upsert.call_args.args[0]
        assert sent.num_rows == 2
        rows = {r["id"]: r["v"] for r in sent.to_pylist()}
        assert rows == {1: "new", 2: "b"}
        # arrow types preserved; key columns become non-nullable (CAT-175)
        assert [f.type for f in sent.schema] == [f.type for f in df.schema]
        assert sent.schema.field("id").nullable is False

    @patch("core.ingestion.publish_ingestion_event")
    def test_composite_keys(self, _):
        catalog, table = _catalog_with_table()
        df = pa.table({
            "a": [1, 1, 2], "b": ["x", "x", "y"], "v": ["old", "new", "z"],
        })
        result = write_dataframe(
            catalog, "c.n.t", df, "upsert",
            key_columns=["a", "b"], source_type="test",
        )
        sent = table.upsert.call_args.args[0]
        assert sent.num_rows == 2
        assert {r["v"] for r in sent.to_pylist()} == {"new", "z"}
        assert isinstance(result, WriteResult)


class TestPartitionAlignment:
    @patch("core.ingestion.publish_ingestion_event")
    def test_non_aligned_keys_warn_and_proceed(self, _):
        catalog, table = _catalog_with_table(partition_sources=("v",))
        result = write_dataframe(
            catalog, "c.n.t", _df(), "upsert",
            key_columns=["id"], source_type="test",
        )
        table.upsert.assert_called_once()
        assert any("partition" in w for w in result.warnings)

    @patch("core.ingestion.publish_ingestion_event")
    def test_aligned_keys_no_warning(self, _):
        catalog, table = _catalog_with_table(partition_sources=("id",))
        result = write_dataframe(
            catalog, "c.n.t", _df(), "upsert",
            key_columns=["id"], source_type="test",
        )
        assert result.warnings == []

    @patch("core.ingestion.publish_ingestion_event")
    def test_unpartitioned_no_warning(self, _):
        catalog, table = _catalog_with_table()
        result = write_dataframe(
            catalog, "c.n.t", _df(), "upsert",
            key_columns=["id"], source_type="test",
        )
        assert result.warnings == []


class TestUpsertDispatchAndResult:
    @patch("core.ingestion.publish_ingestion_event")
    def test_result_carries_upsert_counts_and_event_mode(self, mock_pub):
        catalog, table = _catalog_with_table()
        result = write_dataframe(
            catalog, "c.n.t", _df(), "upsert",
            key_columns=["id"], source_type="test",
        )
        assert result.rows == 3
        assert result.rows_updated == 1
        assert result.rows_inserted == 2
        catalog.invalidate_table_cache.assert_called_once_with("c.n.t")
        assert mock_pub.call_args.kwargs["mode"] == "upsert"

    @patch("core.ingestion.publish_ingestion_event")
    def test_append_still_returns_writeresult(self, _):
        catalog, table = _catalog_with_table()
        result = write_dataframe(catalog, "c.n.t", _df(), "append", source_type="t")
        assert isinstance(result, WriteResult)
        assert result.rows == 3
        assert result.rows_updated is None


class TestRealIcebergUpsert:
    """End-to-end against a real SqlCatalog: overlapping upserts, zero dupes."""

    @pytest.fixture
    def stub_catalog(self, tmp_path):
        from pyiceberg.catalog.sql import SqlCatalog

        cat = SqlCatalog(
            "test",
            uri=f"sqlite:///{tmp_path}/cat.db",
            warehouse=f"file://{tmp_path}/wh",
        )
        cat.create_namespace(("lake", "demo"))

        class Stub:
            def __init__(self):
                self.invalidations = []

            def get_table(self, ident):
                return cat.load_table(ident)

            def invalidate_table_cache(self, ident=None):
                self.invalidations.append(ident)

        stub = Stub()
        stub._sql_catalog = cat
        return stub

    @patch("core.ingestion.publish_ingestion_event")
    def test_overlapping_upserts_zero_duplicates(self, _, stub_catalog):
        import pyarrow as pa

        schema = pa.schema([
            pa.field("id", pa.int64(), nullable=False),
            pa.field("v", pa.string()),
        ])
        stub_catalog._sql_catalog.create_table(("lake", "demo", "t"), schema=schema)

        run1 = pa.table({"id": [1, 2, 3], "v": ["a", "b", "c"]}).cast(schema)
        run2 = pa.table({"id": [2, 3, 4], "v": ["B", "C", "d"]}).cast(schema)

        write_dataframe(
            stub_catalog, "lake.demo.t", run1, "upsert",
            key_columns=["id"], source_type="test",
        )
        result = write_dataframe(
            stub_catalog, "lake.demo.t", run2, "upsert",
            key_columns=["id"], source_type="test",
        )

        final = stub_catalog.get_table("lake.demo.t").scan().to_arrow()
        rows = {r["id"]: r["v"] for r in final.to_pylist()}
        assert rows == {1: "a", 2: "B", 3: "C", 4: "d"}
        assert final.num_rows == 4  # zero duplicates
        assert result.rows_updated == 2
        assert result.rows_inserted == 1

    @patch("core.ingestion.publish_ingestion_event")
    def test_identifier_fields_drive_keyless_upsert(self, _, stub_catalog):
        import pyarrow as pa

        schema = pa.schema([
            pa.field("id", pa.int64(), nullable=False),
            pa.field("v", pa.string()),
        ])
        stub_catalog._sql_catalog.create_table(("lake", "demo", "t2"), schema=schema)
        tbl = stub_catalog.get_table("lake.demo.t2")
        with tbl.update_schema() as upd:
            upd.set_identifier_fields("id")

        run1 = pa.table({"id": [1, 2], "v": ["a", "b"]}).cast(schema)
        run2 = pa.table({"id": [2], "v": ["B"]}).cast(schema)
        write_dataframe(stub_catalog, "lake.demo.t2", run1, "upsert", source_type="t")
        write_dataframe(stub_catalog, "lake.demo.t2", run2, "upsert", source_type="t")

        final = stub_catalog.get_table("lake.demo.t2").scan().to_arrow()
        assert {r["id"]: r["v"] for r in final.to_pylist()} == {1: "a", 2: "B"}


class TestKeyNullabilityAlignment:
    """CAT-175: parsers emit nullable columns; required identifier fields
    must still accept null-free frames."""

    @patch("core.ingestion.publish_ingestion_event")
    def test_nullable_key_frame_upserts_into_required_key_table(self, _, tmp_path):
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
        tbl = cat.create_table(("lake", "demo", "nk"), schema=schema)
        with tbl.update_schema() as upd:
            upd.set_identifier_fields("id")

        class Stub:
            def get_table(self, ident):
                return cat.load_table(ident)

            def invalidate_table_cache(self, ident=None):
                pass

        # frame parsed the way CSV/JSON readers produce it: nullable id
        df = pa.table({"id": pa.array([1, 2], type=pa.int64()), "v": ["a", "b"]})
        assert df.schema.field("id").nullable is True

        result = write_dataframe(Stub(), "lake.demo.nk", df, "upsert", source_type="t")
        assert result.rows == 2
        final = cat.load_table(("lake", "demo", "nk")).scan().to_arrow()
        assert final.num_rows == 2
