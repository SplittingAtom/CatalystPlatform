"""Unit tests for format-version selection and v3 gating at create (CAT-78).

Verified against PyIceberg 0.11.1: v1/v2 create works via the
format-version property; v3 writes raise NotImplementedError upstream
(apache/iceberg-python#1551), so v3 requests get a clean 400 even with
the iceberg_v3_writes flag on. TableMetadataV3 exists, so v3 tables
READ/serialize fine (next-row-id).
"""

from unittest.mock import MagicMock, patch

import pytest

from core.iceberg_rest_adapter import IcebergRestAdapter
from models.iceberg_rest import (
    CreateTableRequest,
    IcebergNestedField,
    IcebergSchema,
)
from tests.unit.iceberg_metadata_helpers import MetadataTable, metadata_dict


@pytest.fixture
def adapter():
    mock_catalog = MagicMock()
    # No tier bucket: the warehouse root comes from settings (CAT-287 H1
    # location checks need a real root string).
    mock_catalog.resolve_bucket_for_tier.return_value = None
    a = IcebergRestAdapter(catalog=mock_catalog)
    a._storage_repo = MagicMock()
    return a


def _accepting_catalog(adapter):
    adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
    adapter.catalog.table_exists.return_value = False
    adapter.catalog.get_namespace_properties.return_value = {"quality": "bronze"}
    target = MagicMock()
    adapter.catalog.get_catalog_for_tier.return_value = target
    adapter.catalog.get_table.return_value = MetadataTable()
    return target


def _request(**kwargs) -> CreateTableRequest:
    schema = IcebergSchema(
        schema_id=0,
        fields=[IcebergNestedField(id=1, name="id", required=True, type="long")],
    )
    return CreateTableRequest(name="fmt_tbl", schema_=schema, **kwargs)


class TestFormatVersionResolution:
    def test_default_is_v2(self, adapter):
        target = _accepting_catalog(adapter)

        adapter.create_table(["baseball", "mlb"], _request())

        props = target.create_table.call_args.kwargs["properties"]
        assert props["format-version"] == "2"

    def test_explicit_v1_honored(self, adapter):
        target = _accepting_catalog(adapter)

        adapter.create_table(["baseball", "mlb"], _request(format_version=1))

        props = target.create_table.call_args.kwargs["properties"]
        assert props["format-version"] == "1"

    def test_env_default_respected(self, adapter):
        from tests.unit.iceberg_metadata_helpers import fake_settings

        target = _accepting_catalog(adapter)
        with patch(
            "core.iceberg_rest_adapter.get_settings",
            return_value=fake_settings(default_format_version=1),
        ):
            adapter.create_table(["baseball", "mlb"], _request())

        props = target.create_table.call_args.kwargs["properties"]
        assert props["format-version"] == "1"

    def test_property_form_accepted(self, adapter):
        target = _accepting_catalog(adapter)

        adapter.create_table(
            ["baseball", "mlb"], _request(properties={"format-version": "1"})
        )

        props = target.create_table.call_args.kwargs["properties"]
        assert props["format-version"] == "1"

    def test_explicit_field_wins_over_property(self, adapter):
        target = _accepting_catalog(adapter)

        adapter.create_table(
            ["baseball", "mlb"],
            _request(format_version=2, properties={"format-version": "1"}),
        )

        props = target.create_table.call_args.kwargs["properties"]
        assert props["format-version"] == "2"

    def test_invalid_property_rejected(self, adapter):
        _accepting_catalog(adapter)

        with pytest.raises(ValueError, match="Invalid format-version"):
            adapter.create_table(
                ["baseball", "mlb"],
                _request(properties={"format-version": "banana"}),
            )

    def test_out_of_range_version_rejected(self, adapter):
        _accepting_catalog(adapter)

        with pytest.raises(ValueError, match="expected 1, 2, or 3"):
            adapter.create_table(
                ["baseball", "mlb"], _request(format_version=4)
            )


class TestV3Gating:
    def test_v3_with_flag_off_names_the_flag(self, adapter):
        _accepting_catalog(adapter)

        with patch(
            "config.settings.is_feature_enabled", return_value=False
        ) as flag:
            with pytest.raises(ValueError, match="iceberg_v3_writes"):
                adapter.create_table(
                    ["baseball", "mlb"], _request(format_version=3)
                )
        flag.assert_called_once_with("iceberg_v3_writes")

    def test_v3_with_flag_on_is_still_clean_400(self, adapter):
        """PyIceberg 0.11.x cannot write v3 — the error must say so."""
        _accepting_catalog(adapter)

        with patch("config.settings.is_feature_enabled", return_value=True):
            with pytest.raises(
                ValueError, match="not yet supported by PyIceberg"
            ):
                adapter.create_table(
                    ["baseball", "mlb"], _request(format_version=3)
                )


class TestV3Serialization:
    def test_v3_metadata_serializes_v3_fields(self, adapter):
        """loadTable of an existing v3 table emits v3 fields (next-row-id)."""
        raw = metadata_dict("snapshotted")
        raw["format-version"] = 3
        raw["next-row-id"] = 12345
        adapter.catalog.get_table.return_value = MetadataTable(raw)

        result = adapter.load_table_as_dict(["test_ns"], "test_table")
        md = result["metadata"]

        assert md["format-version"] == 3
        assert md["next-row-id"] == 12345
