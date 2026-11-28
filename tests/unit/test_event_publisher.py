"""Unit tests for core/event_publisher.py — publish_and_fanout()."""

from unittest.mock import MagicMock, patch

import pytest


# ===========================================================================
# publish_and_fanout
# ===========================================================================


class TestPublishAndFanout:
    @patch("core.event_hub.get_event_hub")
    def test_publish_success(self, mock_get_hub):
        from core.event_publisher import publish_and_fanout

        hub = MagicMock()
        hub.publish.return_value = "1-0"
        mock_get_hub.return_value = hub

        event = MagicMock()
        result = publish_and_fanout("events:catalog", event, enqueue_webhooks=False)
        assert result == "1-0"
        hub.publish.assert_called_once_with("events:catalog", event)

    @patch("core.event_hub.get_event_hub")
    def test_hub_unavailable_returns_none(self, mock_get_hub):
        from core.event_publisher import publish_and_fanout

        mock_get_hub.return_value = None
        result = publish_and_fanout("events:catalog", MagicMock())
        assert result is None

    @patch("core.event_publisher._enqueue_webhooks")
    @patch("core.event_hub.get_event_hub")
    def test_publish_with_webhooks(self, mock_get_hub, mock_enqueue):
        from core.event_publisher import publish_and_fanout

        hub = MagicMock()
        hub.publish.return_value = "1-0"
        mock_get_hub.return_value = hub

        event = MagicMock()
        publish_and_fanout("events:catalog", event, enqueue_webhooks=True)
        mock_enqueue.assert_called_once_with("events:catalog", "1-0", event)

    @patch("core.event_publisher._enqueue_webhooks")
    @patch("core.event_hub.get_event_hub")
    def test_publish_without_webhooks(self, mock_get_hub, mock_enqueue):
        from core.event_publisher import publish_and_fanout

        hub = MagicMock()
        hub.publish.return_value = "1-0"
        mock_get_hub.return_value = hub

        publish_and_fanout("events:catalog", MagicMock(), enqueue_webhooks=False)
        mock_enqueue.assert_not_called()

    @patch("core.event_publisher._enqueue_webhooks", side_effect=RuntimeError("boom"))
    @patch("core.event_hub.get_event_hub")
    def test_webhook_enqueue_error_swallowed(self, mock_get_hub, mock_enqueue):
        from core.event_publisher import publish_and_fanout

        hub = MagicMock()
        hub.publish.return_value = "1-0"
        mock_get_hub.return_value = hub

        # Should not raise
        result = publish_and_fanout("events:catalog", MagicMock())
        assert result == "1-0"

    @patch("core.event_hub.get_event_hub")
    def test_publish_returns_none_when_publish_fails(self, mock_get_hub):
        from core.event_publisher import publish_and_fanout

        hub = MagicMock()
        hub.publish.return_value = None
        mock_get_hub.return_value = hub

        result = publish_and_fanout("events:catalog", MagicMock())
        assert result is None


# ===========================================================================
# _enqueue_webhooks
# ===========================================================================


class TestEnqueueWebhooks:
    @patch("core.event_subscription_repository.EventSubscriptionRepository")
    @patch("config.settings.get_app_db_uri", return_value="postgresql://test")
    def test_filters_by_event_type(self, mock_uri, mock_repo_cls):
        from core.event_publisher import _enqueue_webhooks

        repo = MagicMock()
        mock_repo_cls.return_value = repo
        repo.get_webhook_subscriptions_for_stream.return_value = [
            {"id": "sub-1", "event_types": ["table.created"], "webhook_url": "https://example.com"},
            {"id": "sub-2", "event_types": ["table.deleted"], "webhook_url": "https://example.com"},
        ]

        event = MagicMock()
        event.event_type = "table.created"
        event.model_dump.return_value = {"event_type": "table.created"}

        _enqueue_webhooks("events:catalog", "1-0", event)

        # Only sub-1 should get a delivery (matches event_type)
        assert repo.create_webhook_delivery.call_count == 1
        call_kwargs = repo.create_webhook_delivery.call_args[1]
        assert call_kwargs["subscription_id"] == "sub-1"

    @patch("config.settings.get_app_db_uri", return_value=None)
    def test_skips_when_no_db_uri(self, mock_uri):
        from core.event_publisher import _enqueue_webhooks

        # Should return without error
        _enqueue_webhooks("events:catalog", "1-0", MagicMock())

    @patch("core.event_subscription_repository.EventSubscriptionRepository")
    @patch("config.settings.get_app_db_uri", return_value="postgresql://test")
    def test_filters_by_subject_globs(self, mock_uri, mock_repo_cls):
        from core.event_publisher import _enqueue_webhooks

        repo = MagicMock()
        mock_repo_cls.return_value = repo
        repo.get_webhook_subscriptions_for_stream.return_value = [
            {"id": "sub-baseball", "event_types": None,
             "filters": {"subject_catalog": "baseball"},
             "webhook_url": "https://example.com"},
            {"id": "sub-football", "event_types": None,
             "filters": {"subject_catalog": "football"},
             "webhook_url": "https://example.com"},
            {"id": "sub-all", "event_types": None, "filters": {},
             "webhook_url": "https://example.com"},
        ]

        from models.events import EventEnvelope, Subject
        event = EventEnvelope(
            event_type="table.created",
            subject=Subject(
                type="table",
                identifier="baseball.mlb.batting",
                catalog="baseball",
                namespace="mlb",
            ),
        )

        _enqueue_webhooks("events:catalog", "1-0", event)

        delivered = [
            c[1]["subscription_id"]
            for c in repo.create_webhook_delivery.call_args_list
        ]
        assert delivered == ["sub-baseball", "sub-all"]


# ===========================================================================
# Dispatch-time re-authorization (CAT-213)
# ===========================================================================


def _auth_event():
    event = MagicMock()
    event.event_type = "user.deactivated"
    event.model_dump.return_value = {"event_type": "user.deactivated"}
    event.subject = None
    return event


def _owner(level, *, active=True, super_admin=False):
    from models.auth import AccessLevel  # noqa: F401

    owner = MagicMock()
    owner.is_active = active
    owner.is_super_admin = super_admin
    owner.effective_permissions.has_access.side_effect = (
        lambda module, required: module == "user_management" and level >= required
    )
    return owner


class TestEnqueueWebhooksReauthorizesAuthStream:
    def _run(self, owners):
        from core.event_publisher import _enqueue_webhooks

        repo = MagicMock()
        repo.get_webhook_subscriptions_for_stream.return_value = [
            {"id": uid, "user_id": uid, "event_types": None, "filters": {},
             "webhook_url": "https://example.com"}
            for uid in owners
        ]
        auth_repo = MagicMock()
        auth_repo.get_user.side_effect = lambda uid: owners[str(uid)]
        with patch("config.settings.get_app_db_uri", return_value="postgresql://t"), \
             patch("core.event_subscription_repository.EventSubscriptionRepository",
                   return_value=repo), \
             patch("core.auth_repository.AuthRepository", return_value=auth_repo):
            _enqueue_webhooks("events:auth", "1-0", _auth_event())
        return [c[1]["subscription_id"]
                for c in repo.create_webhook_delivery.call_args_list]

    def test_reader_subscription_no_longer_forwarded(self):
        from models.auth import AccessLevel

        delivered = self._run({
            "reader": _owner(AccessLevel.READER),
            "contrib": _owner(AccessLevel.CONTRIBUTOR),
        })
        assert delivered == ["contrib"]

    def test_deactivated_or_missing_owner_skipped(self):
        from models.auth import AccessLevel

        delivered = self._run({
            "inactive": _owner(AccessLevel.ADMIN, active=False),
            "gone": None,
        })
        assert delivered == []

    def test_lookup_error_fails_closed(self):
        from core.event_publisher import _enqueue_webhooks

        repo = MagicMock()
        repo.get_webhook_subscriptions_for_stream.return_value = [
            {"id": "s", "user_id": "u", "event_types": None, "filters": {},
             "webhook_url": "https://example.com"}]
        auth_repo = MagicMock()
        auth_repo.get_user.side_effect = RuntimeError("db down")
        with patch("config.settings.get_app_db_uri", return_value="postgresql://t"), \
             patch("core.event_subscription_repository.EventSubscriptionRepository",
                   return_value=repo), \
             patch("core.auth_repository.AuthRepository", return_value=auth_repo):
            _enqueue_webhooks("events:auth", "1-0", _auth_event())
        repo.create_webhook_delivery.assert_not_called()
