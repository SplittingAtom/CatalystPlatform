"""Integration tests for the Feature Store registry API (CAT-133/134/135).

FastAPI TestClient with the repository, catalog, Shield check, and event
publisher patched at the route module's seams — no external services.
"""

import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import psycopg2.errors
import pytest
from fastapi.testclient import TestClient

import api.routes.features as features_routes
from api.main import app
from core.feature_validation import FeatureValidationError
from models.features import ValidationWarning

NOW = datetime(2026, 7, 30, tzinfo=timezone.utc)
ENTITY_ID = str(uuid.uuid4())
VIEW_ID = str(uuid.uuid4())


def _entity_row(**overrides):
    row = {
        "id": ENTITY_ID,
        "name": "trip_location",
        "description": "Pickup location",
        "key_columns": ["vendor_id", "pulocation_id"],
        "created_by": "test@example.com",
        "created_at": NOW,
        "feature_view_count": 0,
    }
    row.update(overrides)
    return row


def _view_row(**overrides):
    row = {
        "id": VIEW_ID,
        "name": "trip_stats",
        "entity": "trip_location",
        "entity_id": ENTITY_ID,
        "key_columns": ["vendor_id", "pulocation_id"],
        "table_namespace": "nyc.taxi",
        "table_name": "yellowcab2022",
        "event_time_column": "tpep_pickup_datetime",
        "feature_columns": [{"name": "fare_amount", "description": None}],
        "ttl_seconds": 7_776_000,
        "description": None,
        "owner": "chris",
        "tags": [],
        "online_enabled": False,
        "created_at": NOW,
        "updated_at": NOW,
    }
    row.update(overrides)
    return row


@pytest.fixture(autouse=True)
def no_auth():
    with patch("api.middleware.auth.is_auth_enabled", return_value=False), \
         patch("api.middleware.permissions.is_auth_enabled", return_value=False):
        yield


@pytest.fixture(autouse=True)
def no_shield():
    with patch.object(features_routes, "_check_table_read_access"):
        yield


@pytest.fixture
def repo():
    mock_repo = MagicMock()
    with patch.object(features_routes, "get_repository", return_value=mock_repo):
        yield mock_repo


@pytest.fixture(autouse=True)
def events():
    with patch.object(features_routes, "publish_feature_event") as mock_publish:
        yield mock_publish


@pytest.fixture(autouse=True)
def catalog():
    mock_catalog = MagicMock()
    original = features_routes._catalog
    features_routes.set_catalog(mock_catalog)
    try:
        yield mock_catalog
    finally:
        features_routes.set_catalog(original)


@pytest.fixture
def client():
    return TestClient(app)


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


class TestEntities:
    def test_create_composite_entity(self, client, repo, events):
        repo.create_entity.return_value = _entity_row()
        resp = client.post(
            "/features/entities",
            json={
                "name": "trip_location",
                "description": "Pickup location",
                "key_columns": ["vendor_id", "pulocation_id"],
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["key_columns"] == ["vendor_id", "pulocation_id"]
        events.assert_called_once()
        assert events.call_args.kwargs["event_type"] == "feature.entity.created"

    def test_create_entity_requires_key_columns(self, client, repo):
        resp = client.post(
            "/features/entities", json={"name": "empty", "key_columns": []}
        )
        assert resp.status_code == 422

    def test_create_entity_rejects_bad_name(self, client, repo):
        resp = client.post(
            "/features/entities", json={"name": "Bad Name!", "key_columns": ["id"]}
        )
        assert resp.status_code == 422

    def test_create_duplicate_entity_409(self, client, repo):
        repo.create_entity.side_effect = psycopg2.errors.UniqueViolation()
        resp = client.post(
            "/features/entities", json={"name": "dup", "key_columns": ["id"]}
        )
        assert resp.status_code == 409

    def test_get_entity_detail_includes_views(self, client, repo):
        repo.get_entity_detail.return_value = {
            "entity": _entity_row(feature_view_count=1),
            "views": [_view_row()],
            "datasets": [],
        }
        resp = client.get("/features/entities/trip_location")
        assert resp.status_code == 200
        body = resp.json()
        assert body["feature_views"][0]["name"] == "trip_stats"
        assert body["feature_views"][0]["feature_column_names"] == ["fare_amount"]
        assert body["training_datasets"] == []

    def test_get_missing_entity_404(self, client, repo):
        repo.get_entity_detail.return_value = None
        assert client.get("/features/entities/nope").status_code == 404

    def test_delete_entity_with_views_409(self, client, repo):
        repo.delete_entity.side_effect = ValueError("entity has views")
        assert client.delete("/features/entities/used").status_code == 409

    def test_spec_literal_mount(self, client, repo):
        repo.list_entities.return_value = [_entity_row()]
        assert client.get("/api/v1/features/entities").status_code == 200


# ---------------------------------------------------------------------------
# Feature views
# ---------------------------------------------------------------------------


VIEW_CREATE_BODY = {
    "name": "trip_stats",
    "entity": "trip_location",
    "table": {"namespace": "nyc.taxi", "name": "yellowcab2022"},
    "event_time_column": "tpep_pickup_datetime",
    "feature_columns": [{"name": "fare_amount"}],
    "ttl_days": 90,
    "owner": "chris",
}


class TestFeatureViews:
    def test_create_view_happy_path(self, client, repo, events):
        repo.get_entity.return_value = _entity_row()
        repo.create_view.return_value = _view_row()
        with patch.object(features_routes, "validate_feature_view", return_value=[]), \
             patch.object(features_routes, "_project", return_value=None) as project:
            resp = client.post("/features/views", json=VIEW_CREATE_BODY)
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["view"]["name"] == "trip_stats"
        assert body["view"]["ttl_seconds"] == 7_776_000
        assert body["warnings"] == []
        project.assert_called_once()
        assert events.call_args.kwargs["event_type"] == "feature.view.created"
        # ttl_days converted to seconds on the way in
        assert repo.create_view.call_args.kwargs["ttl_seconds"] == 90 * 86_400

    def test_create_view_missing_entity_400(self, client, repo):
        repo.get_entity.return_value = None
        resp = client.post("/features/views", json=VIEW_CREATE_BODY)
        assert resp.status_code == 400
        assert "does not exist" in resp.json()["detail"]

    def test_create_view_validation_errors_400(self, client, repo, events):
        repo.get_entity.return_value = _entity_row()
        with patch.object(
            features_routes,
            "validate_feature_view",
            side_effect=FeatureValidationError(
                ["feature column 'ghost' does not exist on the table"]
            ),
        ):
            resp = client.post("/features/views", json=VIEW_CREATE_BODY)
        assert resp.status_code == 400
        assert resp.json()["detail"]["errors"] == [
            "feature column 'ghost' does not exist on the table"
        ]
        repo.create_view.assert_not_called()
        events.assert_not_called()

    def test_create_view_warns_but_creates(self, client, repo, events):
        repo.get_entity.return_value = _entity_row()
        repo.create_view.return_value = _view_row(ttl_seconds=None)
        warning = ValidationWarning(code="static_event_time", message="looks static")
        with patch.object(features_routes, "validate_feature_view", return_value=[warning]), \
             patch.object(features_routes, "_project", return_value=None):
            resp = client.post(
                "/features/views", json={**VIEW_CREATE_BODY, "ttl_days": None}
            )
        assert resp.status_code == 201
        assert [w["code"] for w in resp.json()["warnings"]] == ["static_event_time"]
        assert events.call_args.kwargs["data"]["warnings"] == ["static_event_time"]

    def test_list_views_by_table(self, client, repo):
        repo.list_views.return_value = [_view_row()]
        resp = client.get("/features/views", params={"table": "nyc.taxi.yellowcab2022"})
        assert resp.status_code == 200
        repo.list_views.assert_called_once_with(
            entity=None, table_namespace="nyc.taxi", table_name="yellowcab2022"
        )

    def test_list_views_bad_table_param_400(self, client, repo):
        assert client.get("/features/views", params={"table": "junk"}).status_code == 400

    def test_get_view_detail(self, client, repo):
        repo.get_view.return_value = _view_row()
        repo.count_training_datasets_using_view.return_value = 0
        resp = client.get("/features/views/trip_stats")
        assert resp.status_code == 200
        assert resp.json()["used_by_training_datasets"] == 0
        assert resp.json()["freshness"] is None

    def test_patch_view_revalidates_and_reprojects(self, client, repo, events):
        repo.get_view.return_value = _view_row()
        repo.update_view.return_value = _view_row(
            feature_columns=[{"name": "tip_amount", "description": None}]
        )
        with patch.object(features_routes, "validate_feature_view", return_value=[]) as validate, \
             patch.object(features_routes, "_project", return_value=None) as project:
            resp = client.patch(
                "/features/views/trip_stats",
                json={"feature_columns": [{"name": "tip_amount"}]},
            )
        assert resp.status_code == 200, resp.text
        validate.assert_called_once()
        project.assert_called_once()
        assert events.call_args.kwargs["event_type"] == "feature.view.updated"

    def test_patch_metadata_only_skips_revalidation(self, client, repo):
        repo.get_view.return_value = _view_row()
        repo.update_view.return_value = _view_row(description="new")
        with patch.object(features_routes, "validate_feature_view") as validate, \
             patch.object(features_routes, "_project", return_value=None):
            resp = client.patch(
                "/features/views/trip_stats", json={"description": "new"}
            )
        assert resp.status_code == 200
        validate.assert_not_called()

    def test_delete_view_clears_projection_and_emits(self, client, repo, events):
        repo.delete_view.return_value = _view_row()
        with patch.object(features_routes, "clear_feature_view_projection") as clear:
            resp = client.delete("/features/views/trip_stats")
        assert resp.status_code == 204
        clear.assert_called_once()
        assert clear.call_args.args[1] == "nyc.taxi.yellowcab2022"
        assert events.call_args.kwargs["event_type"] == "feature.view.deleted"

    def test_delete_missing_view_404(self, client, repo):
        repo.delete_view.return_value = None
        assert client.delete("/features/views/nope").status_code == 404

    def test_badges(self, client, repo):
        repo.list_table_badges.return_value = [
            {
                "table_namespace": "nyc.taxi",
                "table_name": "yellowcab2022",
                "view_name": "trip_stats",
                "entity_name": "trip_location",
            }
        ]
        resp = client.get("/features/badges")
        assert resp.status_code == 200
        assert resp.json()["badges"][0]["table"] == "nyc.taxi.yellowcab2022"
