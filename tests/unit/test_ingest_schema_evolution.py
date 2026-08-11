"""Opt-in schema evolution at the choke point (CAT-158, spec §1.2)."""

from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest

from core.ingestion import SchemaDriftError, write_dataframe


@pytest.fixture
def sql_stub(tmp_path):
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
    cat.create_table(("lake", "demo", "t"), schema=schema)

    class Stub:
        def get_table(self, ident):
            return cat.load_table(ident)

        def invalidate_table_cache(self, ident=None):
            pass

    stub = Stub()
    stub._cat = cat
    stub._base_schema = schema
    return stub


class TestDriftWithoutFlag:
    @patch("core.ingestion.publish_ingestion_event")
    def test_new_column_422_with_structured_diff(self, _, sql_stub):
        df = pa.table({"id": [1], "v": ["a"], "extra": [2.5]})
        with pytest.raises(SchemaDriftError) as excinfo:
            write_dataframe(sql_stub, "lake.demo.t", df, "append", source_type="t")
        err = excinfo.value
        assert err.new_columns == ["extra"]
        assert "evolve_schema" in str(err)  # the retry hint

    @patch("core.ingestion.publish_ingestion_event")
    def test_no_drift_writes_normally(self, _, sql_stub):
        df = pa.table({"id": [1], "v": ["a"]}).cast(sql_stub._base_schema)
        result = write_dataframe(
            sql_stub, "lake.demo.t", df, "append", source_type="t"
        )
        assert result.rows == 1


class TestEvolution:
    @patch("core.ingestion.publish_schema_evolved")
    @patch("core.ingestion.publish_ingestion_event")
    def test_new_column_appended_with_flag(self, _, mock_schema_pub, sql_stub):
        df = pa.table({"id": [1], "v": ["a"], "extra": [2.5]})
        result = write_dataframe(
            sql_stub, "lake.demo.t", df, "append",
            evolve_schema=True, source_type="t",
        )
        assert result.rows == 1
        table = sql_stub.get_table("lake.demo.t")
        names = {f.name for f in table.schema().fields}
        assert "extra" in names
        # schema.evolved carried the diff
        mock_schema_pub.assert_called_once()
        kwargs = mock_schema_pub.call_args.kwargs
        assert kwargs["added_columns"] == ["extra"]
        # warning surfaces the evolution in the response
        assert any("evolved" in w for w in result.warnings)

    @patch("core.ingestion.publish_schema_evolved")
    @patch("core.ingestion.publish_ingestion_event")
    def test_evolution_plus_upsert_one_call(self, _, __, sql_stub):
        tbl = sql_stub.get_table("lake.demo.t")
        base = pa.table({"id": [1, 2], "v": ["a", "b"]}).cast(sql_stub._base_schema)
        tbl.append(base)

        df = pa.table({"id": [2, 3], "v": ["B", "c"], "extra": [1.0, 2.0]})
        result = write_dataframe(
            sql_stub, "lake.demo.t", df, "upsert",
            key_columns=["id"], evolve_schema=True, source_type="t",
        )
        final = sql_stub.get_table("lake.demo.t").scan().to_arrow()
        rows = {r["id"]: (r["v"], r["extra"]) for r in final.to_pylist()}
        assert rows[1] == ("a", None)
        assert rows[2] == ("B", 1.0)
        assert rows[3] == ("c", 2.0)

    @patch("core.ingestion.publish_ingestion_event")
    def test_type_conflict_still_structured_error(self, _, sql_stub):
        # v: string in table, int64 incoming — not a legal promotion
        df = pa.table({"id": [1], "v": [123]})
        with pytest.raises(SchemaDriftError) as excinfo:
            write_dataframe(
                sql_stub, "lake.demo.t", df, "append",
                evolve_schema=True, source_type="t",
            )
        assert "v" in (excinfo.value.retyped_columns or [str(excinfo.value)])[0] or \
            "v" in str(excinfo.value)

    @patch("core.ingestion.publish_ingestion_event")
    def test_missing_optional_column_is_null_filled(self, _, sql_stub):
        """Frames may omit optional table columns — PyIceberg fills NULLs.

        (The apparent 'missing column' rejection earlier was actually the
        required/optional nullability mismatch fixed in CAT-175/176.)"""
        df = pa.table({"id": pa.array([1], type=pa.int64())})
        result = write_dataframe(
            sql_stub, "lake.demo.t", df, "append", source_type="t"
        )
        assert result.rows == 1
        final = sql_stub.get_table("lake.demo.t").scan().to_arrow()
        assert final.to_pylist()[0]["v"] is None


class TestEvolutionWithIdentifierFields:
    """CAT-176: evolution must not downgrade required identifier fields."""

    @patch("core.ingestion.publish_schema_evolved")
    @patch("core.ingestion.publish_ingestion_event")
    def test_evolve_on_table_with_identifier_fields(self, _, __, tmp_path):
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
        tbl = cat.create_table(("lake", "demo", "idf"), schema=schema)
        with tbl.update_schema() as upd:
            upd.set_identifier_fields("id")

        class Stub:
            def get_table(self, ident):
                return cat.load_table(ident)

            def invalidate_table_cache(self, ident=None):
                pass

        # all-optional parser-style frame with a new column
        df = pa.table({"id": [1, 2], "v": ["a", "b"], "battery_pct": [88, 90]})
        result = write_dataframe(
            Stub(), "lake.demo.idf", df, "upsert",
            evolve_schema=True, source_type="t",
        )
        assert result.rows == 2
        final = cat.load_table(("lake", "demo", "idf"))
        assert "battery_pct" in {f.name for f in final.schema().fields}
        # identifier field survived, still required
        assert final.schema().identifier_field_names() == {"id"}
        assert final.schema().find_field("id").required is True

    @patch("core.ingestion.publish_ingestion_event")
    def test_append_aligns_required_nonkey_columns(self, _, tmp_path):
        """CAT-175 generalization: appends into required columns work when
        the (nullable-typed) frame is actually null-free."""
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
        cat.create_table(("lake", "demo", "req"), schema=schema)

        class Stub:
            def get_table(self, ident):
                return cat.load_table(ident)

            def invalidate_table_cache(self, ident=None):
                pass

        df = pa.table({"id": [1], "v": ["a"]})  # id nullable-typed but null-free
        assert df.schema.field("id").nullable is True
        result = write_dataframe(Stub(), "lake.demo.req", df, "append", source_type="t")
        assert result.rows == 1
