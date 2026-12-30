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


# ===========================================================================
# Consumer group endpoints
# ===========================================================================


@pytest.fixture()
def regular_client(app):
    """TestClient with a non-super-admin user."""

    @app.middleware("http")
    async def inject_user(request, call_next):
        user = _make_user()
        user.is_super_admin = False
        request.state.user = user
        return await call_next(request)

    with patch("api.routes.event_hub.is_feature_enabled", return_value=True):
        yield TestClient(app)


def _group_sub(owner_id=None, group="my-group", streams=None, filters=None, event_types=None):
    sub = MagicMock()
    sub.user_id = owner_id if owner_id is not None else _user_id
    sub.consumer_group = group
    sub.streams = streams or ["events:catalog"]
    sub.delivery.value = "consumer_group"
    sub.filters = filters or {}
    sub.event_types = event_types
    return sub


class TestCreateConsumerGroupSubscription:
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_missing_group_name_returns_400(self, mock_filter, client):
        resp = client.post("/event-hub/subscriptions", json={
            "delivery": "consumer_group",
            "streams": ["events:catalog"],
        })
        assert resp.status_code == 400
        assert "consumer_group" in resp.json()["detail"]

    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_name_collision_returns_409(self, mock_filter, client):
        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = _group_sub()

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post("/event-hub/subscriptions", json={
                "delivery": "consumer_group",
                "streams": ["events:catalog"],
                "consumer_group": "my-group",
            })
        assert resp.status_code == 409
        mock_repo.create_subscription.assert_not_called()

    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_success_provisions_valkey_group(self, mock_filter, mock_get_hub, client):
        mock_hub = MagicMock()
        mock_get_hub.return_value = mock_hub

        mock_sub = MagicMock()
        mock_sub.model_dump.return_value = {"id": str(uuid4()), "delivery": "consumer_group"}
        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = None
        mock_repo.create_subscription.return_value = mock_sub

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post("/event-hub/subscriptions", json={
                "delivery": "consumer_group",
                "streams": ["events:catalog"],
                "consumer_group": "my-group",
            })
        assert resp.status_code == 200
        # Created at the end of the stream, with its position known (CAT-397).
        mock_hub.create_tracked_consumer_group.assert_called_once_with(
            "events:catalog", "my-group"
        )

    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_invalid_group_name_rejected(self, mock_filter, client):
        resp = client.post("/event-hub/subscriptions", json={
            "delivery": "consumer_group",
            "streams": ["events:catalog"],
            "consumer_group": "bad name with spaces!",
        })
        assert resp.status_code == 422


class TestDeleteConsumerGroupSubscription:
    @patch("core.event_hub.get_event_hub")
    def test_owner_delete_tears_down_group(self, mock_get_hub, client):
        mock_hub = MagicMock()
        mock_get_hub.return_value = mock_hub

        mock_repo = MagicMock()
        mock_repo.get_subscription.return_value = _group_sub()
        mock_repo.delete_subscription.return_value = True

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.delete(f"/event-hub/subscriptions/{uuid4()}")
        assert resp.status_code == 200
        mock_hub.destroy_consumer_group.assert_called_once_with(
            "events:catalog", "my-group"
        )

    def test_non_owner_gets_404(self, regular_client):
        mock_repo = MagicMock()
        mock_repo.get_subscription.return_value = _group_sub(owner_id=uuid4())

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = regular_client.delete(f"/event-hub/subscriptions/{uuid4()}")
        assert resp.status_code == 404
        mock_repo.delete_subscription.assert_not_called()

    def test_super_admin_can_delete_any(self, client):
        other_owner = uuid4()
        mock_repo = MagicMock()
        sub = _group_sub(owner_id=other_owner)
        sub.delivery.value = "sse"
        mock_repo.get_subscription.return_value = sub
        mock_repo.delete_subscription.return_value = True

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.delete(f"/event-hub/subscriptions/{uuid4()}")
        assert resp.status_code == 200
        mock_repo.delete_subscription.assert_called_once()
        # Deleted with the row owner's id, not the caller's
        assert mock_repo.delete_subscription.call_args[0][1] == other_owner


class TestGroupRead:
    def _mock_hub_with_entries(self, entries):
        mock_hub = MagicMock()
        mock_hub.subscribe.return_value = entries
        mock_hub.has_test_events.return_value = False
        return mock_hub

    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_read_success(self, mock_filter, mock_get_hub, client):
        from models.events import EventEnvelope, Subject

        env = EventEnvelope(
            event_type="table.created",
            subject=Subject(type="table", identifier="t"),
        )
        mock_get_hub.return_value = self._mock_hub_with_entries(
            [("1-0", env.to_stream_dict())]
        )

        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = _group_sub()

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post(
                "/event-hub/streams/events:catalog/groups/my-group/read"
                "?consumer=worker-1&count=5"
            )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["events"]) == 1
        assert data["events"][0]["entry_id"] == "1-0"
        assert data["consumer"] == "worker-1"
        hub = mock_get_hub.return_value
        hub.subscribe.assert_called_once_with(
            "events:catalog", "my-group", "worker-1", count=5
        )

    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_block_ms_rejected_not_ignored(self, mock_filter, client):
        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = _group_sub()

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post(
                "/event-hub/streams/events:catalog/groups/my-group/read?block_ms=5000"
            )
        assert resp.status_code == 400
        assert "poll-only" in resp.json()["detail"]

    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_unknown_group_returns_404(self, mock_filter, client):
        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = None

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post(
                "/event-hub/streams/events:catalog/groups/nope/read"
            )
        assert resp.status_code == 404

    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_non_owner_returns_403(self, mock_filter, regular_client):
        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = _group_sub(owner_id=uuid4())

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = regular_client.post(
                "/event-hub/streams/events:catalog/groups/my-group/read"
            )
        assert resp.status_code == 403

    @patch("core.event_stream_access.filter_accessible_streams", return_value=[])
    def test_stream_permission_denied(self, mock_filter, regular_client):
        resp = regular_client.post(
            "/event-hub/streams/events:catalog/groups/my-group/read"
        )
        assert resp.status_code == 403

    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_unparseable_entry_returned_raw(self, mock_filter, mock_get_hub, client):
        mock_get_hub.return_value = self._mock_hub_with_entries(
            [("9-0", {"garbage": "yes"})]
        )
        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = _group_sub()

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post(
                "/event-hub/streams/events:catalog/groups/my-group/read"
            )
        assert resp.status_code == 200
        events = resp.json()["events"]
        assert events[0]["entry_id"] == "9-0"
        assert events[0]["raw"] == {"garbage": "yes"}


class TestGroupAck:
    @patch("core.event_hub.get_event_hub")
    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_ack_success(self, mock_filter, mock_get_hub, client):
        mock_hub = MagicMock()
        mock_hub.ack.return_value = 2
        mock_get_hub.return_value = mock_hub

        mock_repo = MagicMock()
        mock_repo.get_subscription_by_group.return_value = _group_sub()

        with patch("api.routes.event_hub._get_subscription_repo", return_value=mock_repo):
            resp = client.post(
                "/event-hub/streams/events:catalog/groups/my-group/ack",
                json={"entry_ids": ["1-0", "2-0"]},
            )
        assert resp.status_code == 200
        assert resp.json()["acknowledged"] == 2
        mock_hub.ack.assert_called_once_with(
            "events:catalog", "my-group", "1-0", "2-0"
        )

    @patch("core.event_stream_access.filter_accessible_streams", return_value=["events:catalog"])
    def test_ack_empty_entry_ids_rejected(self, mock_filter, client):
        resp = client.post(
            "/event-hub/streams/events:catalog/groups/my-group/ack",
            json={"entry_ids": []},
        )
        assert resp.status_code == 422
