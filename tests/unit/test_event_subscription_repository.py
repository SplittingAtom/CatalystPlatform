"""Unit tests for core/event_subscription_repository.py — DB operations with mocked cursor."""

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from core.event_subscription_repository import EventSubscriptionRepository
from models.event_subscriptions import DeliveryMethod, SubscriptionResponse


@pytest.fixture
def mock_cursor():
    cursor = MagicMock()
    cursor.__enter__ = MagicMock(return_value=cursor)
    cursor.__exit__ = MagicMock(return_value=False)
    return cursor


@pytest.fixture
def repo(mock_cursor):
    with patch.object(EventSubscriptionRepository, "__init__", lambda self, *a: None):
        repository = EventSubscriptionRepository.__new__(EventSubscriptionRepository)
        repository._get_cursor = MagicMock(return_value=mock_cursor)
        return repository


@pytest.fixture
def user_id():
    return uuid4()


@pytest.fixture
def sample_row():
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "user_id": uuid4(),
        "delivery": "sse",
        "streams": ["events:catalog"],
        "event_types": ["table.created"],
        "filters": "{}",
        "webhook_url": None,
        "consumer_group": None,
        "is_active": True,
        "created_at": now,
        "updated_at": now,
    }


# ===========================================================================
# create_subscription
# ===========================================================================


class TestCreateSubscription:
    def test_success(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = sample_row
        result = repo.create_subscription(
            user_id=user_id,
            delivery="sse",
            streams=["events:catalog"],
            event_types=["table.created"],
        )
        assert isinstance(result, SubscriptionResponse)
        assert result.delivery == DeliveryMethod.SSE
        mock_cursor.execute.assert_called_once()

    def test_sql_params(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchone.return_value = sample_row
        repo.create_subscription(
            user_id=user_id,
            delivery="webhook",
            streams=["events:catalog"],
            webhook_url="https://example.com/hook",
            webhook_secret="secret123",
        )
        args = mock_cursor.execute.call_args[0][1]
        assert args[0] == str(user_id)
        assert args[1] == "webhook"
        assert args[5] == "https://example.com/hook"
        assert args[6] == "secret123"


# ===========================================================================
# delete_subscription
# ===========================================================================


class TestDeleteSubscription:
    def test_success(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 1
        result = repo.delete_subscription(uuid4(), user_id)
        assert result is True

    def test_not_found(self, repo, mock_cursor, user_id):
        mock_cursor.rowcount = 0
        result = repo.delete_subscription(uuid4(), user_id)
        assert result is False


# ===========================================================================
# list_subscriptions
# ===========================================================================


class TestListSubscriptions:
    def test_returns_list(self, repo, mock_cursor, user_id, sample_row):
        mock_cursor.fetchall.return_value = [sample_row, sample_row]
        result = repo.list_subscriptions(user_id)
        assert len(result) == 2
        assert all(isinstance(r, SubscriptionResponse) for r in result)


# ===========================================================================
# get_webhook_subscriptions_for_stream
# ===========================================================================


class TestGetWebhookSubscriptionsForStream:
    def test_returns_dicts(self, repo, mock_cursor):
        row = MagicMock()
        row.__iter__ = MagicMock(return_value=iter([]))
        dict_row = {
            "id": uuid4(),
            "user_id": uuid4(),
            "streams": ["events:catalog"],
            "event_types": None,
            "filters": {},
            "webhook_url": "https://example.com/hook",
        }
        mock_cursor.fetchall.return_value = [dict_row]
        result = repo.get_webhook_subscriptions_for_stream("events:catalog")
        assert len(result) == 1
        assert "webhook_secret" not in result[0]


# ===========================================================================
# Webhook delivery operations
# ===========================================================================


class TestCreateWebhookDelivery:
    def test_success(self, repo, mock_cursor):
        delivery_id = uuid4()
        mock_cursor.fetchone.return_value = {"id": delivery_id}
        result = repo.create_webhook_delivery(
            subscription_id=uuid4(),
            event_id="1-0",
            event_type="table.created",
            payload={"key": "value"},
        )
        assert result == delivery_id
        args = mock_cursor.execute.call_args[0][1]
        assert args[2] == "table.created"


class TestGetPendingDeliveries:
    def test_returns_dicts(self, repo, mock_cursor):
        row = {"id": uuid4(), "webhook_url": "https://example.com/hook"}
        mock_cursor.fetchall.return_value = [row]
        result = repo.get_pending_deliveries(limit=10)
        assert len(result) == 1

    def test_sql_includes_skip_locked(self, repo, mock_cursor):
        mock_cursor.fetchall.return_value = []
        repo.get_pending_deliveries()
        sql = mock_cursor.execute.call_args[0][0]
        assert "SKIP LOCKED" in sql


class TestUpdateDeliveryStatus:
    def test_success(self, repo, mock_cursor):
        repo.update_delivery_status(uuid4(), "delivered", response_code=200)
        args = mock_cursor.execute.call_args[0][1]
        assert args[0] == "delivered"
        assert args[1] == 200


class TestMarkDeliveryRetry:
    def test_success(self, repo, mock_cursor):
        next_retry = datetime.now(timezone.utc)
        repo.mark_delivery_retry(uuid4(), next_retry)
        args = mock_cursor.execute.call_args[0][1]
        assert args[0] == next_retry


class TestMarkDeliveryExhausted:
    def test_success(self, repo, mock_cursor):
        repo.mark_delivery_exhausted(uuid4(), error_message="max retries")
        args = mock_cursor.execute.call_args[0][1]
        assert args[0] == "max retries"
