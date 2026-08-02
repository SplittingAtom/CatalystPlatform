"""Iceberg inference log (spec fb278c86 D20): ``catalyst_serving.inference_log``.

The router batches records and POSTs them to the internal endpoint; this
module owns the lakehouse side — table creation (partitioned day + model),
appends, and the 90-day retention sweep. Payload truncation happens in the
router (32 KB, truncate-never-drop); governance is query-time (Shield/GBAC),
so nothing is masked here.
"""

from __future__ import annotations

import datetime as dt
import logging
import random
import time
from typing import Any

import pyarrow as pa

logger = logging.getLogger(__name__)

# Lake identifiers are catalog.namespace.table (3-part) — the spec's
# "catalyst_serving.inference_log" lives as catalog=catalyst_serving,
# namespace=logs: query it as catalyst_serving.logs.inference_log.
NAMESPACE = "catalyst_serving.logs"
TABLE = "inference_log"
IDENTIFIER = f"{NAMESPACE}.{TABLE}"

SCHEMA = pa.schema([
    ("request_id", pa.string()),
    # Naive UTC: the catalog's arrow->Iceberg conversion lands `timestamp`
    # (no tz), so the writer must match to append.
    ("ts", pa.timestamp("us")),
    ("workspace", pa.string()),
    ("project", pa.string()),
    ("model", pa.string()),
    ("deployment_id", pa.string()),
    ("model_version", pa.string()),
    ("key_id", pa.string()),
    ("principal", pa.string()),
    ("source", pa.string()),
    ("request_payload", pa.string()),
    ("response_payload", pa.string()),
    ("latency_ms", pa.float64()),
    ("status", pa.int32()),
    ("truncated", pa.bool_()),
])

_COLUMNS = [f.name for f in SCHEMA]


class InferenceLogStore:
    """Sync (pyiceberg) — call through asyncio.to_thread."""

    def __init__(self):
        self._ready = False

    _instance = None

    def _manager(self):
        if InferenceLogStore._instance is None:
            from core.catalog import Catalog
            InferenceLogStore._instance = Catalog()
        return InferenceLogStore._instance

    def ensure_table(self) -> None:
        if self._ready:
            return
        from models import PartitionField, PartitionTransform
        manager = self._manager()
        try:
            manager.create_table_from_arrow(
                NAMESPACE, TABLE, SCHEMA,
                properties={"catalyst.description":
                            "Model Serving inference log (spec fb278c86 D20)"},
                partition_by=[
                    PartitionField("ts", transform=PartitionTransform.DAY),
                    PartitionField("model"),
                ],
            )
        except Exception as e:
            # Existing table is fine; anything else must surface (the
            # append would fail anyway).
            if "exist" not in str(e).lower():
                raise
            logger.debug("inference_log table ensure: %s", e)
        self._ready = True

    # Router replicas flush independently, so two appends can race for the
    # same Iceberg snapshot. Iceberg's optimistic concurrency rejects the
    # loser ("Table has been updated by another process") — retry rather
    # than drop, since appends are commutative.
    _COMMIT_ATTEMPTS = 6
    _COMMIT_BACKOFF_BASE = 0.35

    def append(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        self.ensure_table()
        now = dt.datetime.now(dt.timezone.utc)
        rows = {name: [] for name in _COLUMNS}
        for r in records:
            for name in _COLUMNS:
                value = r.get(name)
                if name == "ts":
                    value = (dt.datetime.fromisoformat(value)
                             if isinstance(value, str) else (value or now))
                    if value.tzinfo is not None:
                        value = value.astimezone(dt.timezone.utc).replace(tzinfo=None)
                rows[name].append(value)
        table = pa.Table.from_pydict(rows, schema=SCHEMA)
        from core.ingestion import ingest_dataframe

        last_error: Exception | None = None
        for attempt in range(self._COMMIT_ATTEMPTS):
            try:
                return ingest_dataframe(self._manager(), IDENTIFIER, table)
            except Exception as e:
                if "updated by another process" not in str(e) and \
                        "CommitFailed" not in type(e).__name__:
                    raise
                last_error = e
                # Jitter so racing writers don't re-collide in lockstep.
                time.sleep(self._COMMIT_BACKOFF_BASE * (2 ** attempt)
                           * (0.5 + random.random()))
        raise RuntimeError(
            f"inference-log append lost {self._COMMIT_ATTEMPTS} commit races: {last_error}")

    def purge_older_than(self, days: int) -> None:
        """Retention (Helm-tunable, default 90d). Best-effort pyiceberg
        row-level delete."""
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        manager = self._manager()
        table = manager.get_table(IDENTIFIER)
        table.delete(f"ts < '{cutoff.isoformat()}'")
        manager.invalidate_table_cache(IDENTIFIER)
