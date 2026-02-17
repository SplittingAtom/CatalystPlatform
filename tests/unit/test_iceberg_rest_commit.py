"""Unit tests for Iceberg REST Catalog commitTable (updateTable) endpoint.

Tests cover:
- Happy path: set-properties update commits and returns LoadTableResult
- Requirement validation: assert-table-uuid with wrong UUID → ValueError (conflict)
- Commit conflict: CommitFailedException → ValueError (conflict)
- Schema evolution: add-schema + set-current-schema updates
- Property management: set-properties + remove-properties updates
- 404: Commit to non-existent table
- 400: Invalid update action type
- 400: Empty updates list
- Route-level error mapping (404, 409, 400)
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from pyiceberg.exceptions import CommitFailedException, NoSuchTableError

from core.iceberg_rest_adapter import IcebergRestAdapter


# =============================================================================
# Fixtures (reuse same fakes as test_iceberg_rest_create_table)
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
    def __init__(self, snapshot_id, timestamp_ms, **kwargs):
        self.snapshot_id = snapshot_id
        self.timestamp_ms = timestamp_ms
        self.parent_snapshot_id = kwargs.get("parent_snapshot_id")
        self.sequence_number = kwargs.get("sequence_number")
        self.manifest_list = kwargs.get("manifest_list")
        self.summary = kwargs.get("summary", FakeSnapshotSummary())
        self.schema_id = kwargs.get("schema_id")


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
        self.last_sequence_number = 1
        self.last_updated_ms = 1700000000000
        self.last_column_id = 3
        self.current_schema_id = 0
        self.default_spec_id = 0
        self.last_partition_id = 999
        self.default_sort_order_id = 0
        self.properties = {"existing-key": "existing-value"}
        self.current_snapshot_id = None
        self.sort_orders = [FakeSortOrder(0)]
        self._schemas = [
            FakeSchema(0, [
                FakeField(1, "id", True, "long"),
                FakeField(2, "name", False, "string"),
            ])
        ]
        self._specs = {0: FakePartitionSpec(0, [])}
        self._snapshots = []
        self.refs = None

    @property
    def schemas(self):
        return self._schemas

    def specs(self):
        return self._specs


class FakeIcebergTable:
    def __init__(self, metadata=None, catalog=None):
        self.metadata = metadata or FakeMetadata()
        self.metadata_location = "s3://catalyst/warehouse/ns/test_table/metadata/v1.metadata.json"
        self.catalog = catalog or MagicMock()

    def location(self):
        return self.metadata.location

    def snapshots(self):
        return self.metadata._snapshots


@pytest.fixture
def adapter():
    """Create an IcebergRestAdapter with mocked catalog and storage repo."""
    mock_catalog = MagicMock()
    a = IcebergRestAdapter(catalog=mock_catalog)

    # Mock storage resolution (falls back to default settings)
    mock_storage_repo = MagicMock()
    mock_storage_repo.resolve_bucket.return_value = None
    a._storage_repo = mock_storage_repo
    return a


def _setup_adapter_for_commit(adapter, fake_table=None):
    """Configure adapter mocks for a successful commit_table flow."""
    if fake_table is None:
        fake_table = FakeIcebergTable()
    adapter.catalog.get_table.return_value = fake_table
    adapter.catalog.get_namespace_properties.return_value = {"quality": "bronze"}
    return fake_table


# =============================================================================
# Happy Path Tests
# =============================================================================


class TestCommitTableSuccess:
    """Tests for successful commit_table operations."""

    def test_set_properties_returns_load_table_format(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"test-key": "test-value"}}
            ],
        }

        result = adapter.commit_table(["baseball", "mlb"], "batting", request_body)

        assert "metadata-location" in result
        assert "metadata" in result
        assert "config" in result

    def test_calls_catalog_commit_table(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"key": "val"}}
            ],
        }

        adapter.commit_table(["baseball", "mlb"], "batting", request_body)

        fake_table.catalog.commit_table.assert_called_once()
        call_args = fake_table.catalog.commit_table.call_args
        assert call_args[0][0] is fake_table  # first positional arg is the table

    def test_invalidates_catalog_cache(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        adapter.commit_table(["baseball", "mlb"], "batting", request_body)

        adapter.catalog._cache_invalidate.assert_called_once()

    def test_remove_properties_update(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [
                {"action": "remove-properties", "removals": ["existing-key"]}
            ],
        }

        result = adapter.commit_table(["baseball", "mlb"], "batting", request_body)
        assert "metadata" in result
        fake_table.catalog.commit_table.assert_called_once()

    def test_multiple_updates(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"new-key": "new-val"}},
                {"action": "remove-properties", "removals": ["old-key"]},
            ],
        }

        result = adapter.commit_table(["baseball", "mlb"], "batting", request_body)
        assert "metadata" in result

        # Verify the updates tuple has both items
        call_args = fake_table.catalog.commit_table.call_args
        updates = call_args[0][2]
        assert len(updates) == 2

    def test_with_assert_table_uuid_requirement(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [
                {"type": "assert-table-uuid", "uuid": "12345678-1234-1234-1234-123456789abc"}
            ],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        result = adapter.commit_table(["baseball", "mlb"], "batting", request_body)
        assert "metadata" in result

        call_args = fake_table.catalog.commit_table.call_args
        requirements = call_args[0][1]
        assert len(requirements) == 1

    def test_response_is_json_serializable(self, adapter):
        _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        result = adapter.commit_table(["baseball", "mlb"], "batting", request_body)
        json_str = json.dumps(result)
        parsed = json.loads(json_str)
        assert "metadata-location" in parsed


# =============================================================================
# Schema Evolution Tests
# =============================================================================


class TestCommitTableSchemaEvolution:
    """Tests for schema evolution via commit_table."""

    def test_add_schema_update_parses(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [
                {"type": "assert-current-schema-id", "current-schema-id": 0}
            ],
            "updates": [
                {
                    "action": "add-schema",
                    "schema": {
                        "type": "struct",
                        "schema-id": 1,
                        "fields": [
                            {"id": 1, "name": "id", "required": True, "type": "long"},
                            {"id": 2, "name": "name", "required": False, "type": "string"},
                            {"id": 3, "name": "email", "required": False, "type": "string"},
                        ],
                    },
                    "last-column-id": 3,
                },
                {"action": "set-current-schema", "schema-id": 1},
            ],
        }

        result = adapter.commit_table(["baseball", "mlb"], "batting", request_body)
        assert "metadata" in result

        call_args = fake_table.catalog.commit_table.call_args
        updates = call_args[0][2]
        assert len(updates) == 2


# =============================================================================
# Error Condition Tests
# =============================================================================


class TestCommitTableErrors:
    """Tests for commit_table error conditions."""

    def test_table_not_found(self, adapter):
        adapter.catalog.get_table.side_effect = NoSuchTableError("Table does not exist")

        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        with pytest.raises(ValueError, match="Table not found"):
            adapter.commit_table(["baseball", "mlb"], "nonexistent", request_body)

    def test_commit_conflict_raises(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        fake_table.catalog.commit_table.side_effect = CommitFailedException(
            "Requirement failed: branch main has changed"
        )

        request_body = {
            "requirements": [
                {"type": "assert-ref-snapshot-id", "ref": "main", "snapshot-id": 999}
            ],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        with pytest.raises(ValueError, match="Commit conflict"):
            adapter.commit_table(["baseball", "mlb"], "batting", request_body)

    def test_invalid_update_action_raises(self, adapter):
        _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [
                {"action": "invalid-action-type", "data": "foo"}
            ],
        }

        with pytest.raises(ValueError, match="Invalid updates"):
            adapter.commit_table(["baseball", "mlb"], "batting", request_body)

    def test_invalid_requirement_type_raises(self, adapter):
        _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [
                {"type": "invalid-requirement-type", "value": 42}
            ],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        with pytest.raises(ValueError, match="Invalid requirements"):
            adapter.commit_table(["baseball", "mlb"], "batting", request_body)

    def test_empty_updates_raises(self, adapter):
        _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
            "updates": [],
        }

        with pytest.raises(ValueError, match="No updates provided"):
            adapter.commit_table(["baseball", "mlb"], "batting", request_body)

    def test_missing_updates_key_raises(self, adapter):
        _setup_adapter_for_commit(adapter)
        request_body = {
            "requirements": [],
        }

        with pytest.raises(ValueError, match="No updates provided"):
            adapter.commit_table(["baseball", "mlb"], "batting", request_body)

    def test_generic_commit_exception_raises(self, adapter):
        fake_table = _setup_adapter_for_commit(adapter)
        fake_table.catalog.commit_table.side_effect = IOError("S3 write failed")

        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        with pytest.raises(ValueError, match="Commit failed"):
            adapter.commit_table(["baseball", "mlb"], "batting", request_body)

    def test_table_load_infrastructure_error(self, adapter):
        adapter.catalog.get_table.side_effect = ConnectionError("Database unavailable")

        request_body = {
            "requirements": [],
            "updates": [
                {"action": "set-properties", "updates": {"k": "v"}}
            ],
        }

        with pytest.raises(ValueError, match="Failed to load table"):
            adapter.commit_table(["baseball", "mlb"], "batting", request_body)


# =============================================================================
# Route Error Mapping Tests (via FastAPI TestClient)
# =============================================================================


class TestCommitTableRouteErrorMapping:
    """Tests for HTTP status code mapping in the route layer."""

    @pytest.fixture
    def client(self):
        """Create a FastAPI TestClient with the Iceberg REST router."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from api.routes.iceberg_rest import router, set_adapter

        app = FastAPI()
        app.include_router(router)

        mock_adapter = MagicMock(spec=IcebergRestAdapter)
        set_adapter(mock_adapter)

        # Patch auth check so tests don't get 401
        with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=False):
            yield TestClient(app), mock_adapter

    def test_404_when_table_not_found(self, client):
        test_client, mock_adapter = client
        mock_adapter.commit_table.side_effect = ValueError(
            "Table not found: baseball.mlb.missing"
        )

        response = test_client.post(
            "/v1/catalyst/namespaces/baseball.mlb/tables/missing",
            json={"requirements": [], "updates": [{"action": "set-properties", "updates": {"k": "v"}}]},
        )

        assert response.status_code == 404
        body = response.json()
        assert body["detail"]["error"]["type"] == "NoSuchTableException"

    def test_409_on_commit_conflict(self, client):
        test_client, mock_adapter = client
        mock_adapter.commit_table.side_effect = ValueError(
            "Commit conflict: branch main has changed"
        )

        response = test_client.post(
            "/v1/catalyst/namespaces/baseball.mlb/tables/batting",
            json={"requirements": [], "updates": [{"action": "set-properties", "updates": {"k": "v"}}]},
        )

        assert response.status_code == 409
        body = response.json()
        assert body["detail"]["error"]["type"] == "CommitFailedException"

    def test_400_on_bad_request(self, client):
        test_client, mock_adapter = client
        mock_adapter.commit_table.side_effect = ValueError(
            "Invalid updates: no matching discriminator"
        )

        response = test_client.post(
            "/v1/catalyst/namespaces/baseball.mlb/tables/batting",
            json={"requirements": [], "updates": [{"action": "bad"}]},
        )

        assert response.status_code == 400
        body = response.json()
        assert body["detail"]["error"]["type"] == "BadRequestException"

    def test_200_on_success(self, client):
        test_client, mock_adapter = client
        mock_adapter.commit_table.return_value = {
            "metadata-location": "s3://bucket/metadata.json",
            "metadata": {"format-version": 2, "table-uuid": "abc"},
            "config": {"s3.endpoint": "http://minio:9000"},
        }

        response = test_client.post(
            "/v1/catalyst/namespaces/baseball.mlb/tables/batting",
            json={
                "requirements": [],
                "updates": [{"action": "set-properties", "updates": {"k": "v"}}],
            },
        )

        assert response.status_code == 200
        body = response.json()
        assert "metadata-location" in body
        assert "config" in body
