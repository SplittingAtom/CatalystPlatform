"""Pydantic models for Event Hub subscriptions, publishing, and webhook delivery."""

from datetime import datetime
from enum import Enum
from ipaddress import ip_address
from typing import Any, Optional
from urllib.parse import urlparse
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class DeliveryMethod(str, Enum):
    SSE = "sse"
    WEBHOOK = "webhook"
    CONSUMER_GROUP = "consumer_group"


class WebhookDeliveryStatus(str, Enum):
    PENDING = "pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    EXHAUSTED = "exhausted"


# ---------------------------------------------------------------------------
# Subscription models
# ---------------------------------------------------------------------------

class SubscriptionCreate(BaseModel):
    delivery: DeliveryMethod
    streams: list[str] = Field(..., min_length=1)
    event_types: Optional[list[str]] = None
    filters: dict[str, Any] = Field(default_factory=dict)
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = None
    consumer_group: Optional[str] = None

    @field_validator("filters")
    @classmethod
    def validate_filters(cls, v: dict[str, Any]) -> dict[str, Any]:
        """Filters are fnmatch globs on the event subject (AND semantics)."""
        from core.event_filters import validate_subject_filters
        return validate_subject_filters(v)

    @field_validator("consumer_group")
    @classmethod
    def validate_consumer_group(cls, v: Optional[str]) -> Optional[str]:
        """Consumer group names become Valkey group names — keep them tame."""
        if v is None:
            return v
        import re
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", v):
            raise ValueError(
                "consumer_group must be 1-100 characters of letters, digits, "
                "dots, underscores, or hyphens, starting with a letter or digit"
            )
        return v

    @field_validator("webhook_url")
    @classmethod
    def validate_webhook_url(cls, v: Optional[str]) -> Optional[str]:
        """Validate webhook URL to prevent SSRF attacks."""
        if v is None:
            return v
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("webhook_url must use http or https")
        hostname = parsed.hostname
        if not hostname:
            raise ValueError("webhook_url must have a valid hostname")
        # Block private/internal IPs
        try:
            addr = ip_address(hostname)
            if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
                raise ValueError("webhook_url must not point to private/internal addresses")
        except ValueError as e:
            if "private" in str(e) or "internal" in str(e):
                raise
            # hostname is not an IP - that's fine (it's a domain name)
        # Block common internal hostnames
        blocked = {"localhost", "127.0.0.1", "0.0.0.0", "metadata.google.internal"}
        if hostname.lower() in blocked:
            raise ValueError("webhook_url must not point to internal services")
        return v


class SubscriptionResponse(BaseModel):
    id: UUID
    user_id: UUID
    delivery: DeliveryMethod
    streams: list[str]
    event_types: Optional[list[str]]
    filters: dict[str, Any]
    webhook_url: Optional[str]
    consumer_group: Optional[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class SubscriptionListResponse(BaseModel):
    subscriptions: list[SubscriptionResponse]
    total: int


# ---------------------------------------------------------------------------
# Publish models
# ---------------------------------------------------------------------------

class PublishRequest(BaseModel):
    stream: str = Field(..., max_length=100)
    event_type: str = Field(..., max_length=100)
    source: str = Field(default="api", max_length=100)
    subject_type: str = Field(..., max_length=100)
    subject_identifier: str = Field(..., max_length=500)
    subject_catalog: str = Field(default="", max_length=200)
    subject_namespace: str = Field(default="", max_length=200)
    data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("data")
    @classmethod
    def validate_data_size(cls, v: dict[str, Any]) -> dict[str, Any]:
        import json
        if len(json.dumps(v)) > 65536:
            raise ValueError("event data exceeds 64KB limit")
        return v


# ---------------------------------------------------------------------------
# Consumer-group models
# ---------------------------------------------------------------------------

class GroupAckRequest(BaseModel):
    entry_ids: list[str] = Field(..., min_length=1, max_length=1000)


# ---------------------------------------------------------------------------
# Trying a filter or a subscription (CAT-398)
# ---------------------------------------------------------------------------

class FilterTrialRequest(BaseModel):
    """The same streams, types and filters a subscription would have."""

    streams: list[str] = Field(..., min_length=1, max_length=30)
    event_types: Optional[list[str]] = Field(default=None, max_length=200)
    filters: dict[str, Any] = Field(default_factory=dict)
    hours: int = Field(default=24, ge=1, le=168)
    limit: int = Field(default=20, ge=1, le=100)

    @field_validator("filters")
    @classmethod
    def validate_filters(cls, v: dict[str, Any]) -> dict[str, Any]:
        from core.event_filters import validate_subject_filters
        return validate_subject_filters(v)


class TestEventRequest(BaseModel):
    __test__ = False  # not a pytest class

    event_type: str = Field(..., max_length=100)


# ---------------------------------------------------------------------------
# Event response models
# ---------------------------------------------------------------------------

class EventResponse(BaseModel):
    entry_id: str
    event_type: str
    source: str
    timestamp: str
    correlation_id: str
    actor: dict[str, Any]
    subject: dict[str, Any]
    data: dict[str, Any]
    metadata: dict[str, Any]


class EventListResponse(BaseModel):
    events: list[EventResponse]
    stream: str
    cursor: Optional[str] = None
    has_more: bool = False


# ---------------------------------------------------------------------------
# Webhook delivery models
# ---------------------------------------------------------------------------

class WebhookDeliveryResponse(BaseModel):
    id: UUID
    subscription_id: UUID
    event_id: str
    event_type: str
    status: WebhookDeliveryStatus
    attempts: int
    last_attempt_at: Optional[datetime]
    next_retry_at: Optional[datetime]
    response_code: Optional[int]
    error_message: Optional[str]
    created_at: datetime
