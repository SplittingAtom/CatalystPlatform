"""Unit tests for api/routes/event_hub.py — Event Hub API endpoints."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes.event_hub import router
from models.event_subscriptions import DeliveryMethod


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_user_id = uuid4()


def _make_user():
    return SimpleNamespace(
        id=_user_id,
        email="test@catalyst.local",
        is_super_admin=True,
        effective_permissions=MagicMock(
            has_access=MagicMock(return_value=True)
        ),
    )


@pytest.fixture()
def app():
    application = FastAPI()
    application.include_router(router)
    return application


@pytest.fixture()
def client(app):
    """TestClient with super_admin user and event_hub feature flag enabled."""

    @app.middleware("http")
    async def inject_user(request, call_next):
        request.state.user = _make_user()
        return await call_next(request)

    with patch("api.routes.event_hub.is_feature_enabled", return_value=True):
        yield TestClient(app)


@pytest.fixture()
def disabled_client(app):
    """TestClient with event_hub feature flag disabled."""
    with patch("api.routes.event_hub.is_feature_enabled", return_value=False):
        yield TestClient(app)


# ===========================================================================
# Publish endpoint
# ===========================================================================


class TestPublishEndpoint:
    @patch("core.event_publisher.publish_and_fanout", return_value="1-0")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_success(self, mock_filter, mock_publish, client):
        resp = client.post("/event-hub/publish", json={
            "stream": "events:catalog",
            "event_type": "table.created",
            "subject_type": "table",
            "subject_identifier": "baseball.mlb.batting",
        })
        assert resp.status_code == 200
        assert resp.json()["entry_id"] == "1-0"

    @patch("core.event_stream_access.filter_accessible_streams", return_value=[])
    def test_permission_denied(self, mock_filter, client):
        resp = client.post("/event-hub/publish", json={
            "stream": "events:catalog",
            "event_type": "table.created",
            "subject_type": "table",
            "subject_identifier": "test",
        })
        assert resp.status_code == 403

    @patch("core.event_publisher.publish_and_fanout", return_value=None)
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_hub_unavailable(self, mock_filter, mock_publish, client):
        resp = client.post("/event-hub/publish", json={
            "stream": "events:catalog",
            "event_type": "table.created",
            "subject_type": "table",
            "subject_identifier": "test",
        })
        assert resp.status_code == 503

    def test_event_hub_disabled(self, disabled_client):
        resp = disabled_client.post("/event-hub/publish", json={
            "stream": "events:catalog",
            "event_type": "table.created",
            "subject_type": "table",
            "subject_identifier": "test",
        })
        assert resp.status_code == 404


# ===========================================================================
# Read events endpoint
# ===========================================================================


class TestReadEvents:
    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_success_with_events(self, mock_filter, mock_get_hub, client):
        from models.events import EventEnvelope, Subject

        env = EventEnvelope(
            event_type="table.created",
            source="catalog-service",
            subject=Subject(type="table", identifier="test"),
        )
        stream_dict = env.to_stream_dict()

        mock_hub = MagicMock()
        mock_hub.read.return_value = [("1-0", stream_dict)]
        mock_get_hub.return_value = mock_hub

        resp = client.get("/event-hub/streams/events:catalog/events")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["events"]) == 1
        assert data["events"][0]["entry_id"] == "1-0"

    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_empty_stream(self, mock_filter, mock_get_hub, client):
        mock_hub = MagicMock()
        mock_hub.read.return_value = []
        mock_get_hub.return_value = mock_hub

        resp = client.get("/event-hub/streams/events:catalog/events")
        assert resp.status_code == 200
        assert resp.json()["events"] == []

    @patch("core.event_stream_access.filter_accessible_streams", return_value=[])
    def test_permission_denied(self, mock_filter, client):
        resp = client.get("/event-hub/streams/events:catalog/events")
        assert resp.status_code == 403

    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_event_type_filter(self, mock_filter, mock_get_hub, client):
        from models.events import EventEnvelope, Subject

        env1 = EventEnvelope(
            event_type="table.created",
            source="catalog-service",
            subject=Subject(type="table", identifier="t1"),
        )
        env2 = EventEnvelope(
            event_type="table.deleted",
            source="catalog-service",
            subject=Subject(type="table", identifier="t2"),
        )

        mock_hub = MagicMock()
        mock_hub.read.return_value = [
            ("1-0", env1.to_stream_dict()),
            ("2-0", env2.to_stream_dict()),
        ]
        mock_get_hub.return_value = mock_hub

        resp = client.get("/event-hub/streams/events:catalog/events?event_type=table.created")
        assert resp.status_code == 200
        data = resp.json()
        events = data["events"]
        assert len(events) == 1
        assert events[0]["event_type"] == "table.created"
        # Cursor must advance past the whole batch, including the trailing
        # entry that did not match the filter.
        assert data["cursor"] == "2-0"

    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_cursor_advances_when_no_entries_match(self, mock_filter, mock_get_hub, client):
        """A batch with zero matches must still advance the cursor."""
        from models.events import EventEnvelope, Subject

        env = EventEnvelope(
            event_type="table.deleted",
            source="catalog-service",
            subject=Subject(type="table", identifier="t1"),
        )

        mock_hub = MagicMock()
        mock_hub.read.return_value = [
            ("1-0", env.to_stream_dict()),
            ("2-0", env.to_stream_dict()),
        ]
        mock_get_hub.return_value = mock_hub

        resp = client.get(
            "/event-hub/streams/events:catalog/events"
            "?event_type=table.created&cursor=0"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["events"] == []
        assert data["cursor"] == "2-0"

    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_cursor_advances_past_unparseable_entries(self, mock_filter, mock_get_hub, client):
        """Entries that fail to parse still advance the cursor."""
        mock_hub = MagicMock()
        mock_hub.read.return_value = [
            ("1-0", {"garbage": "not-an-envelope"}),
        ]
        mock_get_hub.return_value = mock_hub

        resp = client.get("/event-hub/streams/events:catalog/events?cursor=0")
        assert resp.status_code == 200
        data = resp.json()
        assert data["events"] == []
        assert data["cursor"] == "1-0"


# ===========================================================================
# Create subscription
# ===========================================================================


class TestCreateSubscription:
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_success(self, mock_filter, client):
        mock_sub = MagicMock()
        mock_sub.model_dump.return_value = {
            "id": str(uuid4()),
            "delivery": "sse",
            "streams": ["events:catalog"],
        }

        mock_repo = MagicMock()
        mock_repo.create_subscription.return_value = mock_sub

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post("/event-hub/subscriptions", json={
                "delivery": "sse",
                "streams": ["events:catalog"],
            })
        assert resp.status_code == 200

    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_webhook_without_url_returns_400(self, mock_filter, client):
        resp = client.post("/event-hub/subscriptions", json={
            "delivery": "webhook",
            "streams": ["events:catalog"],
        })
        assert resp.status_code == 400
        assert "webhook_url" in resp.json()["detail"]

    @patch("core.event_stream_access.filter_accessible_streams", return_value=[])
    def test_permission_denied(self, mock_filter, client):
        resp = client.post("/event-hub/subscriptions", json={
            "delivery": "sse",
            "streams": ["events:catalog"],
        })
        assert resp.status_code == 403


# ===========================================================================
# Delete subscription
# ===========================================================================


class TestDeleteSubscription:
    def test_success(self, client):
        mock_repo = MagicMock()
        mock_repo.delete_subscription.return_value = True

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.delete(f"/event-hub/subscriptions/{uuid4()}")
        assert resp.status_code == 200
        assert resp.json()["status"] == "deleted"

    def test_not_found(self, client):
        mock_repo = MagicMock()
        mock_repo.delete_subscription.return_value = False

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.delete(f"/event-hub/subscriptions/{uuid4()}")
        assert resp.status_code == 404


# ===========================================================================
# List subscriptions
# ===========================================================================


class TestListSubscriptions:
    def test_success(self, client):
        mock_sub = MagicMock()
        mock_sub.model_dump.return_value = {"id": str(uuid4()), "delivery": "sse"}

        mock_repo = MagicMock()
        mock_repo.list_subscriptions.return_value = [mock_sub]

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.get("/event-hub/subscriptions")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert len(data["subscriptions"]) == 1
