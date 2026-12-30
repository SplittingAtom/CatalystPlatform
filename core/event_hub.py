"""Event Hub — Valkey Streams wrapper for real-time event publishing.

Provides a singleton EventHub class that publishes, reads, and manages
Valkey Streams. Uses a separate Valkey DB (default: 1) so events are
isolated from the cache/rate-limiting DB (0).

Usage:
    from core.event_hub import get_event_hub

    hub = get_event_hub()
    if hub is not None:
        hub.publish("events:catalog", event_envelope)
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

from core.valkey_client import ValkeyClient

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Stream retention configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StreamRetention:
    """Retention policy for a single stream."""

    max_length: int
    max_age_days: int


# Unified firehose: every publish to a domain stream is mirrored here.
FIREHOSE_STREAM = "events:all"

# Valkey key written by the event-log drain after its one-time backfill
# pass. Age-based trimming (XTRIM MINID) is mechanically impossible until
# this marker exists — the first MINID trim is destructive, and running
# it before the drain has persisted pre-existing history would silently
# discard months of events.
BACKFILL_COMPLETE_KEY = "event_log:backfill_complete"

STREAM_RETENTION: dict[str, StreamRetention] = {
    "events:catalog": StreamRetention(max_length=10_000, max_age_days=30),
    "events:schema": StreamRetention(max_length=10_000, max_age_days=30),
    "events:auth": StreamRetention(max_length=50_000, max_age_days=7),
    "events:query": StreamRetention(max_length=50_000, max_age_days=3),
    "events:ingestion": StreamRetention(max_length=25_000, max_age_days=14),
    "events:config": StreamRetention(max_length=5_000, max_age_days=90),
    "events:scheduler": StreamRetention(max_length=25_000, max_age_days=14),
    "events:workloads": StreamRetention(max_length=25_000, max_age_days=7),
    "events:storage": StreamRetention(max_length=5_000, max_age_days=30),
    "events:system": StreamRetention(max_length=10_000, max_age_days=7),
    "events:features": StreamRetention(max_length=10_000, max_age_days=30),
    # Model Gateway usage/attribution stream (WS 3a9ef509). Sized for busy
    # notebook/agent traffic; the Usage page rolls up from here.
    "events:models": StreamRetention(max_length=50_000, max_age_days=14),
    # Foundry streams (CAT-396): model deployments and registry
    # (events:serving), Runtimes and applications (events:compute). Each entry
    # belongs to one Workspace; core/event_scope.py decides who receives it.
    # Sized like events:ingestion, the other "something was deployed or
    # failed" stream, so a subscriber that is down for days loses nothing.
    "events:serving": StreamRetention(max_length=25_000, max_age_days=14),
    "events:compute": StreamRetention(max_length=25_000, max_age_days=14),
    # Agent coordination streams (spec §4.2). Logical topics ride these
    # via subject.identifier — see docs/event-hub-agent-development.md.
    "agents:tasks": StreamRetention(max_length=25_000, max_age_days=7),
    "agents:results": StreamRetention(max_length=25_000, max_age_days=7),
    "agents:messages": StreamRetention(max_length=50_000, max_age_days=3),
    "agents:status": StreamRetention(max_length=10_000, max_age_days=1),
    # The firehose must hold at least as much history as its busiest
    # constituent (events:query, 50K); 100K also buys days of buffer for
    # a drain outage.
    FIREHOSE_STREAM: StreamRetention(max_length=100_000, max_age_days=7),
}


# ---------------------------------------------------------------------------
# EventHub
# ---------------------------------------------------------------------------

class EventHub:
    """Wraps Valkey Streams for event publishing and consumption.

    Every public method is fail-safe: exceptions are caught, logged,
    and a safe default is returned. The caller is *never* impacted by
    Event Hub failures.
    """

    def __init__(self, valkey_client: ValkeyClient) -> None:
        self._valkey = valkey_client

    # -- publishing --------------------------------------------------------

    def publish(
        self,
        stream: str,
        event: Any,
        max_len: Optional[int] = None,
    ) -> Optional[str]:
        """Publish an event to a stream via XADD.

        Args:
            stream: Stream key (e.g. ``events:catalog``).
            event: An ``EventEnvelope`` (must have ``to_stream_dict()``).
            max_len: Approximate MAXLEN for the stream. Defaults to the
                     configured retention for the stream.

        Returns:
            The stream entry ID on success, ``None`` on failure.
        """
        client = self._valkey.client
        if client is None:
            return None

        try:
            if max_len is None:
                retention = STREAM_RETENTION.get(stream)
                max_len = retention.max_length if retention else 10_000

            fields = event.to_stream_dict()
            entry_id: str = client.xadd(
                stream, fields, maxlen=max_len, approximate=True
            )

            try:
                from core.metrics import EVENTS_PUBLISHED_TOTAL
                EVENTS_PUBLISHED_TOTAL.labels(
                    stream=stream,
                    event_type=fields.get("event_type", "unknown"),
                ).inc()
            except Exception:
                pass

            # Best-effort pub/sub fanout for real-time SSE consumers
            try:
                import json as _json
                pubsub_payload = _json.dumps({
                    "entry_id": entry_id,
                    **fields,
                })
                client.publish(f"pubsub:{stream}", pubsub_payload)
            except Exception:
                pass  # pub/sub is best-effort

            # Mirror every event onto the unified firehose. One choke
            # point catches every producer; failure never affects the
            # primary publish.
            if stream != FIREHOSE_STREAM:
                try:
                    firehose_fields = {**fields, "stream": stream}
                    firehose_id: str = client.xadd(
                        FIREHOSE_STREAM,
                        firehose_fields,
                        maxlen=STREAM_RETENTION[FIREHOSE_STREAM].max_length,
                        approximate=True,
                    )
                    try:
                        from core.metrics import EVENTS_PUBLISHED_TOTAL
                        EVENTS_PUBLISHED_TOTAL.labels(
                            stream=FIREHOSE_STREAM,
                            event_type=fields.get("event_type", "unknown"),
                        ).inc()
                    except Exception:
                        pass
                    try:
                        import json as _json
                        client.publish(
                            f"pubsub:{FIREHOSE_STREAM}",
                            _json.dumps({
                                "entry_id": firehose_id,
                                **firehose_fields,
                            }),
                        )
                    except Exception:
                        pass  # pub/sub is best-effort
                except Exception as e:
                    logger.warning(
                        "Event Hub firehose mirror error for %s: %s", stream, e
                    )

            return entry_id
        except Exception as e:
            logger.warning("Event Hub publish error on %s: %s", stream, e)
            try:
                from core.metrics import EVENTS_PUBLISH_ERRORS_TOTAL
                EVENTS_PUBLISH_ERRORS_TOTAL.labels(stream=stream).inc()
            except Exception:
                pass
            return None

    # -- reading -----------------------------------------------------------

    def read(
        self,
        stream: str,
        last_id: str = "0",
        count: int = 100,
    ) -> list[tuple[str, dict[str, str]]]:
        """Simple read (XREAD) for polling.

        Returns:
            List of ``(entry_id, fields)`` tuples, or empty list on error.
        """
        client = self._valkey.client
        if client is None:
            return []

        try:
            result = client.xread({stream: last_id}, count=count)
            if not result:
                return []
            # result is [(stream_name, [(id, fields), ...])]
            return result[0][1]
        except Exception as e:
            logger.warning("Event Hub read error on %s: %s", stream, e)
            return []

    def read_recent(
        self,
        stream: str,
        count: int = 1000,
    ) -> list[tuple[str, dict[str, str]]]:
        """Read the ``count`` MOST RECENT entries (XREVRANGE), newest first.

        Unlike ``read`` (oldest-first XREAD), this is what usage/rollup
        consumers want. Returns ``(entry_id, fields)`` tuples or [] on error.
        """
        client = self._valkey.client
        if client is None:
            return []
        try:
            return client.xrevrange(stream, "+", "-", count=count)
        except Exception as e:
            logger.warning("Event Hub read_recent error on %s: %s", stream, e)
            return []

    # -- consumer groups ---------------------------------------------------

    def create_consumer_group(
        self,
        stream: str,
        group: str,
        start_id: str = "0",
    ) -> bool:
        """Create a consumer group (idempotent).

        Returns ``True`` on success or if the group already exists.
        """
        client = self._valkey.client
        if client is None:
            return False

        try:
            client.xgroup_create(stream, group, id=start_id, mkstream=True)
            return True
        except Exception as e:
            # "BUSYGROUP Consumer Group name already exists"
            if "BUSYGROUP" in str(e):
                return True
            logger.warning(
                "Event Hub create_consumer_group error (%s/%s): %s",
                stream, group, e,
            )
            return False

    def subscribe(
        self,
        stream: str,
        group: str,
        consumer: str,
        count: int = 10,
        block_ms: Optional[int] = None,
    ) -> list[tuple[str, dict[str, str]]]:
        """Read from a consumer group (XREADGROUP).

        Returns:
            List of ``(entry_id, fields)`` tuples, or empty list.
        """
        client = self._valkey.client
        if client is None:
            return []

        try:
            kwargs: dict[str, Any] = {
                "groupname": group,
                "consumername": consumer,
                "streams": {stream: ">"},
                "count": count,
            }
            if block_ms is not None:
                kwargs["block"] = block_ms

            result = client.xreadgroup(**kwargs)
            if not result:
                return []
            return result[0][1]
        except Exception as e:
            logger.warning(
                "Event Hub subscribe error (%s/%s/%s): %s",
                stream, group, consumer, e,
            )
            return []

    def ack(self, stream: str, group: str, *entry_ids: str) -> int:
        """Acknowledge entries in a consumer group (XACK).

        Returns:
            Number of entries acknowledged.
        """
        client = self._valkey.client
        if client is None:
            return 0

        try:
            return client.xack(stream, group, *entry_ids)
        except Exception as e:
            logger.warning(
                "Event Hub ack error (%s/%s): %s", stream, group, e,
            )
            return 0

    # -- guardrail KV (dedupe / rate limit) --------------------------------

    def dedupe_reserve(self, key: str, ttl_seconds: int) -> bool:
        """Reserve a dedupe key (SET NX EX). True if newly reserved (proceed),
        False if it already exists (a duplicate — skip). Fail-OPEN: if the hub
        is unavailable, returns True so dispatch is never silently blocked."""
        client = self._valkey.client
        if client is None:
            return True
        try:
            return bool(client.set(key, "1", nx=True, ex=max(1, ttl_seconds)))
        except Exception as e:
            logger.warning("Event Hub dedupe_reserve error (%s): %s", key, e)
            return True

    def dedupe_release(self, key: str) -> None:
        """Release a dedupe reservation (used when the spawn it guarded failed,
        so a retry can re-reserve)."""
        client = self._valkey.client
        if client is None:
            return
        try:
            client.delete(key)
        except Exception as e:
            logger.warning("Event Hub dedupe_release error (%s): %s", key, e)

    def rate_incr(self, key: str, window_seconds: int) -> int:
        """Increment a fixed-window rate counter; sets the TTL on first hit.
        Returns the current count (0 on error → fail-open at the caller)."""
        client = self._valkey.client
        if client is None:
            return 0
        try:
            n = int(client.incr(key))
            if n == 1:
                client.expire(key, max(1, window_seconds))
            return n
        except Exception as e:
            logger.warning("Event Hub rate_incr error (%s): %s", key, e)
            return 0

    def autoclaim(
        self,
        stream: str,
        group: str,
        consumer: str,
        min_idle_ms: int = 0,
        count: int = 100,
    ) -> list[tuple[str, dict[str, str]]]:
        """Claim pending (delivered but unacked) entries via XAUTOCLAIM.

        Used by the drain's restart check: entries redelivered here may
        already have been persisted by a crash between commit and ack.

        Returns:
            List of ``(entry_id, fields)`` tuples, or empty list.
        """
        client = self._valkey.client
        if client is None:
            return []

        try:
            result = client.xautoclaim(
                stream, group, consumer,
                min_idle_time=min_idle_ms,
                start_id="0-0",
                count=count,
            )
            # redis-py returns (next_start, entries) or
            # (next_start, entries, deleted_ids) depending on version.
            entries = result[1] if len(result) >= 2 else []
            return [(eid, fields) for eid, fields in entries if fields]
        except Exception as e:
            logger.warning(
                "Event Hub autoclaim error (%s/%s): %s", stream, group, e,
            )
            return []

    def group_lag(self, stream: str, group: str) -> Optional[int]:
        """Return the consumer group's lag (undelivered entries), if known."""
        client = self._valkey.client
        if client is None:
            return None

        try:
            for info in client.xinfo_groups(stream):
                if info.get("name") == group:
                    return info.get("lag")
            return None
        except Exception as e:
            logger.warning(
                "Event Hub group_lag error (%s/%s): %s", stream, group, e,
            )
            return None

    def destroy_consumer_group(self, stream: str, group: str) -> bool:
        """Destroy a consumer group (XGROUP DESTROY)."""
        client = self._valkey.client
        if client is None:
            return False

        try:
            client.xgroup_destroy(stream, group)
            return True
        except Exception as e:
            logger.warning(
                "Event Hub destroy_consumer_group error (%s/%s): %s",
                stream, group, e,
            )
            return False

    # -- backfill marker ---------------------------------------------------

    def has_backfill_marker(self) -> bool:
        """Whether the event-log drain's backfill pass has completed."""
        client = self._valkey.client
        if client is None:
            return False
        try:
            return bool(client.exists(BACKFILL_COMPLETE_KEY))
        except Exception as e:
            logger.warning("Event Hub backfill-marker read error: %s", e)
            return False

    def set_backfill_marker(self) -> bool:
        """Write the backfill-complete marker (arms age-based trimming)."""
        client = self._valkey.client
        if client is None:
            return False
        try:
            from datetime import datetime, timezone
            client.set(
                BACKFILL_COMPLETE_KEY,
                datetime.now(timezone.utc).isoformat(),
            )
            return True
        except Exception as e:
            logger.warning("Event Hub backfill-marker write error: %s", e)
            return False

    # -- stream info -------------------------------------------------------

    def stream_info(self, stream: str) -> Optional[dict[str, Any]]:
        """Get stream info via XINFO STREAM.

        Returns ``None`` if the stream does not exist or on error.
        """
        client = self._valkey.client
        if client is None:
            return None

        try:
            return client.xinfo_stream(stream)
        except Exception as e:
            if "no such key" in str(e).lower():
                return None
            logger.warning("Event Hub stream_info error on %s: %s", stream, e)
            return None

    def stream_length(self, stream: str) -> int:
        """Get the number of entries in a stream (XLEN)."""
        client = self._valkey.client
        if client is None:
            return 0

        try:
            return client.xlen(stream)
        except Exception as e:
            logger.warning("Event Hub stream_length error on %s: %s", stream, e)
            return 0

    # -- trimming ----------------------------------------------------------

    def trim_streams(self) -> dict[str, int]:
        """Trim all known streams per retention config.

        Always enforces MAXLEN. Age-based trimming (XTRIM MINID against
        each stream's ``max_age_days``) additionally requires BOTH:

        1. the ``event_hub_age_trim_enabled`` feature flag (default off) —
           the operator saying "I want age-trim", and
        2. the ``event_log:backfill_complete`` marker written by the
           event-log drain after its one-time backfill pass — the system
           deciding it is safe. The first MINID trim is destructive
           (e.g. events:query declares 3 days but 50K MAXLEN — months of
           history on a quiet deployment would vanish in one cycle), so
           the ordering is enforced in code, not in a runbook.

        Returns:
            Dict mapping stream key to number of entries trimmed.
        """
        client = self._valkey.client
        if client is None:
            return {}

        age_trim = self._age_trim_active(client)

        results: dict[str, int] = {}
        now_ms = int(time.time() * 1000)
        for stream, retention in STREAM_RETENTION.items():
            try:
                trimmed = client.xtrim(
                    stream, maxlen=retention.max_length, approximate=True
                )
                if age_trim and retention.max_age_days > 0:
                    min_id = now_ms - retention.max_age_days * 86_400_000
                    trimmed += client.xtrim(
                        stream, minid=min_id, approximate=True
                    )
                if trimmed > 0:
                    results[stream] = trimmed
            except Exception as e:
                logger.warning("Event Hub trim error on %s: %s", stream, e)

        if results:
            logger.info("Event Hub trimmed streams: %s", results)
        return results

    def _age_trim_active(self, client: Any) -> bool:
        """Whether age-based (MINID) trimming may run this cycle."""
        try:
            from config.settings import is_feature_enabled
            if not is_feature_enabled("event_hub_age_trim_enabled"):
                return False
        except Exception:
            return False

        try:
            if bool(client.exists(BACKFILL_COMPLETE_KEY)):
                return True
        except Exception as e:
            logger.warning("Event Hub backfill-marker check failed: %s", e)
            return False

        logger.info(
            "Age-based trim is armed (event_hub_age_trim_enabled=true) but "
            "waiting for the %s marker written by the event-log drain's "
            "backfill pass; MINID trimming skipped this cycle.",
            BACKFILL_COMPLETE_KEY,
        )
        return False

    # -- health ------------------------------------------------------------

    def health_check(self) -> dict[str, Any]:
        """Check Valkey connectivity and stream status."""
        result: dict[str, Any] = {
            "status": "unhealthy",
            "valkey_connected": False,
            "streams": {},
        }

        if not self._valkey.is_available():
            return result

        result["valkey_connected"] = True
        result["status"] = "healthy"

        for stream in STREAM_RETENTION:
            length = self.stream_length(stream)
            info = self.stream_info(stream)
            stream_status: dict[str, Any] = {"length": length}
            if info:
                groups = info.get("groups", 0)
                stream_status["groups"] = groups
            result["streams"][stream] = stream_status

            try:
                from core.metrics import EVENTS_STREAM_LENGTH
                EVENTS_STREAM_LENGTH.labels(stream=stream).set(length)
            except Exception:
                pass

        return result

    def get_pubsub(self) -> Optional[Any]:
        """Get a Valkey Pub/Sub object for SSE consumers.

        Returns ``None`` if Valkey is unavailable.
        """
        client = self._valkey.client
        if client is None:
            return None
        try:
            return client.pubsub()
        except Exception as e:
            logger.warning("Event Hub get_pubsub error: %s", e)
            return None

    def close(self) -> None:
        """Close the underlying Valkey connection."""
        self._valkey.close()


# ---------------------------------------------------------------------------
# Singleton management
# ---------------------------------------------------------------------------

_event_hub: Optional[EventHub] = None
_event_hub_lock = threading.Lock()


def get_event_hub() -> Optional[EventHub]:
    """Get the global EventHub singleton.

    Returns ``None`` when the ``event_hub_enabled`` feature flag is off
    or when Valkey is unavailable.
    """
    global _event_hub

    # Always check the feature flag first so disabling it takes effect
    # without requiring a restart or explicit close_event_hub() call.
    try:
        from config.settings import is_feature_enabled
        if not is_feature_enabled("event_hub_enabled"):
            return None
    except Exception:
        return None

    if _event_hub is not None:
        return _event_hub

    with _event_hub_lock:
        if _event_hub is not None:
            return _event_hub

        try:
            client = ValkeyClient(
                host=os.getenv("VALKEY_HOST", "localhost"),
                port=int(os.getenv("VALKEY_PORT", "6379")),
                db=int(os.getenv("EVENT_HUB_VALKEY_DB", "1")),
                password=os.getenv("VALKEY_PASSWORD") or None,
                max_connections=int(os.getenv("EVENT_HUB_MAX_CONNECTIONS", "10")),
            )

            if not client.is_available():
                logger.warning("Event Hub Valkey not available, hub disabled")
                return None

            _event_hub = EventHub(client)
            logger.info("Event Hub initialized (Valkey DB %s)", os.getenv("EVENT_HUB_VALKEY_DB", "1"))
            return _event_hub
        except Exception as e:
            logger.warning("Failed to initialize Event Hub: %s", e)
            return None


def close_event_hub() -> None:
    """Close and reset the global EventHub singleton."""
    global _event_hub

    with _event_hub_lock:
        if _event_hub is not None:
            _event_hub.close()
            _event_hub = None
