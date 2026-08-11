"""Identifier-fields schema API — the upsert-key authority (CAT-157, D1)."""

from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest


def _make_catalog():
    with patch("core.catalog.get_settings") as mock_settings:
        settings = MagicMock()
        settings.catalog.name = "test"
        settings.catalog.database_uri = "sqlite://"
        settings.s3.warehouse_path = "s3://test"
        settings.s3.endpoint = "http://localhost:9000"
        settings.s3.access_key = "t"
        settings.s3.secret_key = "t"
        settings.s3.region = "us-east-1"
        mock_settings.return_value = settings
        from core.catalog import Catalog

        return Catalog()


@pytest.fixture
def iceberg_table(tmp_path):
    from pyiceberg.catalog.sql import SqlCatalog

    cat = SqlCatalog(
        "test",
        uri=f"sqlite:///{tmp_path}/cat.db",
        warehouse=f"file://{tmp_path}/wh",
    )
    cat.create_namespace(("lake", "demo"))
    schema = pa.schema([
        pa.field("id", pa.int64(), nullable=False),
        pa.field("name", pa.string()),  # optional — needs promotion
        pa.field("score", pa.float64()),  # float — invalid as identifier
    ])
    tbl = cat.create_table(("lake", "demo", "t"), schema=schema)
    tbl.append(
        pa.table(
            {"id": [1, 2], "name": ["a", "b"], "score": [1.0, 2.0]}
        ).cast(schema)
    )
    return cat


def _wire(catalog, sql_cat):
    """Point the platform Catalog's table loads at the SqlCatalog."""
    catalog.get_table = lambda ident, **kw: sql_cat.load_table(ident)
    catalog.invalidate_table_cache = MagicMock()
    catalog._audit_log = MagicMock()
    return catalog


class TestSetIdentifierFields:
    def test_set_on_required_column(self, iceberg_table):
        catalog = _wire(_make_catalog(), iceberg_table)
        result = catalog.set_identifier_fields("lake.demo.t", ["id"])
        assert result == ["id"]
        assert catalog.get_identifier_fields("lake.demo.t") == ["id"]

    def test_optional_column_promoted_when_null_free(self, iceberg_table):
        catalog = _wire(_make_catalog(), iceberg_table)
        result = catalog.set_identifier_fields("lake.demo.t", ["id", "name"])
        assert result == ["id", "name"]
        field = iceberg_table.load_table("lake.demo.t").schema().find_field("name")
        assert field.required is True

    def test_optional_column_with_nulls_rejected(self, iceberg_table):
        tbl = iceberg_table.load_table("lake.demo.t")
        tbl.append(
            pa.table(
                {"id": [3], "name": [None], "score": [3.0]}
            ).cast(tbl.schema().as_arrow())
        )
        catalog = _wire(_make_catalog(), iceberg_table)
        with pytest.raises(ValueError, match="NULL"):
            catalog.set_identifier_fields("lake.demo.t", ["name"])

    def test_unknown_column_rejected(self, iceberg_table):
        catalog = _wire(_make_catalog(), iceberg_table)
        with pytest.raises(ValueError, match="not found"):
            catalog.set_identifier_fields("lake.demo.t", ["nope"])

    def test_float_column_rejected(self, iceberg_table):
        catalog = _wire(_make_catalog(), iceberg_table)
        with pytest.raises(ValueError, match="float or double"):
            catalog.set_identifier_fields("lake.demo.t", ["score"])

    def test_clear_identifier_fields(self, iceberg_table):
        catalog = _wire(_make_catalog(), iceberg_table)
        catalog.set_identifier_fields("lake.demo.t", ["id"])
        result = catalog.set_identifier_fields("lake.demo.t", [])
        assert result == []
        assert catalog.get_identifier_fields("lake.demo.t") == []
