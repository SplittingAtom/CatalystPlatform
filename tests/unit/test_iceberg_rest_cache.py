"""Unit tests for Iceberg REST Catalog performance optimizations.

Tests cover:
- Phase 1: Valkey response caching (hit, miss, invalidation, degradation)
- Phase 2: Snapshot filtering (all vs refs)
- Phase 3: loadTable dict responses (PyIceberg model serialization)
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
from tests.unit.iceberg_metadata_helpers import MetadataTable, metadata_dict


# =============================================================================
# Fixtures
# =============================================================================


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
    """Table double with real PyIceberg metadata: 3 snapshots, main -> 300."""
    return MetadataTable(metadata_dict("snapshotted"))


# =============================================================================
# Phase 1: Valkey Cache Tests
# =============================================================================


class TestValkeyCache:
    """Tests for cache helper functions in iceberg_rest routes."""

    def test_table_cache_key_format(self):
        from api.routes.iceberg_rest import _table_cache_key

        key = _table_cache_key("baseball.mlb", "batting", "all")
        assert key == "iceberg:table:v2:baseball.mlb:batting:all"

    def test_table_cache_key_refs_mode(self):
        from api.routes.iceberg_rest import _table_cache_key

        key = _table_cache_key("baseball.mlb", "batting", "refs")
        assert key == "iceberg:table:v2:baseball.mlb:batting:refs"

    @patch("core.iceberg_rest_cache.get_valkey_client")
    def test_get_cached_table_hit(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_client.get.return_value = '{"metadata-location":"s3://test"}'
        mock_get_valkey.return_value = mock_client

        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result == '{"metadata-location":"s3://test"}'

    @patch("core.iceberg_rest_cache.get_valkey_client")
    def test_get_cached_table_miss(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_client.get.return_value = None
        mock_get_valkey.return_value = mock_client

        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result is None

    @patch("core.iceberg_rest_cache.get_valkey_client")
    def test_get_cached_table_unavailable(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = False
        mock_get_valkey.return_value = mock_client

        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result is None

    @patch("core.iceberg_rest_cache.get_valkey_client")
    def test_get_cached_table_exception(self, mock_get_valkey):
        from api.routes.iceberg_rest import _get_cached_table

        mock_get_valkey.side_effect = RuntimeError("connection refused")
        result = _get_cached_table("iceberg:table:ns:tbl:all")
        assert result is None

    @patch("core.iceberg_rest_cache.get_valkey_client")
    def test_cache_table_sets_with_ttl(self, mock_get_valkey):
        from api.routes.iceberg_rest import TABLE_CACHE_TTL, _cache_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_get_valkey.return_value = mock_client

        _cache_table("iceberg:table:ns:tbl:all", '{"test": true}')

        mock_client.set.assert_called_once_with(
            "iceberg:table:ns:tbl:all", '{"test": true}', ex=TABLE_CACHE_TTL
        )

    @patch("core.iceberg_rest_cache.get_valkey_client")
    def test_cache_table_unavailable_noop(self, mock_get_valkey):
        from api.routes.iceberg_rest import _cache_table

        mock_client = MagicMock()
        mock_client.is_available.return_value = False
        mock_get_valkey.return_value = mock_client

        _cache_table("key", "value")
        mock_client.set.assert_not_called()

    @patch("core.iceberg_rest_cache.get_valkey_client")
    def test_invalidate_deletes_both_modes(self, mock_get_valkey):
        from api.routes.iceberg_rest import _invalidate_table_cache

        mock_client = MagicMock()
        mock_client.is_available.return_value = True
        mock_get_valkey.return_value = mock_client

        _invalidate_table_cache("baseball.mlb", "batting")

        mock_client.delete.assert_called_once_with(
            "iceberg:table:v2:baseball.mlb:batting:all",
            "iceberg:table:v2:baseball.mlb:batting:refs",
        )

    @patch("core.iceberg_rest_cache.get_valkey_client")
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
    """Tests for refs filtering applied to the dumped metadata dict."""

    @staticmethod
    def _dump(table):
        return table.metadata.model_dump(
            mode="json", by_alias=True, exclude_none=True
        )

    def test_refs_returns_only_referenced(self, adapter, fake_table):
        # Only snapshot 300 is referenced by "main" branch and current-snapshot-id
        md = self._dump(fake_table)
        snapshots = adapter._filter_snapshots_to_refs(md)
        assert len(snapshots) == 1
        assert snapshots[0]["snapshot-id"] == 300

    def test_refs_includes_multiple_refs(self, adapter):
        raw = metadata_dict("snapshotted")
        raw["refs"]["v1.0"] = {"snapshot-id": 100, "type": "tag"}
        md = self._dump(MetadataTable(raw))
        snapshots = adapter._filter_snapshots_to_refs(md)
        ids = {s["snapshot-id"] for s in snapshots}
        assert ids == {100, 300}

    def test_refs_with_no_refs(self, adapter):
        raw = metadata_dict("snapshotted")
        raw["refs"] = {}
        raw["current-snapshot-id"] = 200
        md = self._dump(MetadataTable(raw))
        snapshots = adapter._filter_snapshots_to_refs(md)
        assert len(snapshots) == 1
        assert snapshots[0]["snapshot-id"] == 200

    def test_no_snapshots_returns_empty(self, adapter):
        md = self._dump(MetadataTable(metadata_dict("base")))
        assert adapter._filter_snapshots_to_refs(md) == []

    def test_snapshot_dict_has_hyphenated_keys(self, adapter, fake_table):
        md = self._dump(fake_table)
        snap = md["snapshots"][2]  # snapshot 300
        assert "snapshot-id" in snap
        assert "timestamp-ms" in snap
        assert "parent-snapshot-id" in snap
        assert "sequence-number" in snap

    def test_snapshot_optional_fields_omitted(self, adapter, fake_table):
        # First snapshot has no parent
        md = self._dump(fake_table)
        snap = md["snapshots"][0]  # snapshot 100
        assert "parent-snapshot-id" not in snap


# =============================================================================
# Phase 3: loadTable Dict Response Tests
# =============================================================================


class TestLoadTableAsDict:
    """Tests for load_table_as_dict serializing via PyIceberg models."""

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

    def test_metadata_includes_logs(self, adapter, fake_table):
        """snapshot-log and metadata-log — never emitted by the old serializer."""
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(["test_ns"], "test_table")
        md = result["metadata"]

        assert md["snapshot-log"][0] == {
            "snapshot-id": 100,
            "timestamp-ms": 1700000000000,
        }
        assert md["metadata-log"][0]["timestamp-ms"] == 1700000000000

    def test_full_snapshot_summary_preserved(self, adapter, fake_table):
        """Summaries carry all stats keys, not just operation."""
        adapter.catalog.get_table.return_value = fake_table

        result = adapter.load_table_as_dict(["test_ns"], "test_table")
        summary = result["metadata"]["snapshots"][0]["summary"]

        assert summary["operation"] == "append"
        assert summary["added-data-files"] == "2"
        assert summary["added-records"] == "100"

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


class TestRouteModuleReExports:
    """The route module keeps its private names as aliases of the core
    implementation, so both sides invalidate the SAME cache. If these ever
    drift apart, a native write stops clearing the REST response cache."""

    def test_aliases_are_the_core_functions(self):
        from api.routes import iceberg_rest
        from core import iceberg_rest_cache

        assert iceberg_rest._table_cache_key is iceberg_rest_cache.table_cache_key
        assert iceberg_rest._get_cached_table is iceberg_rest_cache.get_cached_table
        assert iceberg_rest._cache_table is iceberg_rest_cache.cache_table
        assert iceberg_rest._invalidate_table_cache is iceberg_rest_cache.invalidate_table
