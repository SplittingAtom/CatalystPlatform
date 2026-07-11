"""Repository for event subscriptions and webhook deliveries."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from core.base_repository import BaseRepository
from models.event_subscriptions import (
    DeliveryMethod,
    SubscriptionResponse,
    WebhookDeliveryResponse,
    WebhookDeliveryStatus,
)

logger = logging.getLogger(__name__)


class EventSubscriptionRepository(BaseRepository):
    """CRUD operations for event subscriptions and webhook deliveries."""

    # ------------------------------------------------------------------
    # Subscriptions
    # ------------------------------------------------------------------

    def create_subscription(
        self,
        user_id: UUID,
        delivery: str,
        streams: list[str],
        event_types: Optional[list[str]] = None,
        filters: Optional[dict[str, Any]] = None,
        webhook_url: Optional[str] = None,
        webhook_secret: Optional[str] = None,
        consumer_group: Optional[str] = None,
    ) -> SubscriptionResponse:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO event_subscriptions
                    (user_id, delivery, streams, event_types, filters,
                     webhook_url, webhook_secret, consumer_group)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, user_id, delivery, streams, event_types, filters,
                          webhook_url, consumer_group, is_active, created_at, updated_at
                """,
                (
                    str(user_id),
                    delivery,
                    streams,
                    event_types,
                    json.dumps(filters or {}),
                    webhook_url,
                    webhook_secret,
                    consumer_group,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_subscription(row)

    def get_subscription(self, subscription_id: UUID) -> Optional[SubscriptionResponse]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, delivery, streams, event_types, filters,
                       webhook_url, consumer_group, is_active, created_at, updated_at
                FROM event_subscriptions WHERE id = %s
                """,
                (str(subscription_id),),
            )
            row = cursor.fetchone()
            return self._row_to_subscription(row) if row else None

    def list_subscriptions(self, user_id: UUID) -> list[SubscriptionResponse]:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, delivery, streams, event_types, filters,
                       webhook_url, consumer_group, is_active, created_at, updated_at
                FROM event_subscriptions WHERE user_id = %s
                ORDER BY created_at DESC
                """,
                (str(user_id),),
            )
            return [self._row_to_subscription(r) for r in cursor.fetchall()]

    def delete_subscription(self, subscription_id: UUID, user_id: UUID) -> bool:
        with self._get_cursor() as cursor:
            cursor.execute(
                "DELETE FROM event_subscriptions WHERE id = %s AND user_id = %s",
                (str(subscription_id), str(user_id)),
            )
            return cursor.rowcount > 0

    def get_subscription_by_group(
        self, stream: str, group: str
    ) -> Optional[SubscriptionResponse]:
        """Look up the consumer_group subscription owning ``group`` on ``stream``.

        The subscription row is the authority for consumer-group
        ownership: read/ack endpoints resolve group -> row -> owner.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, delivery, streams, event_types, filters,
                       webhook_url, consumer_group, is_active, created_at, updated_at
                FROM event_subscriptions
                WHERE delivery = 'consumer_group'
                  AND consumer_group = %s
                  AND %s = ANY(streams)
                  AND is_active = true
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (group, stream),
            )
            row = cursor.fetchone()
            return self._row_to_subscription(row) if row else None

    def get_webhook_subscriptions_for_stream(
        self, stream: str
    ) -> list[dict[str, Any]]:
        """Get active webhook subscriptions matching a stream.

        Note: webhook_secret is intentionally excluded to avoid leaking
        it through in-memory dicts or log contexts. The secret is fetched
        separately in get_pending_deliveries for actual delivery.
        """
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT id, user_id, streams, event_types, filters,
                       webhook_url
                FROM event_subscriptions
                WHERE delivery = 'webhook'
                  AND is_active = true
                  AND %s = ANY(streams)
                """,
                (stream,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ------------------------------------------------------------------
    # Webhook deliveries
    # ------------------------------------------------------------------

    def create_webhook_delivery(
        self,
        subscription_id: UUID,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> UUID:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO webhook_deliveries
                    (subscription_id, event_id, event_type, payload, status)
                VALUES (%s, %s, %s, %s, 'pending')
                RETURNING id
                """,
                (str(subscription_id), event_id, event_type, json.dumps(payload)),
            )
            return cursor.fetchone()["id"]

    def get_pending_deliveries(self, limit: int = 50) -> list[dict[str, Any]]:
        """Get deliveries that need to be sent or retried."""
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                SELECT d.id, d.subscription_id, d.event_id, d.event_type,
                       d.payload, d.status, d.attempts, d.next_retry_at,
                       s.webhook_url, s.webhook_secret
                FROM webhook_deliveries d
                JOIN event_subscriptions s ON d.subscription_id = s.id
                WHERE d.status IN ('pending', 'failed')
                  AND (d.next_retry_at IS NULL OR d.next_retry_at <= now())
                  AND s.is_active = true
                ORDER BY d.created_at ASC
                LIMIT %s
                FOR UPDATE OF d SKIP LOCKED
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def update_delivery_status(
        self,
        delivery_id: UUID,
        status: str,
        response_code: Optional[int] = None,
        error_message: Optional[str] = None,
    ) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE webhook_deliveries
                SET status = %s, response_code = %s, error_message = %s,
                    last_attempt_at = now(), attempts = attempts + 1
                WHERE id = %s
                """,
                (status, response_code, error_message, str(delivery_id)),
            )

    def mark_delivery_retry(
        self, delivery_id: UUID, next_retry_at: datetime
    ) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE webhook_deliveries
                SET status = 'failed', next_retry_at = %s,
                    last_attempt_at = now(), attempts = attempts + 1
                WHERE id = %s
                """,
                (next_retry_at, str(delivery_id)),
            )

    def mark_delivery_exhausted(
        self,
        delivery_id: UUID,
        error_message: Optional[str] = None,
    ) -> None:
        with self._get_cursor() as cursor:
            cursor.execute(
                """
                UPDATE webhook_deliveries
                SET status = 'exhausted', error_message = %s,
                    last_attempt_at = now(), attempts = attempts + 1
                WHERE id = %s
                """,
                (error_message, str(delivery_id)),
            )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_subscription(row: dict[str, Any]) -> SubscriptionResponse:
        filters = row.get("filters") or {}
        if isinstance(filters, str):
            filters = json.loads(filters)
        return SubscriptionResponse(
            id=row["id"],
            user_id=row["user_id"],
            delivery=DeliveryMethod(row["delivery"]),
            streams=row["streams"],
            event_types=row.get("event_types"),
            filters=filters,
            webhook_url=row.get("webhook_url"),
            consumer_group=row.get("consumer_group"),
            is_active=row["is_active"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
