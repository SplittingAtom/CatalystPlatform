"""Unit tests for Iceberg REST Catalog performance optimizations.

Tests cover:
- Phase 1: Valkey response caching (hit, miss, invalidation, degradation)
- Phase 2: Snapshot filtering (all vs refs)
- Phase 3: Direct dict construction (output matches Pydantic path)
- Phase 4: pageSize pagination for list endpoints
"""

import base64
import json
from unittest.mock import MagicMock, patch

import pytest

from core.iceberg_rest_adapter import (
    IcebergRestAdapter,
    _decode_page_token,
    _encode_page_token,
)


# =============================================================================
# Fixtures
# =============================================================================


class FakeField:
    def __init__(self, field_id, name, required, field_type, doc=None):
        self.field_id = field_id
        self.name = name
        self.required = required
        self.field_type = field_type
        self.doc = doc


class FakeSchema:
    def __init__(self, schema_id, fields, identifier_field_ids=None):
        self.schema_id = schema_id
        self.fields = fields
        self.identifier_field_ids = identifier_field_ids or []


class FakeTransform:
    """Simulates an identity transform."""
    pass


class FakePartitionField:
    def __init__(self, field_id, source_id, name, transform=None):
        self.field_id = field_id
        self.source_id = source_id
        self.name = name
        self.transform = transform or FakeTransform()


class FakePartitionSpec:
    def __init__(self, spec_id, fields):
        self.spec_id = spec_id
        self.fields = fields


class FakeSortOrder:
    def __init__(self, order_id):
        self.order_id = order_id


class FakeSnapshotSummary:
    def __init__(self, operation="append"):
        self.operation = operation


class FakeSnapshot:
    def __init__(
        self,
        snapshot_id,
        timestamp_ms,
        parent_snapshot_id=None,
        sequence_number=None,
        manifest_list=None,
        summary=None,
        schema_id=None,
    ):
        self.snapshot_id = snapshot_id
        self.timestamp_ms = timestamp_ms
        self.parent_snapshot_id = parent_snapshot_id
        self.sequence_number = sequence_number
        self.manifest_list = manifest_list
        self.summary = summary or FakeSnapshotSummary()
        self.schema_id = schema_id


class FakeSnapshotRefType:
    def __init__(self, value):
        self.value = value


class FakeSnapshotRef:
    def __init__(self, snapshot_id, ref_type="branch"):
        self.snapshot_id = snapshot_id
        self.snapshot_ref_type = FakeSnapshotRefType(ref_type)


class FakeMetadata:
    def __init__(self):
        self.format_version = 2
        self.table_uuid = "12345678-1234-1234-1234-123456789abc"
        self.location = "s3://catalyst/warehouse/ns/test_table"
        self.last_sequence_number = 5
        self.last_updated_ms = 1700000000000
        self.last_column_id = 3
        self.current_schema_id = 0
        self.default_spec_id = 0
        self.last_partition_id = 999
        self.default_sort_order_id = 0
        self.properties = {"owner": "test"}
        self.current_snapshot_id = 300
        self.sort_orders = [FakeSortOrder(0)]

        self._schemas = [
            FakeSchema(
                0,
                [
                    FakeField(1, "id", True, "long"),
                    FakeField(2, "name", False, "string"),
                    FakeField(3, "value", False, "double"),
                ],
            )
        ]
        self._specs = {
            0: FakePartitionSpec(0, []),
        }
        self._snapshots = [
            FakeSnapshot(100, 1700000000000, sequence_number=1, schema_id=0),
            FakeSnapshot(200, 1700000001000, parent_snapshot_id=100, sequence_number=2, schema_id=0),
            FakeSnapshot(300, 1700000002000, parent_snapshot_id=200, sequence_number=3, schema_id=0),
        ]
        self.refs = {
            "main": FakeSnapshotRef(300, "branch"),
        }

    @property
    def schemas(self):
        return self._schemas

    def specs(self):
        return self._specs


class FakeIcebergTable:
    def __init__(self, metadata=None):
        self.metadata = metadata or FakeMetadata()
        self.metadata_location = "s3://catalyst/warehouse/ns/test_table/metadata/v5.metadata.json"

    def location(self):
        return self.metadata.location

    def snapshots(self):
        return self.metadata._snapshots


@pytest.fixture
def adapter():
    """Create an IcebergRestAdapter with mocked catalog and storage repo."""
    mock_catalog = MagicMock()
    a = IcebergRestAdapter(catalog=mock_catalog)

    # Mock storage resolution
    mock_storage_repo = MagicMock()
    mock_storage_repo.resolve_bucket.return_value = None
    a._storage_repo = mock_storage_repo
    return a


@pytest.fixture
def fake_table():
    return FakeIcebergTable()


# =============================================================================
# Phase 1: Valkey Cache Tests
# =============================================================================


class TestValkeyCache:
    """Tests for cache helper functions in iceberg_rest routes."""

    def test_table_cache_key_format(self):
        from api.routes.iceberg_rest import _table_cache_key

        key = _table_cache_key("baseball.mlb", "batting", "all")
        assert key == "iceberg:table:baseball.mlb:batting:all"

    def test_table_cache_key_refs_mode(self):
        from api.routes.iceberg_rest import _table_cache_key

        key = _table_cache_key("baseball.mlb", "batting", "refs")
        assert key == "iceberg:table:baseball.mlb:batting:refs"

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_get_cached_table_hit(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_client.get.return_value = '{"metadata-location":"s3://test"}'
        mock_get_valkey.return_value = mock_client

        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result == '{"metadata-location":"s3://test"}'

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_get_cached_table_miss(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_client.get.return_value = None
        mock_get_valkey.return_value = mock_client

        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result is None

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_get_cached_table_unavailable(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = False
        mock_get_valkey.return_value = mock_client

        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result is None

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_get_cached_table_exception(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_get_valkey.side_effect = RuntimeError("connection refused")
        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result is None

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_cache_table_sets_with_ttl(self, mock_get_valkey):
        from api.routes.iceberg_rest import TABLE_CACHE_TTL, _cache_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_get_valkey.return_value = mock_client

        _cache_table("iceberg:table:ns:tbl:all", '{"test": true}')

        mock_client.set.assert_called_once_with(
            "iceberg:table:ns:tbl:all", '{"test": true}', ex=TABLE_CACHE_TTL
        )

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_cache_table_unavailable_noop(self, mock_get_valkey):
        from api.routes.iceberg_rest import _cache_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = False
        mock_get_valkey.return_value = mock_client

        _cache_table("key", "value")
        mock_client.set.assert_not_called()

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_invalidate_deletes_both_modes(self, mock_get_valkey):
        from api.routes.iceberg_rest import _invalidate_table_cache

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_get_valkey.return_value = mock_client

        _invalidate_table_cache("baseball.mlb", "batting")

        mock_client.delete.assert_called_once_with(
            "iceberg:table:baseball.mlb:batting:all",
            "iceberg:table:baseball.mlb:batting:refs",
        )

    @patch("api.routes.iceberg_rest.get_valkey_client")
    def test_invalidate_unavailable_noop(self, mock_get_valkey):
        from api.routes.iceberg_rest import _invalidate_table_cache

        mock_client = MagicMock()
        mock_client.is_available.return_value = False
        mock_get_valkey.return_value = mock_client

        _invalidate_table_cache("ns", "tbl")
        mock_client.delete.assert_not_called()


# =============================================================================
# Phase 2: Snapshot Filtering Tests
# =============================================================================


class TestSnapshotFiltering:
    """Tests for snapshot mode filtering in _build_snapshots_dict."""

    def test_all_returns_every_snapshot(self, adapter, fake_table):
        snapshots = adapter._build_snapshots_dict(fake_table, "all")
        assert len(snapshots) == 3
        ids = [s["snapshot-id"] for s in snapshots]
        assert ids == [100, 200, 300]

    def test_refs_returns_only_referenced(self, adapter, fake_table):
        # Only snapshot 300 is referenced by "main" branch and current_snapshot_id
        snapshots = adapter._build_snapshots_dict(fake_table, "refs")
        assert len(snapshots) == 1
        assert snapshots[0]["snapshot-id"] == 300

    def test_refs_includes_multiple_refs(self, adapter, fake_table):
        # Add a tag pointing to snapshot 100
        fake_table.metadata.refs["v1.0"] = FakeSnapshotRef(100, "tag")
        snapshots = adapter._build_snapshots_dict(fake_table, "refs")
        ids = {s["snapshot-id"] for s in snapshots}
        assert ids == {100, 300}

    def test_refs_with_no_refs(self, adapter, fake_table):
        fake_table.metadata.refs = None
        fake_table.metadata.current_snapshot_id = 200
        snapshots = adapter._build_snapshots_dict(fake_table, "refs")
        assert len(snapshots) == 1
        assert snapshots[0]["snapshot-id"] == 200

    def test_refs_with_no_current_snapshot(self, adapter, fake_table):
        fake_table.metadata.current_snapshot_id = None
        fake_table.metadata.refs = {"main": FakeSnapshotRef(100, "branch")}
        snapshots = adapter._build_snapshots_dict(fake_table, "refs")
        assert len(snapshots) == 1
        assert snapshots[0]["snapshot-id"] == 100

    def test_snapshot_dict_has_hyphenated_keys(self, adapter, fake_table):
        snapshots = adapter._build_snapshots_dict(fake_table, "all")
        snap = snapshots[2]  # snapshot 300
        assert "snapshot-id" in snap
        assert "timestamp-ms" in snap
        assert "parent-snapshot-id" in snap
        assert "sequence-number" in snap

    def test_snapshot_optional_fields_omitted(self, adapter, fake_table):
        # First snapshot has no parent
        snapshots = adapter._build_snapshots_dict(fake_table, "all")
        snap = snapshots[0]  # snapshot 100
        assert "parent-snapshot-id" not in snap


# =============================================================================
# Phase 3: Direct Dict Construction Tests
# =============================================================================


class TestLoadTableAsDict:
    """Tests for load_table_as_dict building response without Pydantic."""

    def test_returns_dict_with_correct_top_level_keys(self, adapter, fake_table):
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(["test_ns"], "test_table")

        assert "metadata-location" in result
        assert "metadata" in result
        assert "config" in result

    def test_metadata_location_matches(self, adapter, fake_table):
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(["test_ns"], "test_table")

        assert result["metadata-location"] == fake_table.metadata_location

    def test_metadata_has_hyphenated_keys(self, adapter, fake_table):
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(["test_ns"], "test_table")
        md = result["metadata"]

        assert "format-version" in md
        assert "table-uuid" in md
        assert "last-updated-ms" in md
        assert "last-column-id" in md
        assert "current-schema-id" in md
        assert "default-spec-id" in md
        assert "partition-specs" in md
        assert "last-partition-id" in md
        assert "default-sort-order-id" in md
        assert "sort-orders" in md

    def test_schemas_structure(self, adapter, fake_table):
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(["test_ns"], "test_table")
        schemas = result["metadata"]["schemas"]

        assert len(schemas) == 1
        schema = schemas[0]
        assert schema["type"] == "struct"
        assert schema["schema-id"] == 0
        assert len(schema["fields"]) == 3

        field = schema["fields"][0]
        assert field["id"] == 1
        assert field["name"] == "id"
        assert field["required"] is True
        assert field["type"] == "long"

    def test_is_json_serializable(self, adapter, fake_table):
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(["test_ns"], "test_table")

        # Must not raise
        json_str = json.dumps(result)
        parsed = json.loads(json_str)
        assert parsed["metadata-location"] == fake_table.metadata_location

    def test_snapshot_mode_all_includes_all(self, adapter, fake_table):
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(
            ["test_ns"], "test_table", snapshot_mode="all"
        )
        snapshots = result["metadata"].get("snapshots", [])
        assert len(snapshots) == 3

    def test_snapshot_mode_refs_filters(self, adapter, fake_table):
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(
            ["test_ns"], "test_table", snapshot_mode="refs"
        )
        snapshots = result["metadata"].get("snapshots", [])
        assert len(snapshots) == 1
        assert snapshots[0]["snapshot-id"] == 300

    def test_table_not_found_raises_value_error(self, adapter):
        adapter.catalog.get_table.side_effect = Exception("not found")

        with pytest.raises(ValueError, match="Table not found"):
            adapter.load_table_as_dict(["ns"], "missing")

    def test_dict_output_matches_pydantic_output(self, adapter, fake_table):
        """Verify dict path produces equivalent JSON to Pydantic path."""
        adapter.catalog.get_table.return_value = fake_table

        # Dict path
        dict_result = adapter.load_table_as_dict(
            ["test_ns"], "test_table", snapshot_mode="all"
        )
        dict_json = json.loads(json.dumps(dict_result))

        # Pydantic path
        pydantic_result = adapter.load_table(["test_ns"], "test_table")
        from fastapi.encoders import jsonable_encoder

        pydantic_json = json.loads(
            json.dumps(jsonable_encoder(pydantic_result, by_alias=True))
        )

        # Compare key structural elements
        assert dict_json["metadata-location"] == pydantic_json["metadata-location"]
        assert dict_json["config"] == pydantic_json["config"]

        # Compare metadata fields
        dm = dict_json["metadata"]
        pm = pydantic_json["metadata"]
        assert dm["format-version"] == pm["format-version"]
        assert dm["table-uuid"] == pm["table-uuid"]
        assert dm["location"] == pm["location"]
        assert dm["current-schema-id"] == pm["current-schema-id"]
        assert len(dm["schemas"]) == len(pm["schemas"])
        assert len(dm.get("snapshots", [])) == len(pm.get("snapshots", []))

        # Field-level comparison
        for d_field, p_field in zip(
            dm["schemas"][0]["fields"], pm["schemas"][0]["fields"]
        ):
            assert d_field["id"] == p_field["id"]
            assert d_field["name"] == p_field["name"]
            assert d_field["required"] == p_field["required"]
            assert d_field["type"] == p_field["type"]


# =============================================================================
# Phase 4: Pagination Tests
# =============================================================================


class TestPageTokenEncoding:
    """Tests for page token encode/decode."""

    def test_encode_decode_roundtrip(self):
        for offset in [0, 1, 10, 100, 999]:
            token = _encode_page_token(offset)
            assert _decode_page_token(token) == offset

    def test_decode_none_returns_zero(self):
        assert _decode_page_token(None) == 0

    def test_decode_empty_returns_zero(self):
        assert _decode_page_token("") == 0

    def test_decode_invalid_returns_zero(self):
        assert _decode_page_token("not-base64!!!") == 0

    def test_token_is_base64(self):
        token = _encode_page_token(42)
        decoded = base64.b64decode(token).decode()
        assert decoded == "42"


class TestListNamespacesPagination:
    """Tests for list_namespaces with pageSize."""

    def test_no_page_size_returns_all(self, adapter):
        adapter.catalog.list_namespaces.return_value = ["ns1", "ns2", "ns3"]

        result = adapter.list_namespaces()
        assert len(result.namespaces) == 3
        assert result.next_page_token is None

    def test_page_size_limits_results(self, adapter):
        adapter.catalog.list_namespaces.return_value = ["ns1", "ns2", "ns3"]

        result = adapter.list_namespaces(page_size=2)
        assert len(result.namespaces) == 2
        assert result.namespaces == [["ns1"], ["ns2"]]
        assert result.next_page_token is not None

    def test_page_token_continues(self, adapter):
        adapter.catalog.list_namespaces.return_value = ["ns1", "ns2", "ns3"]

        first = adapter.list_namespaces(page_size=2)
        second = adapter.list_namespaces(
            page_token=first.next_page_token, page_size=2
        )
        assert len(second.namespaces) == 1
        assert second.namespaces == [["ns3"]]
        assert second.next_page_token is None

    def test_page_size_exact_fit(self, adapter):
        adapter.catalog.list_namespaces.return_value = ["ns1", "ns2"]

        result = adapter.list_namespaces(page_size=2)
        assert len(result.namespaces) == 2
        assert result.next_page_token is None


class TestListTablesPagination:
    """Tests for list_tables with pageSize."""

    def test_no_page_size_returns_all(self, adapter):
        adapter.catalog.list_tables.return_value = ["t1", "t2", "t3"]

        result = adapter.list_tables(["ns"])
        assert len(result.identifiers) == 3
        assert result.next_page_token is None

    def test_page_size_limits_results(self, adapter):
        adapter.catalog.list_tables.return_value = ["t1", "t2", "t3"]

        result = adapter.list_tables(["ns"], page_size=1)
        assert len(result.identifiers) == 1
        assert result.identifiers[0]["name"] == "t1"
        assert result.next_page_token is not None

    def test_page_token_continues(self, adapter):
        adapter.catalog.list_tables.return_value = ["t1", "t2", "t3"]

        first = adapter.list_tables(["ns"], page_size=2)
        second = adapter.list_tables(
            ["ns"], page_token=first.next_page_token, page_size=2
        )
        assert len(second.identifiers) == 1
        assert second.identifiers[0]["name"] == "t3"
        assert second.next_page_token is None
