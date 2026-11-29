"""Unit tests for Iceberg REST Catalog createTable endpoint.

Tests cover:
- Table name validation
- Namespace not found → 404
- Table already exists → 409
- Stage-create → 501
- Successful creation returns LoadTableResult format
- Schema conversion (primitive types)
- Partition spec parsing
- Endpoint registered in GET /v1/config
"""

import json
import re
from unittest.mock import MagicMock, patch

import pytest

from core.iceberg_rest_adapter import IcebergRestAdapter
from tests.unit.iceberg_metadata_helpers import MetadataTable
from models.iceberg_rest import (
    CreateTableRequest,
    IcebergNestedField,
    IcebergPartitionField,
    IcebergPartitionSpec,
    IcebergSchema,
)


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture
def adapter():
    """Create an IcebergRestAdapter with mocked catalog and storage repo."""
    mock_catalog = MagicMock()
    # No tier bucket: the warehouse root comes from settings (CAT-287 H1
    # location checks need a real root string).
    mock_catalog.resolve_bucket_for_tier.return_value = None
    a = IcebergRestAdapter(catalog=mock_catalog)

    # Mock storage resolution
    mock_storage_repo = MagicMock()
    mock_storage_repo.resolve_bucket.return_value = None
    a._storage_repo = mock_storage_repo
    return a


def _make_create_request(
    name="test_table",
    fields=None,
    partition_spec=None,
    stage_create=False,
    properties=None,
):
    """Helper to build a CreateTableRequest."""
    if fields is None:
        fields = [
            IcebergNestedField(id=1, name="id", required=True, type="long"),
            IcebergNestedField(id=2, name="name", required=False, type="string"),
        ]
    schema = IcebergSchema(
        schema_id=0,
        fields=fields,
    )
    return CreateTableRequest(
        name=name,
        schema_=schema,
        partition_spec=partition_spec,
        stage_create=stage_create,
        properties=properties or {},
    )


# =============================================================================
# Name Validation Tests
# =============================================================================


class TestCreateTableNameValidation:
    """Tests for table name validation in createTable (CAT-72).

    Default mode follows the spec (arbitrary UTF-8); the legacy lowercase
    gate only applies with ICEBERG_STRICT_IDENTIFIERS=true.
    """

    @staticmethod
    def _accepting_catalog(adapter):
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = False
        adapter.catalog.get_namespace_properties.return_value = {"quality": "bronze"}
        adapter.catalog.get_catalog_for_tier.return_value = MagicMock()
        adapter.catalog.get_table.return_value = MetadataTable()

    @pytest.mark.parametrize("name", ["MyTable", "Sales2024", "1table"])
    def test_default_mode_accepts_spec_identifiers(self, adapter, name):
        self._accepting_catalog(adapter)
        request = _make_create_request(name=name)

        result = adapter.create_table(["baseball", "mlb"], request)
        assert "metadata-location" in result

    @pytest.mark.parametrize("name", ["MyTable", "my table", "1table"])
    def test_strict_mode_rejects_legacy_invalid(self, adapter, name):
        request = _make_create_request(name=name)
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]

        with patch.dict(
            "os.environ", {"ICEBERG_STRICT_IDENTIFIERS": "true"}
        ):
            with pytest.raises(ValueError, match="strict identifier mode"):
                adapter.create_table(["baseball", "mlb"], request)

    def test_control_characters_rejected_in_any_mode(self, adapter):
        request = _make_create_request(name="bad\x00name")
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]

        with pytest.raises(ValueError, match="control characters"):
            adapter.create_table(["baseball", "mlb"], request)

    def test_accept_valid_name(self, adapter):
        request = _make_create_request(name="valid_table_1")
        # Make namespace exist but table not exist
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = False
        adapter.catalog.get_namespace_properties.return_value = {"quality": "bronze"}

        fake_table = MetadataTable()
        mock_target = MagicMock()
        adapter.catalog.get_catalog_for_tier.return_value = mock_target
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.create_table(["baseball", "mlb"], request)
        assert "metadata-location" in result
        assert "metadata" in result


# =============================================================================
# Error Condition Tests
# =============================================================================


class TestCreateTableErrors:
    """Tests for createTable error conditions."""

    def test_namespace_not_found(self, adapter):
        request = _make_create_request()
        adapter.catalog.list_namespaces.return_value = []

        with pytest.raises(ValueError, match="Namespace not found"):
            adapter.create_table(["baseball", "mlb"], request)

    def test_table_already_exists(self, adapter):
        request = _make_create_request()
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = True

        with pytest.raises(ValueError, match="already exists"):
            adapter.create_table(["baseball", "mlb"], request)

    def test_stage_create_returns_error(self, adapter):
        request = _make_create_request(stage_create=True)
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = False

        with pytest.raises(ValueError, match="stage-create"):
            adapter.create_table(["baseball", "mlb"], request)


# =============================================================================
# Schema Conversion Tests
# =============================================================================


class TestSchemaConversion:
    """Tests for _parse_request_schema (PyIceberg Schema validation)."""

    def test_primitive_types(self, adapter):
        fields = [
            IcebergNestedField(id=1, name="str_col", required=True, type="string"),
            IcebergNestedField(id=2, name="long_col", required=False, type="long"),
            IcebergNestedField(id=3, name="int_col", required=True, type="int"),
            IcebergNestedField(id=4, name="double_col", required=False, type="double"),
            IcebergNestedField(id=5, name="float_col", required=False, type="float"),
            IcebergNestedField(id=6, name="bool_col", required=True, type="boolean"),
            IcebergNestedField(id=7, name="ts_col", required=False, type="timestamp"),
            IcebergNestedField(id=8, name="date_col", required=False, type="date"),
        ]
        schema = IcebergSchema(schema_id=0, fields=fields)

        result = adapter._parse_request_schema(schema)

        assert len(result.fields) == 8
        assert result.fields[0].name == "str_col"
        assert result.fields[0].required is True
        assert result.fields[1].name == "long_col"
        assert result.fields[1].required is False

    def test_parameterized_and_extended_primitives(self, adapter):
        """decimal/uuid/time/timestamptz/fixed — rejected by the old TYPE_MAP."""
        fields = [
            IcebergNestedField(id=1, name="price", required=False, type="decimal(10, 2)"),
            IcebergNestedField(id=2, name="uid", required=False, type="uuid"),
            IcebergNestedField(id=3, name="t", required=False, type="time"),
            IcebergNestedField(id=4, name="ts_tz", required=False, type="timestamptz"),
            IcebergNestedField(id=5, name="hash", required=False, type="fixed[16]"),
        ]
        schema = IcebergSchema(schema_id=0, fields=fields)

        result = adapter._parse_request_schema(schema)

        assert len(result.fields) == 5
        assert str(result.fields[0].field_type) == "decimal(10, 2)"

    def test_nested_complex_types(self, adapter):
        """struct/list/map as spec JSON type objects."""
        schema = IcebergSchema.model_validate(
            {
                "type": "struct",
                "schema-id": 0,
                "fields": [
                    {
                        "id": 1,
                        "name": "tags",
                        "required": False,
                        "type": {
                            "type": "list",
                            "element-id": 2,
                            "element": "string",
                            "element-required": False,
                        },
                    },
                    {
                        "id": 3,
                        "name": "attrs",
                        "required": False,
                        "type": {
                            "type": "map",
                            "key-id": 4,
                            "key": "string",
                            "value-id": 5,
                            "value": "double",
                            "value-required": False,
                        },
                    },
                    {
                        "id": 6,
                        "name": "point",
                        "required": False,
                        "type": {
                            "type": "struct",
                            "fields": [
                                {"id": 7, "name": "x", "required": True, "type": "double"},
                                {"id": 8, "name": "y", "required": True, "type": "double"},
                            ],
                        },
                    },
                ],
            }
        )

        result = adapter._parse_request_schema(schema)

        assert len(result.fields) == 3
        assert result.fields[0].field_type.__class__.__name__ == "ListType"
        assert result.fields[1].field_type.__class__.__name__ == "MapType"
        assert result.fields[2].field_type.__class__.__name__ == "StructType"

    def test_unsupported_type_raises(self, adapter):
        fields = [
            IcebergNestedField(id=1, name="bad", required=True, type="unsupported_type"),
        ]
        schema = IcebergSchema(schema_id=0, fields=fields)

        with pytest.raises(ValueError, match="Invalid table schema"):
            adapter._parse_request_schema(schema)


# =============================================================================
# Write-Order Parsing Tests
# =============================================================================


class TestWriteOrderParsing:
    """Tests for _parse_request_sort_order (PyIceberg SortOrder validation)."""

    def test_valid_write_order_parses(self, adapter):
        from models.iceberg_rest import IcebergSortField, IcebergSortOrder

        order = IcebergSortOrder(
            order_id=1,
            fields=[
                IcebergSortField(
                    source_id=1,
                    transform="identity",
                    direction="asc",
                    null_order="nulls-first",
                )
            ],
        )

        result = adapter._parse_request_sort_order(order)

        assert result.order_id == 1
        assert len(result.fields) == 1

    def test_invalid_write_order_raises(self, adapter):
        class _BadOrder:
            """Stub whose dump violates PyIceberg's SortOrder model."""

            def model_dump(self, **kwargs):
                return {"order-id": "not-an-int", "fields": "nope"}

        with pytest.raises(ValueError, match="Invalid write-order"):
            adapter._parse_request_sort_order(_BadOrder())


# =============================================================================
# Partition Spec Tests
# =============================================================================


class TestPartitionSpecParsing:
    """Tests for _parse_partition_spec."""

    def _make_schema(self, adapter):
        fields = [
            IcebergNestedField(id=1, name="id", required=True, type="long"),
            IcebergNestedField(id=2, name="date", required=True, type="date"),
            IcebergNestedField(id=3, name="category", required=False, type="string"),
        ]
        schema = IcebergSchema(schema_id=0, fields=fields)
        return adapter._parse_request_schema(schema)

    def test_identity_transform(self, adapter):
        pyschema = self._make_schema(adapter)
        spec = IcebergPartitionSpec(
            spec_id=0,
            fields=[
                IcebergPartitionField(
                    field_id=1000, source_id=3, name="category", transform="identity"
                ),
            ],
        )

        result = adapter._parse_partition_spec(spec, pyschema)
        assert len(result.fields) == 1
        assert result.fields[0].name == "category"

    def test_bucket_transform(self, adapter):
        pyschema = self._make_schema(adapter)
        spec = IcebergPartitionSpec(
            spec_id=0,
            fields=[
                IcebergPartitionField(
                    field_id=1000, source_id=1, name="id_bucket", transform="bucket[16]"
                ),
            ],
        )

        result = adapter._parse_partition_spec(spec, pyschema)
        assert len(result.fields) == 1

    def test_year_transform(self, adapter):
        pyschema = self._make_schema(adapter)
        spec = IcebergPartitionSpec(
            spec_id=0,
            fields=[
                IcebergPartitionField(
                    field_id=1000, source_id=2, name="date_year", transform="year"
                ),
            ],
        )

        result = adapter._parse_partition_spec(spec, pyschema)
        assert len(result.fields) == 1

    def test_truncate_transform(self, adapter):
        pyschema = self._make_schema(adapter)
        spec = IcebergPartitionSpec(
            spec_id=0,
            fields=[
                IcebergPartitionField(
                    field_id=1000, source_id=3, name="cat_trunc", transform="truncate[4]"
                ),
            ],
        )

        result = adapter._parse_partition_spec(spec, pyschema)
        assert len(result.fields) == 1

    def test_unsupported_transform_raises(self, adapter):
        pyschema = self._make_schema(adapter)
        spec = IcebergPartitionSpec(
            spec_id=0,
            fields=[
                IcebergPartitionField(
                    field_id=1000, source_id=1, name="bad", transform="custom_transform"
                ),
            ],
        )

        with pytest.raises(ValueError, match="Unsupported partition transform"):
            adapter._parse_partition_spec(spec, pyschema)

    def test_multiple_transforms(self, adapter):
        pyschema = self._make_schema(adapter)
        spec = IcebergPartitionSpec(
            spec_id=0,
            fields=[
                IcebergPartitionField(
                    field_id=1000, source_id=2, name="date_year", transform="year"
                ),
                IcebergPartitionField(
                    field_id=1001, source_id=3, name="category", transform="identity"
                ),
            ],
        )

        result = adapter._parse_partition_spec(spec, pyschema)
        assert len(result.fields) == 2


# =============================================================================
# Successful Creation Tests
# =============================================================================


class TestCreateTableSuccess:
    """Tests for successful table creation."""

    def test_returns_load_table_format(self, adapter):
        request = _make_create_request()
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = False
        adapter.catalog.get_namespace_properties.return_value = {"quality": "gold"}

        mock_target = MagicMock()
        adapter.catalog.get_catalog_for_tier.return_value = mock_target

        fake_table = MetadataTable()
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.create_table(["baseball", "mlb"], request)

        assert "metadata-location" in result
        assert "metadata" in result
        assert "config" in result

    def test_response_is_json_serializable(self, adapter):
        request = _make_create_request()
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = False
        adapter.catalog.get_namespace_properties.return_value = {"quality": "bronze"}

        mock_target = MagicMock()
        adapter.catalog.get_catalog_for_tier.return_value = mock_target

        fake_table = MetadataTable()
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.create_table(["baseball", "mlb"], request)
        json_str = json.dumps(result)
        parsed = json.loads(json_str)
        assert "metadata-location" in parsed

    def test_calls_catalog_create_table(self, adapter):
        request = _make_create_request()
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = False
        adapter.catalog.get_namespace_properties.return_value = {"quality": "gold"}

        mock_target = MagicMock()
        adapter.catalog.get_catalog_for_tier.return_value = mock_target

        fake_table = MetadataTable()
        adapter.catalog.get_table.return_value = fake_table

        adapter.create_table(["baseball", "mlb"], request)

        mock_target.create_table.assert_called_once()
        call_kwargs = mock_target.create_table.call_args
        assert call_kwargs.kwargs["identifier"] == "baseball.mlb.test_table"

    def test_properties_passed_through(self, adapter):
        request = _make_create_request(properties={"owner": "test", "custom": "val"})
        adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
        adapter.catalog.table_exists.return_value = False
        adapter.catalog.get_namespace_properties.return_value = {"quality": "bronze"}

        mock_target = MagicMock()
        adapter.catalog.get_catalog_for_tier.return_value = mock_target

        fake_table = MetadataTable()
        adapter.catalog.get_table.return_value = fake_table

        adapter.create_table(["baseball", "mlb"], request)

        call_kwargs = mock_target.create_table.call_args.kwargs
        assert call_kwargs["properties"]["owner"] == "test"
        assert call_kwargs["properties"]["custom"] == "val"


# =============================================================================
# Config Endpoint Tests
# =============================================================================


class TestCreateTableInConfig:
    """Test that createTable endpoint appears in /v1/config."""

    def test_endpoint_in_config(self, adapter):
        config = adapter.get_config()
        endpoints = config.endpoints
        assert "POST /v1/{prefix}/namespaces/{namespace}/tables" in endpoints
