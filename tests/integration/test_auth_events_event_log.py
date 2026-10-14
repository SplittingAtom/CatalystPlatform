"""CAT-198 AC-4 / CAT-208: identity events never reach catalyst.system.events.

Owner decision (CAT-208): identity events stay out of the lake. The lake has
no per-table ACL, so anything in catalyst.system.events is visible to every
query-module user. Identity events live only in the hot tier (events:auth),
behind user_management GBAC.

Hermetic, with no Valkey and no cluster:

  audit write -> core.auth_events -> publish_auth_event envelope
  -> the firehose fields the Event Hub mirrors onto events:all
  -> the real EventLogDrain ingest, flush and pending recovery
  -> nothing is appended to the Iceberg table, whatever the config says.
"""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

import core.auth_events as auth_events
import core.event_publishers as pubs
from core.event_log_drain import EventLogDrain
from models.auth import AuditEventType

TARGET = uuid4()


def _drain(**overrides):
    from config.settings import EventLogConfig

    config = EventLogConfig()
    for key, value in overrides.items():
        object.__setattr__(config, key, value)
    drain = EventLogDrain(config=config, consumer_name="test-pod")
    drain._catalog = MagicMock()
    return drain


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


@pytest.mark.parametrize("env", [None, "", "events:other"])
def test_identity_events_are_acked_and_never_appended(monkeypatch, env):
    if env is None:
        monkeypatch.delenv("EVENT_LOG_EXCLUDED_STREAMS", raising=False)
    else:
        monkeypatch.setenv("EVENT_LOG_EXCLUDED_STREAMS", env)
    drain = _drain()
    hub = MagicMock()

    with patch.object(drain, "_append_rows") as append:
        drain._ingest_entries(hub, [("1-0", _firehose_fields(monkeypatch))])
        drain._flush(hub)

    assert drain._buffer == []
    assert hub.ack.call_args_list[0][0][2:] == ("1-0",)  # acked so it never redelivers
    append.assert_not_called()


def test_even_a_config_without_the_exclusion_cannot_persist_them(monkeypatch):
    drain = _drain(excluded_streams=())
    hub = MagicMock()
    hub.autoclaim.side_effect = [[("2-0", _firehose_fields(monkeypatch))], []]

    with patch.object(drain, "_append_rows") as append, \
         patch.object(drain, "_max_persisted_ids_by_stream", return_value=None):
        drain._ingest_entries(hub, [("1-0", _firehose_fields(monkeypatch))])
        drain._recover_pending(hub)
        drain._flush(hub)

    assert drain._buffer == []
    append.assert_not_called()
