"""Background daemon thread that trims Event Hub streams periodically.

Runs XTRIM on all configured streams every N seconds (default 300 = 5 min).
Follows the same daemon-thread pattern as catalog_health_scheduler.py.

Usage:
    from core.event_hub_trimmer import start_event_hub_trimmer, stop_event_hub_trimmer

    start_event_hub_trimmer()   # called in startup_event
    stop_event_hub_trimmer()    # called in shutdown_event
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Optional

logger = logging.getLogger(__name__)

_stop_event: Optional[threading.Event] = None
_thread: Optional[threading.Thread] = None


def _trim_loop(interval_seconds: int, stop_event: threading.Event) -> None:
    """Trim loop executed by the daemon thread."""
    while not stop_event.is_set():
        try:
            from core.event_hub import get_event_hub

            hub = get_event_hub()
            if hub is not None:
                hub.trim_streams()
        except Exception as e:
            logger.warning("Event Hub trimmer error: %s", e)

        stop_event.wait(timeout=interval_seconds)


def start_event_hub_trimmer(
    interval_seconds: Optional[int] = None,
) -> None:
    """Start the background trimmer daemon thread.

    Args:
        interval_seconds: Seconds between trim runs.
            Defaults to ``EVENT_HUB_TRIM_INTERVAL_SECONDS`` env var or 300.
    """
    global _stop_event, _thread

    if _thread is not None and _thread.is_alive():
        logger.warning("Event Hub trimmer already running")
        return

    if interval_seconds is None:
        interval_seconds = int(
            os.getenv("EVENT_HUB_TRIM_INTERVAL_SECONDS", "300")
        )

    _stop_event = threading.Event()
    _thread = threading.Thread(
        target=_trim_loop,
        args=(interval_seconds, _stop_event),
        name="event-hub-trimmer",
        daemon=True,
    )
    _thread.start()
    logger.info(
        "Event Hub trimmer started (interval=%ds)", interval_seconds,
    )


def stop_event_hub_trimmer() -> None:
    """Signal the trimmer thread to stop and wait for it to finish."""
    global _stop_event, _thread

    if _stop_event is not None:
        _stop_event.set()

    if _thread is not None and _thread.is_alive():
        _thread.join(timeout=5)
        logger.info("Event Hub trimmer stopped")

    _stop_event = None
    _thread = None
