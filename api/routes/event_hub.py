"""Event Hub health and stream info endpoints.

Both endpoints are gated by the ``event_hub_enabled`` feature flag.
"""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from config.settings import is_feature_enabled

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/event-hub", tags=["Event Hub"])


def _require_event_hub_enabled() -> None:
    """Raise 404 when the feature flag is off."""
    if not is_feature_enabled("event_hub_enabled"):
        raise HTTPException(status_code=404, detail="Event Hub is not enabled")


@router.get("/health")
def event_hub_health() -> dict[str, Any]:
    """Return Event Hub health status including Valkey connectivity."""
    _require_event_hub_enabled()

    from core.event_hub import get_event_hub

    hub = get_event_hub()
    if hub is None:
        return {
            "status": "unavailable",
            "valkey_connected": False,
            "streams": {},
        }

    return hub.health_check()


@router.get("/streams")
def event_hub_streams() -> dict[str, Any]:
    """List all streams with current length and retention policy."""
    _require_event_hub_enabled()

    from core.event_hub import STREAM_RETENTION, get_event_hub

    hub = get_event_hub()

    streams: dict[str, Any] = {}
    for stream_key, retention in STREAM_RETENTION.items():
        entry: dict[str, Any] = {
            "max_length": retention.max_length,
            "max_age_days": retention.max_age_days,
            "current_length": 0,
        }
        if hub is not None:
            entry["current_length"] = hub.stream_length(stream_key)
        streams[stream_key] = entry

    return {"streams": streams}
