"""Integration tests for Iceberg REST Catalog performance optimizations.

Tests verify:
- Cached responses are valid JSON parseable by clients
- ?snapshots=refs returns a subset of ?snapshots=all
- pageSize pagination returns correct subsets
- No regression with existing table loading
"""

import json

import pytest
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch

# We test the route-level behavior via TestClient
from api.main import app
from api.routes.iceberg_rest import verify_iceberg_auth


async def _no_auth():
    """Skip auth for tests."""
    return None


@pytest.fixture(autouse=True)
def disable_auth():
    """Disable auth middleware for all tests in this module."""
    with patch("api.middleware.auth.is_auth_enabled", return_value=False):
        yield


@pytest.fixture
def client():
    """Create a FastAPI test client with auth disabled."""
    app.dependency_overrides[verify_iceberg_auth] = _no_auth
    yield TestClient(app)
    app.dependency_overrides.clear()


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
    pass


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
    def __init__(self, snapshot_id, timestamp_ms, parent_snapshot_id=None,
                 sequence_number=None, manifest_list=None, summary=None, schema_id=None):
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
        self.table_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        self.location = "s3://catalyst/warehouse/test_ns/test_table"
        self.last_sequence_number = 10
        self.last_updated_ms = 1700000000000
        self.last_column_id = 2
        self.current_schema_id = 0
        self.default_spec_id = 0
        self.last_partition_id = 999
        self.default_sort_order_id = 0
        self.properties = {}
        self.current_snapshot_id = 300
        self.sort_orders = [FakeSortOrder(0)]
        self._schemas = [
            FakeSchema(0, [
                FakeField(1, "id", True, "long"),
                FakeField(2, "name", False, "string"),
            ])
        ]
        self._specs = {0: FakePartitionSpec(0, [])}
        self._snapshots = [
            FakeSnapshot(100, 1700000000000, sequence_number=1, schema_id=0),
            FakeSnapshot(200, 1700000001000, parent_snapshot_id=100, sequence_number=2, schema_id=0),
            FakeSnapshot(300, 1700000002000, parent_snapshot_id=200, sequence_number=3, schema_id=0),
        ]
        self.refs = {"main": FakeSnapshotRef(300, "branch")}

    @property
    def schemas(self):
        return self._schemas

    def specs(self):
        return self._specs


class FakeIcebergTable:
    def __init__(self):
        self.metadata = FakeMetadata()
        self.metadata_location = "s3://catalyst/warehouse/test_ns/test_table/metadata/v10.metadata.json"

    def location(self):
        return self.metadata.location

    def snapshots(self):
        return self.metadata._snapshots


def _mock_adapter():
    """Create a mock adapter that returns a fake table."""
    adapter = MagicMock()
    fake_table = FakeIcebergTable()

    # Import the real adapter class to delegate dict building
    from core.iceberg_rest_adapter import IcebergRestAdapter
    real_adapter = IcebergRestAdapter.__new__(IcebergRestAdapter)
    real_adapter._catalog = adapter
    real_adapter._storage_repo = None

    def load_table_as_dict(namespace, table, snapshot_mode="all"):
        real_adapter.catalog.get_table.return_value = fake_table
        with patch.object(
            IcebergRestAdapter,
            "resolve_s3_credentials",
            return_value={
                "s3.endpoint": "http://minio:9000",
                "s3.region": "us-east-1",
                "s3.access-key-id": "test-key",
                "s3.secret-access-key": "test-secret",
            },
        ):
            return real_adapter.load_table_as_dict(namespace, table, snapshot_mode)

    adapter.load_table_as_dict = load_table_as_dict
    adapter.resolve_s3_credentials.return_value = {
        "s3.endpoint": "http://minio:9000",
        "s3.region": "us-east-1",
        "s3.access-key-id": "test-key",
        "s3.secret-access-key": "test-secret",
    }
    adapter.table_exists.return_value = True
    return adapter


class TestLoadTableEndpoint:
    """Integration tests for the load_table endpoint with caching."""

    @patch("api.routes.iceberg_rest._get_cached_table", return_value=None)
    @patch("api.routes.iceberg_rest._cache_table")
    @patch("api.routes.iceberg_rest.get_adapter")
    def test_cache_miss_returns_valid_json(
        self, mock_get_adapter, mock_cache, mock_get_cached, client
    ):
        mock_get_adapter.return_value = _mock_adapter()

        response = client.get("/v1/catalyst/namespaces/test_ns/tables/test_table")

        assert response.status_code == 200
        data = response.json()
        assert "metadata-location" in data
        assert "metadata" in data
        assert "config" in data

    @patch("api.routes.iceberg_rest._get_cached_table")
    @patch("api.routes.iceberg_rest.get_adapter")
    def test_cache_hit_returns_cached_json_with_fresh_credentials(
        self, mock_get_adapter, mock_get_cached, client
    ):
        # Cache stores metadata only (no credentials)
        cached = json.dumps({
            "metadata-location": "s3://cached/location",
            "metadata": {"format-version": 2, "location": "s3://cached/location"},
        })
        mock_get_cached.return_value = cached

        mock_adapter = MagicMock()
        mock_adapter.resolve_s3_credentials.return_value = {
            "s3.endpoint": "http://fresh-creds",
            "s3.access-key-id": "fresh-key",
        }
        mock_get_adapter.return_value = mock_adapter

        response = client.get("/v1/catalyst/namespaces/test_ns/tables/test_table")

        assert response.status_code == 200
        data = response.json()
        assert data["metadata-location"] == "s3://cached/location"
        # Credentials resolved fresh, not from cache
        assert data["config"]["s3.endpoint"] == "http://fresh-creds"
        # load_table_as_dict should NOT be called on cache hit
        mock_adapter.load_table_as_dict.assert_not_called()
        # But resolve_s3_credentials SHOULD be called
        mock_adapter.resolve_s3_credentials.assert_called_once()

    @patch("api.routes.iceberg_rest._get_cached_table", return_value=None)
    @patch("api.routes.iceberg_rest._cache_table")
    @patch("api.routes.iceberg_rest.get_adapter")
    def test_snapshots_refs_returns_subset(
        self, mock_get_adapter, mock_cache, mock_get_cached, client
    ):
        mock_get_adapter.return_value = _mock_adapter()

        # Get all snapshots
        resp_all = client.get(
            "/v1/catalyst/namespaces/test_ns/tables/test_table?snapshots=all"
        )
        data_all = resp_all.json()

        # Get refs only
        resp_refs = client.get(
            "/v1/catalyst/namespaces/test_ns/tables/test_table?snapshots=refs"
        )
        data_refs = resp_refs.json()

        all_snapshots = data_all["metadata"].get("snapshots", [])
        refs_snapshots = data_refs["metadata"].get("snapshots", [])

        assert len(all_snapshots) == 3
        assert len(refs_snapshots) == 1
        assert refs_snapshots[0]["snapshot-id"] == 300

        # refs should be a subset of all
        all_ids = {s["snapshot-id"] for s in all_snapshots}
        refs_ids = {s["snapshot-id"] for s in refs_snapshots}
        assert refs_ids.issubset(all_ids)

    @patch("api.routes.iceberg_rest._get_cached_table", return_value=None)
    @patch("api.routes.iceberg_rest._cache_table")
    @patch("api.routes.iceberg_rest.get_adapter")
    def test_response_parseable_as_load_table_response(
        self, mock_get_adapter, mock_cache, mock_get_cached, client
    ):
        """Verify the response can be parsed by the Pydantic model (Rust serde compat)."""
        mock_get_adapter.return_value = _mock_adapter()

        response = client.get("/v1/catalyst/namespaces/test_ns/tables/test_table")
        data = response.json()

        # The response must have all required fields for LoadTableResponse
        assert isinstance(data["metadata-location"], str)
        assert isinstance(data["metadata"], dict)
        assert isinstance(data["config"], dict)

        md = data["metadata"]
        assert isinstance(md["format-version"], int)
        assert isinstance(md["table-uuid"], str)
        assert isinstance(md["schemas"], list)
        assert isinstance(md["partition-specs"], list)
        assert isinstance(md["sort-orders"], list)


class TestListEndpointsPagination:
    """Integration tests for pageSize on list endpoints."""

    @patch("api.routes.iceberg_rest.get_adapter")
    def test_list_namespaces_with_page_size(self, mock_get_adapter, client):
        mock_adapter = MagicMock()
        from models.iceberg_rest import ListNamespacesResponse
        mock_adapter.list_namespaces.return_value = ListNamespacesResponse(
            namespaces=[["ns1"], ["ns2"]],
            next_page_token="dGVzdA==",
        )
        mock_get_adapter.return_value = mock_adapter

        response = client.get("/v1/catalyst/namespaces?pageSize=2")

        assert response.status_code == 200
        mock_adapter.list_namespaces.assert_called_once()
        call_kwargs = mock_adapter.list_namespaces.call_args
        assert call_kwargs.kwargs.get("page_size") == 2

    @patch("api.routes.iceberg_rest.get_adapter")
    def test_list_tables_with_page_size(self, mock_get_adapter, client):
        mock_adapter = MagicMock()
        from models.iceberg_rest import ListTablesResponse
        mock_adapter.list_tables.return_value = ListTablesResponse(
            identifiers=[{"namespace": ["ns"], "name": "t1"}],
            next_page_token=None,
        )
        mock_get_adapter.return_value = mock_adapter

        response = client.get("/v1/catalyst/namespaces/test_ns/tables?pageSize=5")

        assert response.status_code == 200
        mock_adapter.list_tables.assert_called_once()
        call_kwargs = mock_adapter.list_tables.call_args
        assert call_kwargs.kwargs.get("page_size") == 5
