"""Event-log drain: persists the events:all firehose into Iceberg.

Runs in-process with the API as a daemon thread (same shape as
core/event_hub_trimmer.py); ``python -m core.event_log_drain`` runs it
standalone so promotion to its own Deployment is a manifest change, not
a refactor. Consumer groups make multi-replica APIs safe — each entry is
delivered to exactly one consumer.

Loop: XGROUP CREATE (idempotent) -> XREADGROUP on events:all -> buffer
-> flush to Iceberg -> XACK only after the commit succeeds.

Flush policy: every ``flush_interval_seconds`` or ``flush_batch_size``
buffered events, whichever comes first; never flush empty.

Duplicate handling: append-only writes, dedupe at read, plus a restart
check — on startup, entries redelivered from the pending list
(XAUTOCLAIM) are compared against the max persisted entry_id per stream
and dropped if already in the table. That closes the only duplicate
window (a crash between commit and ack) for one table scan per restart.

One-time backfill: on first enablement, each domain stream is read from
0 and entries older than the firehose's first entry are persisted; on
completion the ``event_log:backfill_complete`` marker is written, which
arms age-based stream trimming (see EventHub.trim_streams).
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Read cadence; flush timing is enforced separately by the flush policy.
POLL_INTERVAL_SECONDS = 2.0
# Seconds to wait when the feature flag is off or Valkey is unavailable.
DISABLED_WAIT_SECONDS = 30.0
# Stop reading new entries when the buffer holds this many flush batches
# (Iceberg outage back-pressure; unread entries stay in the stream).
MAX_BUFFERED_BATCHES = 2
# Warn when group lag exceeds this fraction of the firehose MAXLEN.
LAG_WARN_FRACTION = 0.8
# Restart check claims only entries idle at least this long. The API runs
# multiple uvicorn workers, each hosting a drain; with min idle 0 every
# worker would XAUTOCLAIM the same pending entries at startup and each
# would persist them (harmless — dedupe at read — but needless
# duplicates on every restart). A real crash's entries are long idle;
# a concurrent worker's fresh claim is not.
RESTART_CLAIM_MIN_IDLE_MS = 30_000


def _entry_id_tuple(entry_id: str) -> tuple[int, int]:
    """Parse a Valkey stream ID ('ms-seq') into a comparable tuple."""
    try:
        ms, _, seq = entry_id.partition("-")
        return int(ms), int(seq or 0)
    except (ValueError, AttributeError):
        return (0, 0)


class EventLogDrain:
    """Drains events:all into the Iceberg event log."""

    def __init__(
        self,
        config: Optional[Any] = None,
        consumer_name: Optional[str] = None,
    ) -> None:
        if config is None:
            from config.settings import get_settings
            config = get_settings().event_log
        self._config = config
        # Suffix the pod name with the PID: uvicorn workers are separate
        # processes and each hosts a drain — they must not share a
        # consumer identity.
        self._consumer = consumer_name or (
            f"{os.getenv('HOSTNAME', socket.gethostname())}-{os.getpid()}"
        )
        self._catalog: Optional[Any] = None
        self._ready = False
        # Buffer of (entry_id_to_ack | None, row) pairs. Backfilled and
        # reclaimed-but-unverifiable rows carry an ack id of None.
        self._buffer: list[tuple[Optional[str], dict[str, Any]]] = []
        self._last_flush = time.monotonic()

    def _is_excluded(self, stream: str) -> bool:
        """True when ``stream`` must never be persisted to the lake.

        Checks the mandatory list directly, so a config object built without
        it (or with an empty ``excluded_streams``) still cannot persist
        identity events (CAT-208).
        """
        from config.settings import NEVER_PERSISTED_STREAMS

        return stream in NEVER_PERSISTED_STREAMS or stream in self._config.excluded_streams

    # -- dependencies ------------------------------------------------------

    def _get_catalog(self) -> Any:
        if self._catalog is None:
            from core.catalog import Catalog
            self._catalog = Catalog()
        return self._catalog

    def _enabled(self) -> bool:
        try:
            from config.settings import is_feature_enabled
            return is_feature_enabled("event_log_enabled")
        except Exception:
            return False

    # -- lifecycle ---------------------------------------------------------

    def run_cycle(self) -> float:
        """Run one drain cycle. Returns the suggested wait before the next.

        Never raises: an Iceberg/S3 outage backs off without acking and
        must never crash the hosting API process.
        """
        try:
            return self._cycle()
        except Exception as e:
            logger.warning("Event-log drain cycle error: %s", e)
            return DISABLED_WAIT_SECONDS

    def _cycle(self) -> float:
        from core.event_hub import FIREHOSE_STREAM, get_event_hub

        if not self._enabled():
            self._ready = False
            return DISABLED_WAIT_SECONDS

        hub = get_event_hub()
        if hub is None:
            self._ready = False
            return DISABLED_WAIT_SECONDS

        if not self._ready and not self._prepare(hub):
            return DISABLED_WAIT_SECONDS

        # Back-pressure: don't read further while a failed flush backlog
        # is waiting — unread entries are safe in the stream.
        max_buffer = self._config.flush_batch_size * MAX_BUFFERED_BATCHES
        if len(self._buffer) < max_buffer:
            entries = hub.subscribe(
                FIREHOSE_STREAM,
                self._config.consumer_group,
                self._consumer,
                count=self._config.read_count,
            )
            self._ingest_entries(hub, entries)

        due = (
            len(self._buffer) >= self._config.flush_batch_size
            or (
                self._buffer
                and time.monotonic() - self._last_flush
                >= self._config.flush_interval_seconds
            )
        )
        if due:
            self._flush(hub)

        self._warn_on_lag(hub)
        return POLL_INTERVAL_SECONDS

    def _prepare(self, hub: Any) -> bool:
        """Ensure table + consumer group, then restart-check and backfill."""
        from core.event_hub import FIREHOSE_STREAM

        try:
            from core.event_log import ensure_event_log_table
            ensure_event_log_table(self._get_catalog())
        except Exception as e:
            logger.warning("Event-log table ensure failed: %s", e)
            return False

        if not hub.create_consumer_group(
            FIREHOSE_STREAM, self._config.consumer_group, start_id="0"
        ):
            return False

        self._recover_pending(hub)

        if not hub.has_backfill_marker():
            self._run_backfill(hub)

        self._ready = True
        logger.info(
            "Event-log drain ready (consumer=%s, table=%s)",
            self._consumer, self._config.table_identifier,
        )
        return True

    # -- ingest ------------------------------------------------------------

    def _ingest_entries(
        self, hub: Any, entries: list[tuple[str, dict[str, str]]]
    ) -> None:
        from core.event_hub import FIREHOSE_STREAM
        from core.event_log import stream_entry_to_row

        excluded_acks: list[str] = []
        for entry_id, fields in entries:
            stream = fields.get("stream", "")
            if self._is_excluded(stream):
                # Never persisted by design — ack immediately.
                excluded_acks.append(entry_id)
                continue
            self._buffer.append((entry_id, stream_entry_to_row(entry_id, fields)))

        if excluded_acks:
            hub.ack(FIREHOSE_STREAM, self._config.consumer_group, *excluded_acks)

    def _flush(self, hub: Any) -> None:
        """Append the buffer to Iceberg, then XACK. Never flush empty."""
        from core.event_hub import FIREHOSE_STREAM
        from core.event_log import rows_to_arrow

        if not self._buffer:
            return

        rows = [row for _, row in self._buffer]
        try:
            table = self._get_catalog().get_table(self._config.table_identifier)
            table.append(rows_to_arrow(rows))
        except Exception as e:
            logger.warning(
                "Event-log flush failed (%d rows buffered, will retry): %s",
                len(rows), e,
            )
            return

        ack_ids = [entry_id for entry_id, _ in self._buffer if entry_id]
        if ack_ids:
            hub.ack(FIREHOSE_STREAM, self._config.consumer_group, *ack_ids)

        logger.info("Event-log drain flushed %d events", len(rows))
        self._buffer.clear()
        self._last_flush = time.monotonic()

    # -- restart check (decision D-7) ---------------------------------------

    def _recover_pending(self, hub: Any) -> None:
        """Reclaim unacked entries; drop those already persisted."""
        from core.event_hub import FIREHOSE_STREAM
        from core.event_log import stream_entry_to_row

        claimed: list[tuple[str, dict[str, str]]] = []
        while True:
            batch = hub.autoclaim(
                FIREHOSE_STREAM,
                self._config.consumer_group,
                self._consumer,
                min_idle_ms=RESTART_CLAIM_MIN_IDLE_MS,
                count=self._config.read_count,
            )
            if not batch:
                break
            claimed.extend(batch)
            if len(batch) < self._config.read_count:
                break

        if not claimed:
            return

        max_ids = self._max_persisted_ids_by_stream()
        already_acked: list[str] = []
        recovered = 0
        for entry_id, fields in claimed:
            stream = fields.get("stream", "")
            if self._is_excluded(stream):
                already_acked.append(entry_id)
                continue
            if max_ids is not None:
                max_seen = max_ids.get(stream)
                if max_seen is not None and _entry_id_tuple(entry_id) <= max_seen:
                    # Persisted by a previous run that crashed before ack.
                    already_acked.append(entry_id)
                    continue
            self._buffer.append((entry_id, stream_entry_to_row(entry_id, fields)))
            recovered += 1

        if already_acked:
            hub.ack(
                FIREHOSE_STREAM, self._config.consumer_group, *already_acked
            )
        logger.info(
            "Event-log drain restart check: %d pending reclaimed, "
            "%d re-buffered, %d already persisted/excluded",
            len(claimed), recovered, len(already_acked),
        )

    def _max_persisted_ids_by_stream(
        self,
    ) -> Optional[dict[str, tuple[int, int]]]:
        """Max persisted entry_id per origin stream (recent partitions).

        Returns None when the table can't be read — callers then keep all
        reclaimed entries (duplicates are tolerated; dedupe at read).
        """
        try:
            from pyiceberg.expressions import GreaterThanOrEqual

            from core.event_hub import STREAM_RETENTION, FIREHOSE_STREAM

            horizon_days = STREAM_RETENTION[FIREHOSE_STREAM].max_age_days
            now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
            cutoff_iso = (now - timedelta(days=horizon_days + 1)).isoformat()

            table = self._get_catalog().get_table(self._config.table_identifier)
            arrow = table.scan(
                row_filter=GreaterThanOrEqual("ingested_at", cutoff_iso),
                selected_fields=("stream", "entry_id"),
            ).to_arrow()

            max_ids: dict[str, tuple[int, int]] = {}
            for batch in arrow.to_batches():
                streams = batch.column("stream").to_pylist()
                entry_ids = batch.column("entry_id").to_pylist()
                for stream, entry_id in zip(streams, entry_ids):
                    parsed = _entry_id_tuple(entry_id)
                    if parsed > max_ids.get(stream, (-1, -1)):
                        max_ids[stream] = parsed
            return max_ids
        except Exception as e:
            logger.warning(
                "Event-log restart check could not read max entry ids "
                "(keeping all reclaimed entries): %s", e,
            )
            return None

    # -- backfill (decision D-16) --------------------------------------------

    def _run_backfill(self, hub: Any) -> None:
        """Persist domain-stream history that predates the firehose.

        Entries at or after the firehose's first entry are already
        mirrored onto events:all and flow through the consumer group;
        everything older exists only in the domain streams.
        """
        from core.event_hub import FIREHOSE_STREAM, STREAM_RETENTION
        from core.event_log import stream_entry_to_row

        cutoff = self._firehose_start(hub)
        total = 0
        for stream in sorted(STREAM_RETENTION):
            if stream == FIREHOSE_STREAM:
                continue
            if self._is_excluded(stream):
                continue

            rows: list[dict[str, Any]] = []
            last_id = "0"
            reached_cutoff = False
            while not reached_cutoff:
                entries = hub.read(
                    stream, last_id=last_id, count=self._config.read_count
                )
                if not entries:
                    break
                for entry_id, fields in entries:
                    last_id = entry_id
                    if _entry_id_tuple(entry_id) >= cutoff:
                        reached_cutoff = True
                        break
                    rows.append(
                        stream_entry_to_row(
                            entry_id, {**fields, "stream": stream}
                        )
                    )
                    if len(rows) >= self._config.flush_batch_size:
                        self._append_rows(rows)
                        total += len(rows)
                        rows = []
            if rows:
                self._append_rows(rows)
                total += len(rows)

        hub.set_backfill_marker()
        logger.info(
            "Event-log backfill complete: %d historical events persisted; "
            "age-based trimming is now armed.", total,
        )

    def _append_rows(self, rows: list[dict[str, Any]]) -> None:
        from core.event_log import rows_to_arrow

        table = self._get_catalog().get_table(self._config.table_identifier)
        table.append(rows_to_arrow(rows))

    def _firehose_start(self, hub: Any) -> tuple[int, int]:
        """First entry ID of events:all, or now when the stream is empty."""
        from core.event_hub import FIREHOSE_STREAM

        info = hub.stream_info(FIREHOSE_STREAM)
        first = (info or {}).get("first-entry")
        if first and first[0]:
            entry_id = first[0]
            if isinstance(entry_id, bytes):
                entry_id = entry_id.decode()
            return _entry_id_tuple(entry_id)
        return (int(time.time() * 1000), 0)

    # -- observability -------------------------------------------------------

    def _warn_on_lag(self, hub: Any) -> None:
        from core.event_hub import FIREHOSE_STREAM, STREAM_RETENTION

        lag = hub.group_lag(FIREHOSE_STREAM, self._config.consumer_group)
        if lag is None:
            return
        horizon = STREAM_RETENTION[FIREHOSE_STREAM].max_length
        if lag >= horizon * LAG_WARN_FRACTION:
            logger.warning(
                "Event-log drain lag %d is approaching the events:all trim "
                "horizon (%d); events may fall off the hot tier before "
                "being persisted.", lag, horizon,
            )


# ---------------------------------------------------------------------------
# Daemon-thread management (same shape as core/event_hub_trimmer.py)
# ---------------------------------------------------------------------------

_stop_event: Optional[threading.Event] = None
_thread: Optional[threading.Thread] = None


def _drain_loop(stop_event: threading.Event) -> None:
    drain = EventLogDrain()
    while not stop_event.is_set():
        wait = drain.run_cycle()
        stop_event.wait(timeout=wait)


def start_event_log_drain() -> None:
    """Start the background drain daemon thread."""
    global _stop_event, _thread

    if _thread is not None and _thread.is_alive():
        logger.warning("Event-log drain already running")
        return

    _stop_event = threading.Event()
    _thread = threading.Thread(
        target=_drain_loop,
        args=(_stop_event,),
        name="event-log-drain",
        daemon=True,
    )
    _thread.start()
    logger.info("Event-log drain started")


def stop_event_log_drain() -> None:
    """Signal the drain thread to stop and wait for it to finish."""
    global _stop_event, _thread

    if _stop_event is not None:
        _stop_event.set()

    if _thread is not None and _thread.is_alive():
        _thread.join(timeout=10)
        logger.info("Event-log drain stopped")

    _stop_event = None
    _thread = None


def main() -> None:
    """Standalone entrypoint: ``python -m core.event_log_drain``."""
    import signal

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    stop = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        logger.info("Received signal %d, shutting down", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    _drain_loop(stop)


if __name__ == "__main__":
    main()
