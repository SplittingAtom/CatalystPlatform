"""Module-specific event publishing helpers.

Each function constructs an EventEnvelope and publishes it via
publish_and_fanout(). All follow a fail-safe pattern: exceptions are
caught, logged, and silently swallowed so the caller is never impacted.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _safe_publish(stream: str, event: Any) -> None:
    """Publish an event, swallowing all errors."""
    try:
        from core.event_publisher import publish_and_fanout
        publish_and_fanout(stream, event)
    except Exception as e:
        logger.warning("Event publish error on %s: %s", stream, e)


def _build_envelope(
    event_type: str,
    source: str,
    subject_type: str,
    subject_identifier: str,
    user_id: str = "system",
    user_email: str = "system",
    module: str = "catalog",
    subject_catalog: str = "",
    subject_namespace: str = "",
    data: Optional[dict[str, Any]] = None,
) -> Any:
    """Build an EventEnvelope."""
    from models.events import Actor, ActorType, EventEnvelope, EventMetadata, Subject

    actor_type = ActorType.SYSTEM if user_id == "system" else ActorType.USER
    return EventEnvelope(
        event_type=event_type,
        source=source,
        actor=Actor(type=actor_type, id=str(user_id), name=user_email),
        subject=Subject(
            type=subject_type,
            identifier=subject_identifier,
            catalog=subject_catalog,
            namespace=subject_namespace,
        ),
        data=data or {},
        metadata=EventMetadata(module=module),
    )


def publish_query_event(
    event_type: str,
    sql: str,
    user_id: str = "system",
    user_email: str = "system",
    duration_ms: Optional[float] = None,
    row_count: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """Publish to events:query stream."""
    data: dict[str, Any] = {"sql_preview": sql[:200]}
    if duration_ms is not None:
        data["duration_ms"] = round(duration_ms, 2)
    if row_count is not None:
        data["row_count"] = row_count
    if error:
        data["error"] = error[:500]

    event = _build_envelope(
        event_type=event_type,
        source="query-service",
        subject_type="query",
        subject_identifier=sql[:100],
        user_id=user_id,
        user_email=user_email,
        module="query",
        data=data,
    )
    _safe_publish("events:query", event)


def publish_ingestion_event(
    event_type: str,
    table_identifier: str,
    user_id: str = "system",
    user_email: str = "system",
    source_type: str = "",
    rows: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """Publish to events:ingestion stream."""
    parts = table_identifier.split(".")
    catalog = parts[0] if len(parts) >= 1 else ""
    namespace = parts[1] if len(parts) >= 2 else ""

    data: dict[str, Any] = {"table_identifier": table_identifier}
    if source_type:
        data["source_type"] = source_type
    if rows is not None:
        data["rows"] = rows
    if error:
        data["error"] = error[:500]

    event = _build_envelope(
        event_type=event_type,
        source="ingestion-service",
        subject_type="table",
        subject_identifier=table_identifier,
        user_id=user_id,
        user_email=user_email,
        module="ingestion",
        subject_catalog=catalog,
        subject_namespace=namespace,
        data=data,
    )
    _safe_publish("events:ingestion", event)


def publish_config_event(
    event_type: str,
    config_key: str,
    user_id: str = "system",
    user_email: str = "system",
    old_value: Optional[str] = None,
    new_value: Optional[str] = None,
) -> None:
    """Publish to events:config stream."""
    data: dict[str, Any] = {"config_key": config_key}
    if old_value is not None:
        data["old_value"] = str(old_value)[:200]
    if new_value is not None:
        data["new_value"] = str(new_value)[:200]

    event = _build_envelope(
        event_type=event_type,
        source="config-service",
        subject_type="config",
        subject_identifier=config_key,
        user_id=user_id,
        user_email=user_email,
        module="configurations",
        data=data,
    )
    _safe_publish("events:config", event)


def publish_auth_event(
    event_type: str,
    user_id: str = "system",
    user_email: str = "system",
    ip_address: Optional[str] = None,
    target_user_id: Optional[str] = None,
    target_email: Optional[str] = None,
) -> None:
    """Publish to events:auth stream."""
    data: dict[str, Any] = {}
    if ip_address:
        data["ip_address"] = ip_address
    if target_user_id:
        data["target_user_id"] = target_user_id
    if target_email:
        data["target_email"] = target_email

    event = _build_envelope(
        event_type=event_type,
        source="auth-service",
        subject_type="user",
        subject_identifier=user_email,
        user_id=user_id,
        user_email=user_email,
        module="user_management",
        data=data,
    )
    _safe_publish("events:auth", event)
