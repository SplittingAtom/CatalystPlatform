"""CAT-198 AC-4: identity events reach catalyst.system.events, queryable via query_event_log.

Hermetic end to end, with no Valkey and no cluster:

  audit write -> core.auth_events -> publish_auth_event envelope
  -> the firehose fields the Event Hub mirrors onto events:all
  -> the real EventLogDrain ingest + flush
  -> a real Iceberg table (PyIceberg SqlCatalog on sqlite + local warehouse)
  -> the exact SQL the query_event_log MCP tool sends, executed in DuckDB.

It also pins the security default. ``events:auth`` is EXCLUDED from the
durable log unless an operator opts in (``EVENT_LOG_EXCLUDED_STREAMS``),
because the lake has no per-table ACL (config/settings.py).
"""

import json
from unittest.mock import MagicMock
from uuid import uuid4

import duckdb
import httpx
import pytest

import core.auth_events as auth_events
import core.event_publishers as pubs
from core import event_types
from core.event_log import EVENT_LOG_ARROW_SCHEMA
from core.event_log_drain import EventLogDrain
from models.auth import AuditEventType
from tests.unit.test_mcp_server import _fake_ctx, _patched_client

TARGET = uuid4()


def _drain(**overrides):
    from config.settings import EventLogConfig

    config = EventLogConfig()
    for key, value in overrides.items():
        object.__setattr__(config, key, value)
    return EventLogDrain(config=config, consumer_name="test-pod")


def _firehose_fields(monkeypatch):
    """Publish a real user.deactivated identity event; return its events:all fields."""
    captured = []
    monkeypatch.setattr(auth_events, "_hub_available", lambda: True)
    monkeypatch.setattr(pubs, "_safe_publish",
                        lambda stream, event: captured.append((stream, event)) or "1-0")
    auth_events.record_audit_event(
        AuditEventType.USER_DELETED, actor_id=uuid4(),
        details={"deleted_user_id": str(TARGET), "hard": False},
    )
    [(stream, envelope)] = captured
    assert stream == "events:auth"
    # What core/event_hub.py mirrors onto the events:all firehose.
    return {**envelope.to_stream_dict(), "stream": stream}


@pytest.fixture
def iceberg_table(tmp_path):
    from pyiceberg.catalog.sql import SqlCatalog

    catalog = SqlCatalog("t", uri=f"sqlite:///{tmp_path}/catalog.db",
                         warehouse=f"file://{tmp_path}/warehouse")
    catalog.create_namespace("catalyst_system")
    return catalog.create_table(("catalyst_system", "events"), schema=EVENT_LOG_ARROW_SCHEMA)


async def _query_event_log_sql(where):
    """The SQL the real query_event_log MCP tool sends to /query/sql."""
    from mcp_server.server import build_mcp

    captured = {}

    def handler(request):
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"row_count": 0})

    tool = next(t for t in build_mcp()._tool_manager.list_tools() if t.name == "query_event_log")
    with _patched_client(handler):
        await tool.fn(ctx=_fake_ctx(), where=where, limit=10)
    return captured["sql"]


def test_default_config_keeps_auth_events_out_of_the_lake(monkeypatch):
    drain = _drain()
    hub = MagicMock()
    drain._ingest_entries(hub, [("1-0", _firehose_fields(monkeypatch))])
    assert drain._buffer == []  # acked, not persisted
    assert hub.ack.call_args[0][2:] == ("1-0",)


@pytest.mark.anyio
async def test_opted_in_auth_events_land_and_are_queryable(monkeypatch, iceberg_table):
    drain = _drain(excluded_streams=())
    catalog = MagicMock()
    catalog.get_table.return_value = iceberg_table
    drain._catalog = catalog
    hub = MagicMock()

    drain._ingest_entries(hub, [("1700000000000-0", _firehose_fields(monkeypatch))])
    drain._flush(hub)

    hub.ack.assert_called()  # acked only after the Iceberg append succeeded
    events = iceberg_table.refresh().scan().to_arrow()
    assert events.num_rows == 1

    sql = await _query_event_log_sql(
        f"stream = 'events:auth' AND event_type = '{event_types.USER_DEACTIVATED}'")
    con = duckdb.connect()
    con.register("drained", events)
    con.execute("ATTACH ':memory:' AS catalyst")
    con.execute("CREATE SCHEMA catalyst.system")
    con.execute("CREATE TABLE catalyst.system.events AS SELECT * FROM drained")
    rows = con.execute(sql).fetch_arrow_table().to_pylist()

    assert len(rows) == 1
    row = rows[0]
    assert row["stream"] == "events:auth"
    assert row["event_type"] == event_types.USER_DEACTIVATED
    assert row["subject_identifier"] == str(TARGET)
    assert json.loads(row["data"])["target_user_id"] == str(TARGET)
