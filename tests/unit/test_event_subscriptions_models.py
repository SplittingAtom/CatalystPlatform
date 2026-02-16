"""Unit tests for models/event_subscriptions.py — Pydantic model validation."""

import json

import pytest
from pydantic import ValidationError

from models.event_subscriptions import (
    DeliveryMethod,
    EventResponse,
    PublishRequest,
    SubscriptionCreate,
    SubscriptionResponse,
    WebhookDeliveryStatus,
)


# ===========================================================================
# Enum tests
# ===========================================================================


class TestDeliveryMethod:
    def test_values(self):
        assert DeliveryMethod.SSE == "sse"
        assert DeliveryMethod.WEBHOOK == "webhook"
        assert DeliveryMethod.CONSUMER_GROUP == "consumer_group"


class TestWebhookDeliveryStatus:
    def test_values(self):
        assert WebhookDeliveryStatus.PENDING == "pending"
        assert WebhookDeliveryStatus.DELIVERED == "delivered"
        assert WebhookDeliveryStatus.FAILED == "failed"
        assert WebhookDeliveryStatus.EXHAUSTED == "exhausted"


# ===========================================================================
# SubscriptionCreate
# ===========================================================================


class TestSubscriptionCreate:
    def test_valid_construction(self):
        sub = SubscriptionCreate(
            delivery=DeliveryMethod.SSE,
            streams=["events:catalog"],
        )
        assert sub.delivery == DeliveryMethod.SSE
        assert sub.streams == ["events:catalog"]
        assert sub.webhook_url is None
        assert sub.filters == {}

    def test_streams_must_be_nonempty(self):
        with pytest.raises(ValidationError):
            SubscriptionCreate(delivery=DeliveryMethod.SSE, streams=[])

    def test_ssrf_blocks_private_ip(self):
        with pytest.raises(ValidationError, match="private"):
            SubscriptionCreate(
                delivery=DeliveryMethod.WEBHOOK,
                streams=["events:catalog"],
                webhook_url="http://192.168.1.1/hook",
            )

    def test_ssrf_blocks_loopback(self):
        with pytest.raises(ValidationError, match="private"):
            SubscriptionCreate(
                delivery=DeliveryMethod.WEBHOOK,
                streams=["events:catalog"],
                webhook_url="http://127.0.0.1/hook",
            )

    def test_ssrf_blocks_localhost(self):
        with pytest.raises(ValidationError, match="internal"):
            SubscriptionCreate(
                delivery=DeliveryMethod.WEBHOOK,
                streams=["events:catalog"],
                webhook_url="http://localhost/hook",
            )

    def test_ssrf_blocks_metadata_endpoint(self):
        with pytest.raises(ValidationError, match="internal"):
            SubscriptionCreate(
                delivery=DeliveryMethod.WEBHOOK,
                streams=["events:catalog"],
                webhook_url="http://metadata.google.internal/computeMetadata/v1/",
            )

    def test_allows_valid_external_url(self):
        sub = SubscriptionCreate(
            delivery=DeliveryMethod.WEBHOOK,
            streams=["events:catalog"],
            webhook_url="https://hooks.example.com/callback",
        )
        assert sub.webhook_url == "https://hooks.example.com/callback"

    def test_rejects_non_http_scheme(self):
        with pytest.raises(ValidationError, match="http or https"):
            SubscriptionCreate(
                delivery=DeliveryMethod.WEBHOOK,
                streams=["events:catalog"],
                webhook_url="ftp://example.com/hook",
            )

    def test_webhook_url_none_is_valid(self):
        sub = SubscriptionCreate(
            delivery=DeliveryMethod.SSE,
            streams=["events:catalog"],
            webhook_url=None,
        )
        assert sub.webhook_url is None


# ===========================================================================
# PublishRequest
# ===========================================================================


class TestPublishRequest:
    def test_valid_construction(self):
        req = PublishRequest(
            stream="events:catalog",
            event_type="table.created",
            subject_type="table",
            subject_identifier="baseball.mlb.batting",
        )
        assert req.stream == "events:catalog"
        assert req.source == "api"
        assert req.data == {}

    def test_stream_max_length(self):
        with pytest.raises(ValidationError):
            PublishRequest(
                stream="x" * 101,
                event_type="test",
                subject_type="test",
                subject_identifier="test",
            )

    def test_data_64kb_limit(self):
        big_data = {"key": "x" * 70000}
        with pytest.raises(ValidationError, match="64KB"):
            PublishRequest(
                stream="events:catalog",
                event_type="test",
                subject_type="test",
                subject_identifier="test",
                data=big_data,
            )

    def test_data_within_limit(self):
        small_data = {"key": "value"}
        req = PublishRequest(
            stream="events:catalog",
            event_type="test",
            subject_type="test",
            subject_identifier="test",
            data=small_data,
        )
        assert req.data == small_data


# ===========================================================================
# Response models
# ===========================================================================


class TestSubscriptionResponse:
    def test_construction(self):
        from datetime import datetime, timezone
        from uuid import uuid4

        now = datetime.now(timezone.utc)
        resp = SubscriptionResponse(
            id=uuid4(),
            user_id=uuid4(),
            delivery=DeliveryMethod.SSE,
            streams=["events:catalog"],
            event_types=["table.created"],
            filters={},
            webhook_url=None,
            consumer_group=None,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        assert resp.is_active is True
        assert resp.delivery == DeliveryMethod.SSE


class TestEventResponse:
    def test_construction(self):
        resp = EventResponse(
            entry_id="1-0",
            event_type="table.created",
            source="catalog-service",
            timestamp="2026-01-01T00:00:00Z",
            correlation_id="abc-123",
            actor={"type": "user", "id": "u1", "name": "alice"},
            subject={"type": "table", "identifier": "t1"},
            data={"rows": 42},
            metadata={"module": "catalog"},
        )
        assert resp.entry_id == "1-0"
        assert resp.data == {"rows": 42}
