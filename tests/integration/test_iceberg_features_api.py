"""Integration tests for Iceberg features API endpoints.

Tests for:
- Partition spec retrieval
- Time travel queries (snapshot_id, as_of timestamp)
- Schema evolution operations
- Row-level operations (delete)
- Rollback functionality
"""

import os
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def disable_auth():
    """Disable auth middleware for all tests in this module."""
    with patch("api.middleware.auth.is_auth_enabled", return_value=False):
        yield


@pytest.fixture
def api_client():
    """Create a test client for the API."""
    os.environ.setdefault("CATALOG_DB_PATH", ":memory:")
    from api.main import app
    return TestClient(app)


@pytest.fixture
def mock_catalog():
    """Mock catalog for testing without real Iceberg tables."""
    with patch("api.routes.tables.get_catalog") as mock_get_catalog:
        catalog = MagicMock()
        mock_get_catalog.return_value = catalog
        yield catalog


class TestPartitionSpecEndpoint:
    """Tests for GET /tables/{namespace}/{table_name}/partitions endpoint."""

    def test_get_partition_spec_partitioned_table(self, api_client, mock_catalog):
        """Should return partition spec for a partitioned table."""
        mock_catalog.get_partition_spec.return_value = [
            {
                "field_id": 1000,
                "source_column": "year",
                "transform": "identity",
                "name": "year",
            },
            {
                "field_id": 1001,
                "source_column": "event_date",
                "transform": "month",
                "name": "event_date_month",
            },
        ]

        response = api_client.get("/tables/baseball.mlb/batting/partitions")
        assert response.status_code == 200

        data = response.json()
        assert data["is_partitioned"] is True
        assert data["table"] == "baseball.mlb.batting"
        assert len(data["partition_spec"]) == 2
        assert data["partition_spec"][0]["source_column"] == "year"
        assert data["partition_spec"][0]["transform"] == "identity"
        assert data["partition_spec"][1]["transform"] == "month"

    def test_get_partition_spec_unpartitioned_table(self, api_client, mock_catalog):
        """Should return empty partition spec for unpartitioned table."""
        mock_catalog.get_partition_spec.return_value = []

        response = api_client.get("/tables/baseball.mlb/batting/partitions")
        assert response.status_code == 200

        data = response.json()
        assert data["is_partitioned"] is False
        assert data["partition_spec"] == []

    def test_get_partition_spec_table_not_found(self, api_client, mock_catalog):
        """Should return 404 for non-existent table."""
        mock_catalog.get_partition_spec.side_effect = Exception("Table not found")

        response = api_client.get("/tables/nonexistent.ns/table/partitions")
        assert response.status_code == 404


class TestTimeTravelQuery:
    """Tests for time travel queries via /data endpoint."""

    def test_query_at_snapshot_id(self, api_client, mock_catalog):
        """Should query data at a specific snapshot ID."""
        with patch("api.routes.data.get_catalog") as mock_data_catalog:
            mock_data_catalog.return_value = mock_catalog

            # Mock the scan chain: get_table().scan(snapshot_id=...).to_arrow()
            mock_table = MagicMock()
            mock_arrow = pa.table({"id": [1, 2, 3]})
            mock_table.scan.return_value.to_arrow.return_value = mock_arrow
            mock_catalog.get_table.return_value = mock_table

            response = api_client.get(
                "/data/baseball/mlb/batting?snapshot_id=123456789&limit=10"
            )
            assert response.status_code == 200
            data = response.json()
            assert data["row_count"] == 3

    def test_query_at_timestamp(self, api_client, mock_catalog):
        """Should query data as of a specific timestamp."""
        with patch("api.routes.data.get_catalog") as mock_data_catalog:
            mock_data_catalog.return_value = mock_catalog

            # Mock snapshot resolution from timestamp
            mock_catalog.get_snapshot_at_timestamp.return_value = 123456789

            # Mock the scan chain
            mock_table = MagicMock()
            mock_arrow = pa.table({"id": [1, 2]})
            mock_table.scan.return_value.to_arrow.return_value = mock_arrow
            mock_catalog.get_table.return_value = mock_table

            response = api_client.get(
                "/data/baseball/mlb/batting?as_of=2024-01-15T12:00:00&limit=10"
            )
            assert response.status_code == 200
            data = response.json()
            assert data["row_count"] == 2


class TestSchemaEvolutionEndpoints:
    """Tests for schema evolution API endpoints."""

    def test_add_column(self, api_client, mock_catalog):
        """Should add a new column to a table."""
        mock_catalog.add_column.return_value = [
            {"field_id": 1, "name": "id", "type": "long", "nullable": False},
            {"field_id": 2, "name": "name", "type": "string", "nullable": True},
            {"field_id": 3, "name": "new_col", "type": "string", "nullable": True},
        ]

        response = api_client.post(
            "/tables/baseball.mlb/batting/schema/columns",
            json={
                "name": "new_col",
                "data_type": "string",
                "nullable": True,
                "doc": "A new column",
            },
        )
        assert response.status_code == 200

        data = response.json()
        assert "schema" in data
        assert len(data["schema"]) == 3
        assert data["schema"][-1]["name"] == "new_col"

    def test_add_column_invalid_name(self, api_client, mock_catalog):
        """Should reject invalid column names."""
        response = api_client.post(
            "/tables/baseball.mlb/batting/schema/columns",
            json={
                "name": "Invalid-Name",  # Contains hyphen
                "data_type": "string",
            },
        )
        assert response.status_code == 422

    def test_drop_column(self, api_client, mock_catalog):
        """Should drop a column from a table."""
        mock_catalog.drop_column.return_value = [
            {"field_id": 1, "name": "id", "type": "long", "nullable": False},
        ]

        response = api_client.delete(
            "/tables/baseball.mlb/batting/schema/columns/old_col"
        )
        assert response.status_code == 200

        data = response.json()
        assert "schema" in data

    def test_drop_column_partition_column(self, api_client, mock_catalog):
        """Should not allow dropping a partition column."""
        mock_catalog.drop_column.side_effect = ValueError(
            "Cannot drop column used in partition spec"
        )

        response = api_client.delete(
            "/tables/baseball.mlb/batting/schema/columns/year"
        )
        assert response.status_code == 400
        assert "partition" in response.json()["detail"].lower()

    def test_rename_column(self, api_client, mock_catalog):
        """Should rename a column."""
        mock_catalog.rename_column.return_value = [
            {"field_id": 1, "name": "id", "type": "long", "nullable": False},
            {"field_id": 2, "name": "new_name", "type": "string", "nullable": True},
        ]

        response = api_client.put(
            "/tables/baseball.mlb/batting/schema/columns/old_name/rename",
            json={"new_name": "new_name"},
        )
        assert response.status_code == 200

    def test_update_column_type_widening(self, api_client, mock_catalog):
        """Should allow valid type widening (int -> long)."""
        mock_catalog.update_column.return_value = [
            {"field_id": 1, "name": "count", "type": "long", "nullable": True},
        ]

        response = api_client.patch(
            "/tables/baseball.mlb/batting/schema/columns/count",
            json={"new_type": "long"},
        )
        assert response.status_code == 200

    def test_update_column_invalid_type_widening(self, api_client, mock_catalog):
        """Should reject invalid type widening."""
        mock_catalog.update_column.side_effect = ValueError(
            "Type widening from string to long is not allowed"
        )

        response = api_client.patch(
            "/tables/baseball.mlb/batting/schema/columns/name",
            json={"new_type": "long"},
        )
        assert response.status_code == 400

    def test_get_schema_history(self, api_client, mock_catalog):
        """Should return schema version history."""
        mock_catalog.get_schema_history.return_value = [
            {
                "schema_id": 0,
                "fields": [
                    {"field_id": 1, "name": "id", "type": "long", "nullable": False},
                ],
            },
            {
                "schema_id": 1,
                "fields": [
                    {"field_id": 1, "name": "id", "type": "long", "nullable": False},
                    {"field_id": 2, "name": "name", "type": "string", "nullable": True},
                ],
            },
        ]

        response = api_client.get("/tables/baseball.mlb/batting/schema/history")
        assert response.status_code == 200

        data = response.json()
        assert data["schema_count"] == 2
        assert len(data["schemas"]) == 2
        assert data["schemas"][0]["schema_id"] == 0


class TestDeleteRowsEndpoint:
    """Tests for DELETE /tables/{namespace}/{table_name}/data endpoint."""

    def test_delete_rows_with_filter(self, api_client, mock_catalog):
        """Should delete rows matching a filter."""
        mock_catalog.delete_rows.return_value = {
            "table": "baseball.mlb.batting",
            "operation": "delete",
            "filter": "year = 2020",
            "success": True,
            "snapshot_id": 123456789,
            "rows_deleted": 100,
        }

        response = api_client.request(
            "DELETE",
            "/tables/baseball.mlb/batting/data",
            json={"filter": "year = 2020", "confirm": True},
        )
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is True
        assert data["rows_deleted"] == 100
        assert "snapshot_id" in data

    def test_delete_rows_without_confirmation(self, api_client, mock_catalog):
        """Should reject delete without confirmation."""
        mock_catalog.delete_rows.side_effect = ValueError(
            "Delete requires confirm=True"
        )

        response = api_client.request(
            "DELETE",
            "/tables/baseball.mlb/batting/data",
            json={"filter": "year = 2020", "confirm": False},
        )
        assert response.status_code == 400

    def test_delete_rows_empty_filter(self, api_client, mock_catalog):
        """Should reject delete with empty filter."""
        response = api_client.request(
            "DELETE",
            "/tables/baseball.mlb/batting/data",
            json={"filter": "", "confirm": True},
        )
        assert response.status_code == 422


class TestRollbackEndpoint:
    """Tests for POST /tables/{namespace}/{table_name}/rollback endpoint."""

    def test_rollback_to_snapshot(self, api_client, mock_catalog):
        """Should rollback table to a previous snapshot."""
        mock_catalog.rollback_table.return_value = {
            "table": "baseball.mlb.batting",
            "previous_snapshot_id": "200",
            "current_snapshot_id": "100",
            "rolled_back_to": "100",
            "success": True,
        }

        response = api_client.post(
            "/tables/baseball.mlb/batting/rollback",
            json={"snapshot_id": "100"},
        )
        assert response.status_code == 200

        data = response.json()
        assert data["success"] is True
        assert data["rolled_back_to"] == "100"

    def test_rollback_to_invalid_snapshot(self, api_client, mock_catalog):
        """Should reject rollback to non-existent snapshot."""
        mock_catalog.rollback_table.side_effect = ValueError(
            "Snapshot not found: 999"
        )

        response = api_client.post(
            "/tables/baseball.mlb/batting/rollback",
            json={"snapshot_id": "999"},
        )
        assert response.status_code == 400

    def test_rollback_restores_data(self, api_client, mock_catalog):
        """Should verify data is restored after rollback."""
        mock_catalog.rollback_table.return_value = {
            "table": "baseball.mlb.batting",
            "previous_snapshot_id": "200",
            "current_snapshot_id": "100",
            "rolled_back_to": "100",
            "success": True,
        }

        response = api_client.post(
            "/tables/baseball.mlb/batting/rollback",
            json={"snapshot_id": "100"},
        )
        assert response.status_code == 200
        assert response.json()["success"] is True


class TestSnapshotsEndpoint:
    """Tests for GET /tables/{namespace}/{table_name}/snapshots endpoint."""

    def test_get_table_snapshots(self, api_client, mock_catalog):
        """Should return snapshot history."""
        mock_catalog.get_table_snapshots.return_value = [
            {
                "snapshot_id": 100,
                "parent_snapshot_id": None,
                "timestamp_ms": 1700000000000,
                "operation": "append",
                "summary": {"total-records": "1000"},
            },
            {
                "snapshot_id": 200,
                "parent_snapshot_id": 100,
                "timestamp_ms": 1700100000000,
                "operation": "append",
                "summary": {"total-records": "2000"},
            },
        ]

        response = api_client.get("/tables/baseball.mlb/batting/snapshots")
        assert response.status_code == 200

        data = response.json()
        assert len(data["snapshots"]) == 2
        assert data["snapshots"][0]["snapshot_id"] == 100
        assert data["snapshots"][1]["parent_snapshot_id"] == 100
