"""Integration tests for the training-dataset API (CAT-140).

TestClient with the repo/catalog/builder seams patched on the
feature_datasets route module (it binds its imports directly, so patches
target api.routes.feature_datasets, not api.routes.features).
"""

import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import api.routes.feature_datasets as ds_routes
from api.main import app
from core.feature_dataset_builder import DatasetBuildError

NOW = datetime(2026, 7, 30, tzinfo=timezone.utc)
DATASET_ID = str(uuid.uuid4())


def _dataset_row(**overrides):
    row = {
        "id": DATASET_ID,
        "name": "churn_training",
        "spine": {"type": "table", "identifier": "cat.ns.labels", "timestamp_column": "label_ts"},
        "feature_view_refs": [{"view_id": str(uuid.uuid4()), "view_name": "behavior", "columns": ["spend"]}],
        "snapshot_pins": {"cat.ns.behavior": 12345},
        "output": {"type": "iceberg", "namespace": "cat.out", "table": "churn_training"},
        "status": "ready",
        "row_count": 100,
        "error_message": None,
        "build_report": {"sql": "WITH spine AS (...)", "selected_columns": {}},
        "build_job_id": None,
        "created_by": "test@example.com",
        "created_at": NOW,
        "updated_at": NOW,
        "completed_at": NOW,
    }
    row.update(overrides)
    return row


CREATE_BODY = {
    "name": "churn_training",
    "spine": {"type": "table", "identifier": "cat.ns.labels", "timestamp_column": "label_ts"},
    "feature_views": [{"view": "behavior"}],
    "output": {"type": "iceberg", "namespace": "cat.out", "table": "churn_training"},
}


@pytest.fixture(autouse=True)
def no_auth():
    with patch("api.middleware.auth.is_auth_enabled", return_value=False), \
         patch("api.middleware.permissions.is_auth_enabled", return_value=False):
        yield


@pytest.fixture(autouse=True)
def no_shield():
    with patch.object(ds_routes, "_check_table_read_access"):
        yield


@pytest.fixture
def repo():
    mock_repo = MagicMock()
    with patch.object(ds_routes, "get_repository", return_value=mock_repo):
        yield mock_repo


@pytest.fixture
def catalog():
    mock_catalog = MagicMock()
    mock_catalog.table_exists.return_value = False
    with patch.object(ds_routes, "get_catalog", return_value=mock_catalog):
        yield mock_catalog


@pytest.fixture
def prepared():
    """Bypass view-spec resolution + SQL generation in _prepare_definition."""
    with patch.object(ds_routes, "build_view_specs", return_value=([], [{"view_id": "v", "view_name": "behavior", "columns": ["spend"]}])), \
         patch.object(ds_routes, "generate_pit_sql") as gen, \
         patch.object(ds_routes, "referenced_tables", return_value=["cat.ns.labels", "cat.ns.behavior"]):
        gen.return_value = MagicMock()
        yield


client = TestClient(app)


class TestCreate:
    def test_create_dispatches_build(self, repo, catalog, prepared):
        repo.create_dataset.return_value = _dataset_row(status="pending")
        repo.update_dataset.return_value = _dataset_row(status="pending")
        with patch.object(ds_routes, "_dispatch_build", return_value=None) as dispatch:
            response = client.post("/features/training-datasets", json=CREATE_BODY)
        assert response.status_code == 202, response.text
        assert dispatch.called
        assert response.json()["status"] == "pending"

    def test_create_conflicting_output_table_409(self, repo, catalog, prepared):
        catalog.table_exists.return_value = True
        response = client.post("/features/training-datasets", json=CREATE_BODY)
        assert response.status_code == 409

    def test_create_unknown_view_400(self, repo, catalog):
        with patch.object(
            ds_routes, "build_view_specs",
            side_effect=DatasetBuildError("feature view 'behavior' does not exist"),
        ):
            response = client.post("/features/training-datasets", json=CREATE_BODY)
        assert response.status_code == 400


class TestGet:
    def test_detail_includes_pin_health(self, repo, catalog):
        repo.get_dataset.return_value = _dataset_row()
        snapshot = MagicMock()
        snapshot.snapshot_id = 12345
        catalog.get_table.return_value.snapshots.return_value = [snapshot]
        response = client.get(f"/features/training-datasets/{DATASET_ID}")
        assert response.status_code == 200
        body = response.json()
        assert body["pins_live"] == 1 and body["pins_total"] == 1
        assert body["regenerable"] is True

    def test_detail_dead_pin_disables_regenerate(self, repo, catalog):
        repo.get_dataset.return_value = _dataset_row()
        catalog.get_table.return_value.snapshots.return_value = []
        response = client.get(f"/features/training-datasets/{DATASET_ID}")
        body = response.json()
        assert body["pins_live"] == 0
        assert body["regenerable"] is False

    def test_missing_404(self, repo, catalog):
        repo.get_dataset.return_value = None
        response = client.get(f"/features/training-datasets/{uuid.uuid4()}")
        assert response.status_code == 404

    def test_list(self, repo):
        repo.list_datasets.return_value = [_dataset_row()]
        response = client.get("/features/training-datasets")
        assert response.status_code == 200
        assert response.json()["total"] == 1


class TestRegenerate:
    def test_regenerate_dispatches(self, repo, catalog):
        repo.get_dataset.return_value = _dataset_row()
        repo.update_dataset.return_value = _dataset_row()
        snapshot = MagicMock()
        snapshot.snapshot_id = 12345
        catalog.get_table.return_value.snapshots.return_value = [snapshot]
        with patch.object(ds_routes, "_dispatch_build", return_value=None) as dispatch:
            response = client.post(f"/features/training-datasets/{DATASET_ID}/regenerate")
        assert response.status_code == 202, response.text
        assert dispatch.call_args.kwargs.get("regenerate") or dispatch.call_args[0][2]

    def test_regenerate_expired_pin_409(self, repo, catalog):
        repo.get_dataset.return_value = _dataset_row()
        catalog.get_table.return_value.snapshots.return_value = []
        response = client.post(f"/features/training-datasets/{DATASET_ID}/regenerate")
        assert response.status_code == 409
        assert "cannot be regenerated" in response.json()["detail"]

    def test_regenerate_while_building_409(self, repo, catalog):
        repo.get_dataset.return_value = _dataset_row(status="building")
        response = client.post(f"/features/training-datasets/{DATASET_ID}/regenerate")
        assert response.status_code == 409


class TestCancel:
    def test_cancel_transitions(self, repo):
        repo.transition_dataset_status.return_value = True
        repo.get_dataset.return_value = _dataset_row(status="cancelling")
        response = client.post(f"/features/training-datasets/{DATASET_ID}/cancel")
        assert response.status_code == 200
        assert response.json()["status"] == "cancelling"
        repo.transition_dataset_status.assert_called_once_with(
            DATASET_ID, ["pending", "building"], "cancelling"
        )

    def test_cancel_ready_409(self, repo):
        repo.transition_dataset_status.return_value = False
        repo.get_dataset.return_value = _dataset_row(status="ready")
        response = client.post(f"/features/training-datasets/{DATASET_ID}/cancel")
        assert response.status_code == 409


class TestPreview:
    def test_preview_returns_rows(self, repo, catalog, prepared):
        with patch.object(ds_routes, "preview_dataset", return_value={
            "schema": [{"name": "spend", "type": "int64"}],
            "data": {"spend": [20]},
            "row_count": 1,
            "warnings": [],
            "generated_sql": "WITH spine AS (...)",
        }):
            response = client.post(
                "/features/training-datasets/preview",
                json={**{k: CREATE_BODY[k] for k in ("spine", "feature_views")}, "limit": 5},
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["schema"] == [{"name": "spend", "type": "int64"}]
        assert body["row_count"] == 1

    def test_preview_validation_error_400(self, repo, catalog, prepared):
        with patch.object(
            ds_routes, "preview_dataset",
            side_effect=DatasetBuildError("spine has 2 row(s) with NULL 'label_ts'"),
        ):
            response = client.post(
                "/features/training-datasets/preview",
                json={**{k: CREATE_BODY[k] for k in ("spine", "feature_views")}, "limit": 5},
            )
        assert response.status_code == 400


class TestDownload:
    def test_download_not_ready_409(self, repo):
        repo.get_dataset.return_value = _dataset_row(status="building")
        response = client.get(f"/features/training-datasets/{DATASET_ID}/download")
        assert response.status_code == 409
