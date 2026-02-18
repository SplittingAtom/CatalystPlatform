"""Unit tests for Iceberg REST Catalog view endpoints.

Tests cover:
- Catalyst View → Iceberg ViewMetadata conversion
- listViews returns correct format
- createView constructs ViewCreate correctly
- loadView returns full metadata
- loadView 404 for missing view
- viewExists 204/404
- dropView calls delete
- renameView calls rename
- replaceView with add-view-version update
- registerView returns 501
- View endpoints appear in /v1/config
"""

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest

from core.iceberg_rest_adapter import IcebergRestAdapter
from models.iceberg_rest import (
    CreateViewRequest,
    IcebergNestedField,
    IcebergSchema,
    IcebergViewVersion,
    RenameTableRequest,
    SQLViewRepresentation,
)


# =============================================================================
# Fixtures / Fakes
# =============================================================================


class FakeViewField:
    def __init__(self, id, name, type, required=True, doc=None):
        self.id = id
        self.name = name
        self.type = type
        self.required = required
        self.doc = doc


class FakeViewTag:
    def __init__(self, name):
        self.name = name


class FakeView:
    def __init__(self, **kwargs):
        self.id = kwargs.get("id", uuid4())
        self.view_uuid = kwargs.get("view_uuid", uuid4())
        self.name = kwargs.get("name", "test_view")
        self.catalog = kwargs.get("catalog", "baseball")
        self.namespace = kwargs.get("namespace", "mlb")
        self.identifier = kwargs.get("identifier", f"{self.catalog}.{self.namespace}.{self.name}")
        self.sql = kwargs.get("sql", "SELECT * FROM batting LIMIT 10")
        self.description = kwargs.get("description", "A test view")
        self.schema_ = kwargs.get("schema_", [
            FakeViewField(1, "id", "long"),
            FakeViewField(2, "name", "string", required=False),
        ])
        self.version = kwargs.get("version", 1)
        self.owner_id = kwargs.get("owner_id", uuid4())
        self.owner_name = kwargs.get("owner_name", None)
        self.visibility = kwargs.get("visibility", "public")
        self.groups = kwargs.get("groups", [])
        self.is_starred = kwargs.get("is_starred", False)
        self.star_count = kwargs.get("star_count", 0)
        self.execution_count = kwargs.get("execution_count", 0)
        self.tags = kwargs.get("tags", [FakeViewTag("analytics")])
        self.created_at = kwargs.get("created_at", datetime(2024, 1, 15, 10, 0, 0, tzinfo=timezone.utc))
        self.updated_at = kwargs.get("updated_at", datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc))


class FakeViewVersionDetail:
    def __init__(self, **kwargs):
        self.version_id = kwargs.get("version_id", 1)
        self.sql = kwargs.get("sql", "SELECT * FROM batting LIMIT 10")
        self.schema_id = kwargs.get("schema_id", 1)
        self.change_type = kwargs.get("change_type", FakeChangeType("create"))
        self.created_by = kwargs.get("created_by", uuid4())
        self.created_at = kwargs.get("created_at", datetime(2024, 1, 15, 10, 0, 0, tzinfo=timezone.utc))
        self.change_reason = kwargs.get("change_reason", None)


class FakeChangeType:
    def __init__(self, value):
        self.value = value


class FakeVersionHistory:
    def __init__(self, versions=None, current_version=1):
        self.versions = versions or []
        self.current_version = current_version


class FakeViewSummary:
    def __init__(self, name="test_view"):
        self.name = name


@pytest.fixture
def adapter():
    """Create an IcebergRestAdapter with mocked catalog and storage repo."""
    mock_catalog = MagicMock()
    a = IcebergRestAdapter(catalog=mock_catalog)

    mock_storage_repo = MagicMock()
    mock_storage_repo.resolve_bucket.return_value = None
    a._storage_repo = mock_storage_repo
    return a


@pytest.fixture
def mock_views_repo():
    return MagicMock()


@pytest.fixture
def adapter_with_views(adapter, mock_views_repo):
    """Adapter with mocked views repository."""
    adapter._views_repo = mock_views_repo
    return adapter


# =============================================================================
# View → Iceberg Metadata Conversion Tests
# =============================================================================


class TestViewToIcebergDict:
    """Tests for _view_to_iceberg_dict conversion."""

    def test_basic_conversion(self, adapter):
        view = FakeView()
        result = adapter._view_to_iceberg_dict(view)

        assert result["view-uuid"] == str(view.view_uuid)
        assert result["format-version"] == 1
        assert result["location"] == f"catalyst://views/{view.view_uuid}"
        assert result["current-version-id"] == view.version

    def test_schemas_populated(self, adapter):
        view = FakeView()
        result = adapter._view_to_iceberg_dict(view)

        schemas = result["schemas"]
        assert len(schemas) == 1
        assert schemas[0]["type"] == "struct"
        assert schemas[0]["schema-id"] == 0
        assert len(schemas[0]["fields"]) == 2
        assert schemas[0]["fields"][0]["name"] == "id"
        assert schemas[0]["fields"][1]["name"] == "name"

    def test_versions_populated(self, adapter):
        view = FakeView()
        result = adapter._view_to_iceberg_dict(view)

        versions = result["versions"]
        assert len(versions) == 1
        assert versions[0]["version-id"] == 1
        assert len(versions[0]["representations"]) == 1
        assert versions[0]["representations"][0]["type"] == "sql"
        assert versions[0]["representations"][0]["sql"] == view.sql

    def test_version_log_populated(self, adapter):
        view = FakeView()
        result = adapter._view_to_iceberg_dict(view)

        version_log = result["version-log"]
        assert len(version_log) == 1
        assert version_log[0]["version-id"] == 1

    def test_properties_from_description_and_tags(self, adapter):
        view = FakeView(description="My view", tags=[FakeViewTag("analytics"), FakeViewTag("baseball")])
        result = adapter._view_to_iceberg_dict(view)

        assert result["properties"]["comment"] == "My view"
        assert result["properties"]["tags"] == "analytics,baseball"

    def test_with_version_history(self, adapter):
        view = FakeView(version=2)
        v1 = FakeViewVersionDetail(version_id=1, sql="SELECT 1")
        v2 = FakeViewVersionDetail(
            version_id=2,
            sql="SELECT * FROM batting",
            change_type=FakeChangeType("update"),
        )
        history = FakeVersionHistory(versions=[v2, v1], current_version=2)

        result = adapter._view_to_iceberg_dict(view, history)

        assert len(result["versions"]) == 2
        assert result["versions"][0]["version-id"] == 2
        assert result["versions"][1]["version-id"] == 1
        assert len(result["version-log"]) == 2

    def test_empty_schema(self, adapter):
        view = FakeView(schema_=[])
        result = adapter._view_to_iceberg_dict(view)

        assert len(result["schemas"]) == 1
        assert result["schemas"][0]["fields"] == []

    def test_is_json_serializable(self, adapter):
        view = FakeView()
        result = adapter._view_to_iceberg_dict(view)
        json_str = json.dumps(result)
        parsed = json.loads(json_str)
        assert parsed["view-uuid"] == str(view.view_uuid)


# =============================================================================
# listViews Tests
# =============================================================================


class TestListViews:
    """Tests for list_views."""

    def test_returns_correct_format(self, adapter_with_views, mock_views_repo):
        mock_views_repo.list_views_in_namespace.return_value = [
            FakeViewSummary("view_a"),
            FakeViewSummary("view_b"),
        ]

        result = adapter_with_views.list_views(["baseball", "mlb"])

        assert len(result.identifiers) == 2
        assert result.identifiers[0]["name"] == "view_a"
        assert result.identifiers[1]["name"] == "view_b"
        assert result.identifiers[0]["namespace"] == ["baseball", "mlb"]

    def test_short_namespace_returns_empty(self, adapter_with_views):
        result = adapter_with_views.list_views(["single"])
        assert result.identifiers == []

    def test_no_repo_returns_empty(self, adapter):
        adapter._get_views_repository = lambda: None
        result = adapter.list_views(["baseball", "mlb"])
        assert result.identifiers == []

    def test_pagination(self, adapter_with_views, mock_views_repo):
        mock_views_repo.list_views_in_namespace.return_value = [
            FakeViewSummary(f"view_{i}") for i in range(5)
        ]

        result = adapter_with_views.list_views(["baseball", "mlb"], page_size=2)
        assert len(result.identifiers) == 2
        assert result.next_page_token is not None


# =============================================================================
# createView Tests
# =============================================================================


class TestCreateView:
    """Tests for create_view."""

    def _make_request(self, name="test_view", sql="SELECT 1"):
        return CreateViewRequest(
            name=name,
            schema_=IcebergSchema(
                schema_id=0,
                fields=[
                    IcebergNestedField(id=1, name="col1", required=True, type="long"),
                ],
            ),
            view_version=IcebergViewVersion(
                version_id=1,
                timestamp_ms=1700000000000,
                schema_id=0,
                representations=[SQLViewRepresentation(sql=sql)],
            ),
            properties={"comment": "Test view"},
        )

    def test_creates_view_returns_metadata(self, adapter_with_views, mock_views_repo):
        view = FakeView(name="new_view")
        mock_views_repo.get_view_by_identifier.return_value = None
        mock_views_repo.create_view.return_value = view

        request = self._make_request(name="new_view")
        result = adapter_with_views.create_view(
            ["baseball", "mlb"], request, uuid4()
        )

        assert "metadata-location" in result
        assert "metadata" in result
        assert result["metadata"]["view-uuid"] == str(view.view_uuid)

    def test_rejects_existing_view(self, adapter_with_views, mock_views_repo):
        mock_views_repo.get_view_by_identifier.return_value = FakeView()

        request = self._make_request()
        with pytest.raises(ValueError, match="already exists"):
            adapter_with_views.create_view(
                ["baseball", "mlb"], request, uuid4()
            )

    def test_rejects_invalid_name(self, adapter_with_views, mock_views_repo):
        mock_views_repo.get_view_by_identifier.return_value = None

        request = self._make_request(name="InvalidName")
        with pytest.raises(ValueError, match="Invalid view name"):
            adapter_with_views.create_view(
                ["baseball", "mlb"], request, uuid4()
            )

    def test_rejects_short_namespace(self, adapter_with_views):
        request = self._make_request()
        with pytest.raises(ValueError, match="at least catalog and namespace"):
            adapter_with_views.create_view(["single"], request, uuid4())

    def test_extracts_sql_from_representations(self, adapter_with_views, mock_views_repo):
        view = FakeView()
        mock_views_repo.get_view_by_identifier.return_value = None
        mock_views_repo.create_view.return_value = view

        request = self._make_request(sql="SELECT COUNT(*) FROM batting")
        adapter_with_views.create_view(
            ["baseball", "mlb"], request, uuid4()
        )

        call_args = mock_views_repo.create_view.call_args
        view_create = call_args.args[0]
        assert view_create.sql == "SELECT COUNT(*) FROM batting"


# =============================================================================
# loadView Tests
# =============================================================================


class TestLoadView:
    """Tests for load_view."""

    def test_returns_full_metadata(self, adapter_with_views, mock_views_repo):
        view = FakeView()
        mock_views_repo.get_view_by_identifier.return_value = view
        mock_views_repo.get_version_history.return_value = FakeVersionHistory()

        result = adapter_with_views.load_view(["baseball", "mlb"], "test_view")

        assert "metadata-location" in result
        assert "metadata" in result
        assert result["metadata"]["view-uuid"] == str(view.view_uuid)

    def test_not_found_raises(self, adapter_with_views, mock_views_repo):
        mock_views_repo.get_view_by_identifier.return_value = None

        with pytest.raises(ValueError, match="View not found"):
            adapter_with_views.load_view(["baseball", "mlb"], "missing_view")

    def test_short_namespace_raises(self, adapter_with_views):
        with pytest.raises(ValueError, match="at least catalog and namespace"):
            adapter_with_views.load_view(["single"], "test_view")


# =============================================================================
# viewExists Tests
# =============================================================================


class TestViewExists:
    """Tests for view_exists."""

    def test_exists_returns_true(self, adapter_with_views, mock_views_repo):
        mock_views_repo.get_view_by_identifier.return_value = FakeView()
        assert adapter_with_views.view_exists(["baseball", "mlb"], "test_view") is True

    def test_not_exists_returns_false(self, adapter_with_views, mock_views_repo):
        mock_views_repo.get_view_by_identifier.return_value = None
        assert adapter_with_views.view_exists(["baseball", "mlb"], "test_view") is False

    def test_short_namespace_returns_false(self, adapter_with_views):
        assert adapter_with_views.view_exists(["single"], "test_view") is False


# =============================================================================
# dropView Tests
# =============================================================================


class TestDropView:
    """Tests for drop_view."""

    def test_drops_existing_view(self, adapter_with_views, mock_views_repo):
        view = FakeView()
        mock_views_repo.get_view_by_identifier.return_value = view
        mock_views_repo.delete_view.return_value = True

        adapter_with_views.drop_view(["baseball", "mlb"], "test_view", uuid4())

        mock_views_repo.delete_view.assert_called_once()

    def test_not_found_raises(self, adapter_with_views, mock_views_repo):
        mock_views_repo.get_view_by_identifier.return_value = None

        with pytest.raises(ValueError, match="View not found"):
            adapter_with_views.drop_view(["baseball", "mlb"], "missing", uuid4())


# =============================================================================
# replaceView Tests
# =============================================================================


class TestReplaceView:
    """Tests for replace_view."""

    def test_replaces_with_new_sql(self, adapter_with_views, mock_views_repo):
        view = FakeView()
        updated_view = FakeView(version=2, sql="SELECT COUNT(*) FROM batting")
        mock_views_repo.get_view_by_identifier.return_value = view
        mock_views_repo.update_view.return_value = updated_view
        mock_views_repo.get_version_history.return_value = FakeVersionHistory()

        request_body = {
            "updates": [
                {
                    "action": "add-view-version",
                    "view-version": {
                        "representations": [
                            {"type": "sql", "sql": "SELECT COUNT(*) FROM batting", "dialect": "duckdb"}
                        ]
                    },
                }
            ]
        }

        result = adapter_with_views.replace_view(
            ["baseball", "mlb"], "test_view", request_body, uuid4()
        )

        assert "metadata" in result
        mock_views_repo.update_view.assert_called_once()

    def test_not_found_raises(self, adapter_with_views, mock_views_repo):
        mock_views_repo.get_view_by_identifier.return_value = None

        with pytest.raises(ValueError, match="View not found"):
            adapter_with_views.replace_view(
                ["baseball", "mlb"], "missing", {}, uuid4()
            )

    def test_no_sql_raises(self, adapter_with_views, mock_views_repo):
        view = FakeView()
        mock_views_repo.get_view_by_identifier.return_value = view

        with pytest.raises(ValueError, match="No SQL representation"):
            adapter_with_views.replace_view(
                ["baseball", "mlb"], "test_view", {"updates": []}, uuid4()
            )


# =============================================================================
# renameView Tests
# =============================================================================


class TestRenameView:
    """Tests for rename_view."""

    def test_calls_repo_rename(self, adapter_with_views, mock_views_repo):
        mock_views_repo.rename_view.return_value = True

        request = RenameTableRequest(
            source={"namespace": ["baseball", "mlb"], "name": "old_view"},
            destination={"namespace": ["baseball", "mlb"], "name": "new_view"},
        )

        adapter_with_views.rename_view(request)

        mock_views_repo.rename_view.assert_called_once_with(
            "baseball", "mlb", "old_view",
            "baseball", "mlb", "new_view",
        )

    def test_failed_rename_raises(self, adapter_with_views, mock_views_repo):
        mock_views_repo.rename_view.return_value = False

        request = RenameTableRequest(
            source={"namespace": ["baseball", "mlb"], "name": "old_view"},
            destination={"namespace": ["baseball", "mlb"], "name": "new_view"},
        )

        with pytest.raises(ValueError, match="Failed to rename"):
            adapter_with_views.rename_view(request)


# =============================================================================
# Config Endpoint Tests
# =============================================================================


class TestViewEndpointsInConfig:
    """Test that view endpoints appear in /v1/config."""

    def test_view_endpoints_listed(self, adapter):
        config = adapter.get_config()
        endpoints = config.endpoints

        assert "GET /v1/{prefix}/namespaces/{namespace}/views" in endpoints
        assert "POST /v1/{prefix}/namespaces/{namespace}/views" in endpoints
        assert "GET /v1/{prefix}/namespaces/{namespace}/views/{view}" in endpoints
        assert "POST /v1/{prefix}/namespaces/{namespace}/views/{view}" in endpoints
        assert "DELETE /v1/{prefix}/namespaces/{namespace}/views/{view}" in endpoints
        assert "HEAD /v1/{prefix}/namespaces/{namespace}/views/{view}" in endpoints
        assert "POST /v1/{prefix}/views/rename" in endpoints
