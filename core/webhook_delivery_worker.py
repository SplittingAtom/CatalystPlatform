"""Background daemon thread for delivering webhook events.

Polls the webhook_deliveries table for pending/retry-due records and
delivers them with HMAC-SHA256 signed payloads.

Usage:
    from core.webhook_delivery_worker import start_webhook_delivery_worker, stop_webhook_delivery_worker

    start_webhook_delivery_worker()   # called in startup_event
    stop_webhook_delivery_worker()    # called in shutdown_event
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

_stop_event: Optional[threading.Event] = None
_thread: Optional[threading.Thread] = None

# Exponential backoff intervals in seconds: 10s, 40s, 160s, 640s, 2560s
RETRY_BACKOFF = [10, 40, 160, 640, 2560]
MAX_RETRIES = 5


def _compute_signature(payload_bytes: bytes, secret: str) -> str:
    """Compute HMAC-SHA256 signature for webhook payload."""
    return hmac.new(secret.encode(), payload_bytes, hashlib.sha256).hexdigest()


def _deliver_single(delivery: dict[str, Any]) -> None:
    """Attempt to deliver a single webhook."""
    import httpx

    from config.settings import get_app_db_uri
    from core.event_subscription_repository import EventSubscriptionRepository

    conn_string = get_app_db_uri()
    if not conn_string:
        return

    repo = EventSubscriptionRepository(conn_string)
    delivery_id = delivery["id"]
    webhook_url = delivery["webhook_url"]
    webhook_secret = delivery.get("webhook_secret") or ""
    payload = delivery.get("payload") or {}
    event_type = delivery.get("event_type", "unknown")
    event_id = delivery.get("event_id", "")
    attempts = delivery.get("attempts", 0)

    payload_bytes = json.dumps(payload).encode()

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-Event-Type": event_type,
        "X-Event-ID": event_id,
    }

    if (payload.get("metadata") or {}).get("test"):
        # A sample its owner sent to try the subscription (CAT-398).
        headers["X-Event-Test"] = "true"

    if webhook_secret:
        signature = _compute_signature(payload_bytes, webhook_secret)
        headers["X-Webhook-Signature"] = signature

    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.post(webhook_url, content=payload_bytes, headers=headers)

        if 200 <= response.status_code < 300:
            repo.update_delivery_status(
                delivery_id, "delivered", response_code=response.status_code
            )
            try:
                from core.metrics import WEBHOOK_DELIVERIES_TOTAL
                WEBHOOK_DELIVERIES_TOTAL.labels(status="delivered").inc()
            except Exception:
                pass
        else:
            _handle_failure(
                repo, delivery_id, attempts,
                response_code=response.status_code,
                error_message=f"HTTP {response.status_code}",
            )
    except Exception as e:
        _handle_failure(
            repo, delivery_id, attempts,
            error_message=str(e)[:500],
        )


def _handle_failure(
    repo: Any,
    delivery_id: Any,
    attempts: int,
    response_code: Optional[int] = None,
    error_message: Optional[str] = None,
) -> None:
    """Handle a failed delivery attempt with retry or exhaustion."""
    if attempts >= MAX_RETRIES - 1:
        repo.mark_delivery_exhausted(delivery_id, error_message=error_message)
        try:
            from core.metrics import WEBHOOK_DELIVERIES_TOTAL
            WEBHOOK_DELIVERIES_TOTAL.labels(status="exhausted").inc()
        except Exception:
            pass
    else:
        backoff = RETRY_BACKOFF[min(attempts, len(RETRY_BACKOFF) - 1)]
        next_retry = datetime.now(timezone.utc) + timedelta(seconds=backoff)
        repo.mark_delivery_retry(delivery_id, next_retry)
        try:
            from core.metrics import WEBHOOK_DELIVERIES_TOTAL
            WEBHOOK_DELIVERIES_TOTAL.labels(status="failed").inc()
        except Exception:
            pass


def _delivery_loop(interval_seconds: int, stop_event: threading.Event) -> None:
    """Main loop for the webhook delivery worker."""
    while not stop_event.is_set():
        try:
            from config.settings import get_app_db_uri
            from core.event_subscription_repository import EventSubscriptionRepository

            conn_string = get_app_db_uri()
            if conn_string:
                repo = EventSubscriptionRepository(conn_string)
                deliveries = repo.get_pending_deliveries(limit=50)

                for delivery in deliveries:
                    if stop_event.is_set():
                        break
                    try:
                        _deliver_single(delivery)
                    except Exception as e:
                        logger.warning("Webhook delivery error: %s", e)
        except Exception as e:
            logger.warning("Webhook worker error: %s", e)

        stop_event.wait(timeout=interval_seconds)


def start_webhook_delivery_worker(
    interval_seconds: Optional[int] = None,
) -> None:
    """Start the background webhook delivery daemon thread."""
    global _stop_event, _thread

    if _thread is not None and _thread.is_alive():
        logger.warning("Webhook delivery worker already running")
        return

    if interval_seconds is None:
        interval_seconds = int(
            os.getenv("EVENT_HUB_WEBHOOK_POLL_INTERVAL", "10")
        )

    _stop_event = threading.Event()
    _thread = threading.Thread(
        target=_delivery_loop,
        args=(interval_seconds, _stop_event),
        name="webhook-delivery-worker",
        daemon=True,
    )
    _thread.start()
    logger.info(
        "Webhook delivery worker started (interval=%ds)", interval_seconds,
    )


def stop_webhook_delivery_worker() -> None:
    """Signal the worker thread to stop and wait for it to finish."""
    global _stop_event, _thread

    if _stop_event is not None:
        _stop_event.set()

    if _thread is not None and _thread.is_alive():
        _thread.join(timeout=5)
        logger.info("Webhook delivery worker stopped")

    _stop_event = None
    _thread = None
