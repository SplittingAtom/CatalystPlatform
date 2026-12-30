"""Unit tests for Event Hub: event envelope, EventHub class, and event type mapping."""

import json
from unittest.mock import MagicMock, patch

import pytest

from models.events import Actor, ActorType, EventEnvelope, EventMetadata, Subject


# =========================================================================
# EventEnvelope tests
# =========================================================================

class TestEventEnvelope:
    """Serialization roundtrip, defaults, and field validation."""

    def _make_envelope(self, **overrides):
        defaults = {
            "event_type": "table.created",
            "source": "catalog-service",
            "subject": Subject(
                type="table",
                identifier="baseball.mlb_raw.batting",
                catalog="baseball",
                namespace="mlb_raw",
            ),
        }
        defaults.update(overrides)
        return EventEnvelope(**defaults)

    def test_defaults(self):
        env = self._make_envelope()
        assert env.event_type == "table.created"
        assert env.source == "catalog-service"
        assert env.correlation_id  # auto-generated UUID
        assert env.timestamp  # auto-generated ISO timestamp
        assert env.actor.type == ActorType.SYSTEM
        assert env.data == {}
        assert env.metadata.module == "catalog"

    def test_to_stream_dict_keys(self):
        env = self._make_envelope()
        d = env.to_stream_dict()
        expected_keys = {
            "event_type", "source", "timestamp", "correlation_id",
            "actor", "subject", "data", "metadata",
        }
        assert set(d.keys()) == expected_keys

    def test_to_stream_dict_values_are_strings(self):
        env = self._make_envelope(data={"count": 42})
        d = env.to_stream_dict()
        for key, value in d.items():
            assert isinstance(value, str), f"{key} should be str, got {type(value)}"

    def test_roundtrip_serialization(self):
        original = self._make_envelope(
            actor=Actor(type=ActorType.USER, id="user-123", name="alice@test.com"),
            data={"field_count": 12, "tier": "bronze"},
            metadata=EventMetadata(module="catalog", access_level_required="reader", ttl_hours=72),
        )
        stream_dict = original.to_stream_dict()
        restored = EventEnvelope.from_stream_dict(stream_dict)

        assert restored.event_type == original.event_type
        assert restored.source == original.source
        assert restored.timestamp == original.timestamp
        assert restored.correlation_id == original.correlation_id
        assert restored.actor.type == ActorType.USER
        assert restored.actor.id == "user-123"
        assert restored.actor.name == "alice@test.com"
        assert restored.subject.identifier == "baseball.mlb_raw.batting"
        assert restored.subject.catalog == "baseball"
        assert restored.data == {"field_count": 12, "tier": "bronze"}
        assert restored.metadata.ttl_hours == 72

    def test_from_stream_dict_missing_optional_fields(self):
        minimal = {
            "event_type": "test.event",
            "subject": Subject(type="test", identifier="x").model_dump_json(),
            "actor": Actor(type=ActorType.SYSTEM, id="sys").model_dump_json(),
        }
        env = EventEnvelope.from_stream_dict(minimal)
        assert env.event_type == "test.event"
        assert env.source == "unknown"
        assert env.actor.type == ActorType.SYSTEM


# =========================================================================
# EventHub tests
# =========================================================================

class TestEventHub:
    """Test EventHub methods with mocked Valkey client."""

    def _make_hub(self, client_available=True):
        from core.event_hub import EventHub

        mock_valkey = MagicMock()
        mock_client = MagicMock()
        mock_valkey.client = mock_client if client_available else None
        mock_valkey.is_available.return_value = client_available
        hub = EventHub(mock_valkey)
        return hub, mock_client

    def test_publish_success(self):
        hub, mock_client = self._make_hub()
        mock_client.xadd.return_value = "1234567890-0"

        env = EventEnvelope(
            event_type="table.created",
            subject=Subject(type="table", identifier="t"),
        )
        result = hub.publish("events:catalog", env)

        assert result == "1234567890-0"
        # Primary XADD plus the events:all firehose mirror
        assert mock_client.xadd.call_count == 2
        primary = mock_client.xadd.call_args_list[0]
        assert primary[0][0] == "events:catalog"
        assert "event_type" in primary[0][1]

    def test_publish_uses_configured_maxlen(self):
        hub, mock_client = self._make_hub()
        mock_client.xadd.return_value = "1-0"

        env = EventEnvelope(
            event_type="table.created",
            subject=Subject(type="table", identifier="t"),
        )
        hub.publish("events:catalog", env)

        call_kwargs = mock_client.xadd.call_args_list[0][1]
        assert call_kwargs["maxlen"] == 10_000
        assert call_kwargs["approximate"] is True

    def test_publish_custom_maxlen(self):
        hub, mock_client = self._make_hub()
        mock_client.xadd.return_value = "1-0"

        env = EventEnvelope(
            event_type="test",
            subject=Subject(type="t", identifier="t"),
        )
        hub.publish("events:catalog", env, max_len=500)

        call_kwargs = mock_client.xadd.call_args_list[0][1]
        assert call_kwargs["maxlen"] == 500

    def test_publish_error_returns_none(self):
        hub, mock_client = self._make_hub()
        mock_client.xadd.side_effect = Exception("connection lost")

        env = EventEnvelope(
            event_type="test",
            subject=Subject(type="t", identifier="t"),
        )
        result = hub.publish("events:catalog", env)
        assert result is None

    def test_publish_unavailable_returns_none(self):
        hub, _ = self._make_hub(client_available=False)
        env = EventEnvelope(
            event_type="test",
            subject=Subject(type="t", identifier="t"),
        )
        result = hub.publish("events:catalog", env)
        assert result is None

    def test_read_success(self):
        hub, mock_client = self._make_hub()
        mock_client.xread.return_value = [
            ("events:catalog", [("1-0", {"event_type": "table.created"})])
        ]
        result = hub.read("events:catalog")
        assert len(result) == 1
        assert result[0][0] == "1-0"

    def test_read_empty(self):
        hub, mock_client = self._make_hub()
        mock_client.xread.return_value = None
        result = hub.read("events:catalog")
        assert result == []

    def test_read_error(self):
        hub, mock_client = self._make_hub()
        mock_client.xread.side_effect = Exception("fail")
        result = hub.read("events:catalog")
        assert result == []

    def test_create_consumer_group_success(self):
        hub, mock_client = self._make_hub()
        assert hub.create_consumer_group("events:catalog", "test-group") is True
        mock_client.xgroup_create.assert_called_once()

    def test_create_consumer_group_already_exists(self):
        hub, mock_client = self._make_hub()
        mock_client.xgroup_create.side_effect = Exception("BUSYGROUP Consumer Group name already exists")
        assert hub.create_consumer_group("events:catalog", "test-group") is True

    def test_create_consumer_group_error(self):
        hub, mock_client = self._make_hub()
        mock_client.xgroup_create.side_effect = Exception("other error")
        assert hub.create_consumer_group("events:catalog", "test-group") is False

    def test_subscribe_success(self):
        hub, mock_client = self._make_hub()
        mock_client.xreadgroup.return_value = [
            ("events:catalog", [("2-0", {"event_type": "table.dropped"})])
        ]
        result = hub.subscribe("events:catalog", "grp", "consumer-1")
        assert len(result) == 1

    def test_ack_success(self):
        hub, mock_client = self._make_hub()
        mock_client.xack.return_value = 1
        assert hub.ack("events:catalog", "grp", "1-0") == 1

    def test_ack_unavailable(self):
        hub, _ = self._make_hub(client_available=False)
        assert hub.ack("events:catalog", "grp", "1-0") == 0

    def test_stream_length(self):
        hub, mock_client = self._make_hub()
        mock_client.xlen.return_value = 42
        assert hub.stream_length("events:catalog") == 42

    def test_stream_length_unavailable(self):
        hub, _ = self._make_hub(client_available=False)
        assert hub.stream_length("events:catalog") == 0

    def test_stream_info_returns_none_for_missing_stream(self):
        hub, mock_client = self._make_hub()
        mock_client.xinfo_stream.side_effect = Exception("no such key")
        assert hub.stream_info("events:nonexistent") is None

    def test_trim_streams(self):
        from core.event_hub import STREAM_RETENTION

        hub, mock_client = self._make_hub()
        mock_client.xtrim.return_value = 5
        result = hub.trim_streams()
        # Every declared stream should be trimmed, by length and some by age
        assert {s: 10 if r.always_trim_age else 5
                for s, r in STREAM_RETENTION.items()} == result

    def test_trim_streams_no_trims(self):
        hub, mock_client = self._make_hub()
        mock_client.xtrim.return_value = 0
        result = hub.trim_streams()
        assert result == {}

    def test_health_check_healthy(self):
        hub, mock_client = self._make_hub()
        hub._valkey.is_available.return_value = True
        mock_client.xlen.return_value = 10
        mock_client.xinfo_stream.return_value = {"groups": 2}

        result = hub.health_check()
        assert result["status"] == "healthy"
        assert result["valkey_connected"] is True
        assert "events:catalog" in result["streams"]
        assert result["streams"]["events:catalog"]["length"] == 10

    def test_health_check_unhealthy(self):
        hub, _ = self._make_hub()
        hub._valkey.is_available.return_value = False
        result = hub.health_check()
        assert result["status"] == "unhealthy"
        assert result["valkey_connected"] is False


# =========================================================================
# Event type mapping tests
# =========================================================================

class TestEventTypeMapping:
    """Verify all 15 operations are mapped with correct stream routing."""

    def test_all_operations_mapped(self):
        from core.event_type_mapping import CATALOG_EVENT_MAP
        from models.audit import CatalogOperationType

        for op in CatalogOperationType:
            assert op in CATALOG_EVENT_MAP, f"{op} not in CATALOG_EVENT_MAP"

    def test_column_operations_route_to_schema_stream(self):
        from core.event_type_mapping import CATALOG_EVENT_MAP
        from models.audit import CatalogOperationType

        column_ops = [
            CatalogOperationType.ADD_COLUMN,
            CatalogOperationType.DROP_COLUMN,
            CatalogOperationType.RENAME_COLUMN,
            CatalogOperationType.UPDATE_COLUMN,
        ]
        for op in column_ops:
            stream, _ = CATALOG_EVENT_MAP[op]
            assert stream == "events:schema", f"{op} should route to events:schema"

    def test_non_column_operations_route_to_catalog_stream(self):
        from core.event_type_mapping import CATALOG_EVENT_MAP
        from models.audit import CatalogOperationType

        non_column_ops = [
            CatalogOperationType.CREATE_NAMESPACE,
            CatalogOperationType.DROP_NAMESPACE,
            CatalogOperationType.CREATE_TABLE,
            CatalogOperationType.DROP_TABLE,
            CatalogOperationType.DELETE_ROWS,
            CatalogOperationType.CREATE_DOMAIN,
            CatalogOperationType.DROP_DOMAIN,
        ]
        for op in non_column_ops:
            stream, _ = CATALOG_EVENT_MAP[op]
            assert stream == "events:catalog", f"{op} should route to events:catalog"

    def test_event_type_format(self):
        """Event types should be dot-notation strings."""
        from core.event_type_mapping import CATALOG_EVENT_MAP

        for op, (_, event_type) in CATALOG_EVENT_MAP.items():
            assert "." in event_type, f"{op} event_type '{event_type}' should use dot notation"

    def test_mapping_count(self):
        from core.event_type_mapping import CATALOG_EVENT_MAP
        from models.audit import CatalogOperationType

        # Exactly one mapping per audited operation — no extras, no gaps.
        assert len(CATALOG_EVENT_MAP) == len(CatalogOperationType)


# =========================================================================
# Firehose mirror (events:all)
# =========================================================================

class TestFirehoseMirror:
    """Every publish is mirrored onto events:all with an origin marker."""

    def _make_hub(self):
        from core.event_hub import EventHub

        mock_valkey = MagicMock()
        mock_client = MagicMock()
        mock_valkey.client = mock_client
        mock_valkey.is_available.return_value = True
        return EventHub(mock_valkey), mock_client

    def _env(self, event_type="table.created"):
        return EventEnvelope(
            event_type=event_type,
            subject=Subject(type="table", identifier="t"),
        )

    def test_dual_xadd_with_origin_stream_field(self):
        from core.event_hub import FIREHOSE_STREAM, STREAM_RETENTION

        hub, mock_client = self._make_hub()
        mock_client.xadd.return_value = "1-0"

        hub.publish("events:catalog", self._env())

        assert mock_client.xadd.call_count == 2
        firehose_call = mock_client.xadd.call_args_list[1]
        assert firehose_call[0][0] == FIREHOSE_STREAM
        fields = firehose_call[0][1]
        assert fields["stream"] == "events:catalog"
        assert fields["event_type"] == "table.created"
        assert firehose_call[1]["maxlen"] == STREAM_RETENTION[FIREHOSE_STREAM].max_length

    def test_firehose_failure_does_not_fail_primary_publish(self):
        hub, mock_client = self._make_hub()

        def xadd_side_effect(stream, *args, **kwargs):
            if stream == "events:all":
                raise Exception("firehose down")
            return "1-0"

        mock_client.xadd.side_effect = xadd_side_effect
        result = hub.publish("events:catalog", self._env())
        assert result == "1-0"

    def test_direct_publish_to_firehose_is_not_mirrored(self):
        from core.event_hub import FIREHOSE_STREAM

        hub, mock_client = self._make_hub()
        mock_client.xadd.return_value = "1-0"

        hub.publish(FIREHOSE_STREAM, self._env())
        assert mock_client.xadd.call_count == 1

    def test_firehose_pubsub_echo(self):
        hub, mock_client = self._make_hub()
        mock_client.xadd.return_value = "1-0"

        hub.publish("events:catalog", self._env())

        channels = [c[0][0] for c in mock_client.publish.call_args_list]
        assert "pubsub:events:catalog" in channels
        assert "pubsub:events:all" in channels


# =========================================================================
# Age-based trimming interlock
# =========================================================================

class TestAgeTrim:
    """MINID trimming requires the feature flag AND the backfill marker."""

    def _make_hub(self):
        from core.event_hub import EventHub

        mock_valkey = MagicMock()
        mock_client = MagicMock()
        mock_valkey.client = mock_client
        mock_valkey.is_available.return_value = True
        return EventHub(mock_valkey), mock_client

    def _minid_calls(self, mock_client):
        return [
            c for c in mock_client.xtrim.call_args_list
            if "minid" in c[1]
        ]

    def _gated_calls(self, mock_client):
        """Age trims of the streams that need the flag and the marker."""
        return [c for c in self._minid_calls(mock_client) if c[0][0] not in self.FOUNDRY]

    FOUNDRY = ("events:serving", "events:compute")

    def test_foundry_streams_are_always_trimmed_by_age_and_exactly(self):
        import time as _time

        hub, mock_client = self._make_hub()
        mock_client.xtrim.return_value = 0
        with patch("config.settings.is_feature_enabled", return_value=False):
            hub.trim_streams()
        calls = self._minid_calls(mock_client)
        assert sorted(c[0][0] for c in calls) == sorted(self.FOUNDRY)
        for c in calls:
            assert c[1]["approximate"] is False
            assert abs(c[1]["minid"] - (_time.time() * 1000 - 14 * 86_400_000)) < 60_000

    def test_only_streams_the_lake_never_saves_skip_the_backfill_marker(self):
        """The marker keeps age trimming from deleting history the drain has
        yet to write. A stream may skip it only if it is never written."""
        from config.settings import NEVER_PERSISTED_STREAMS
        from core.event_hub import STREAM_RETENTION

        skipping = {s for s, r in STREAM_RETENTION.items() if r.always_trim_age}
        assert skipping == set(self.FOUNDRY)
        assert skipping <= set(NEVER_PERSISTED_STREAMS)

    def test_age_trim_off_by_default(self):
        hub, mock_client = self._make_hub()
        mock_client.xtrim.return_value = 0

        with patch("config.settings.is_feature_enabled", return_value=False):
            hub.trim_streams()

        assert self._gated_calls(mock_client) == []
        mock_client.exists.assert_not_called()

    def test_flag_on_without_marker_never_issues_minid(self):
        hub, mock_client = self._make_hub()
        mock_client.xtrim.return_value = 0
        mock_client.exists.return_value = 0  # marker absent

        with patch("config.settings.is_feature_enabled", return_value=True):
            hub.trim_streams()

        assert self._gated_calls(mock_client) == []

    def test_flag_on_with_marker_issues_minid(self):
        import time as _time

        from core.event_hub import STREAM_RETENTION

        hub, mock_client = self._make_hub()
        mock_client.xtrim.return_value = 0
        mock_client.exists.return_value = 1  # marker present

        before_ms = int(_time.time() * 1000)
        with patch("config.settings.is_feature_enabled", return_value=True):
            hub.trim_streams()
        after_ms = int(_time.time() * 1000)

        minid_calls = self._minid_calls(mock_client)
        aged_streams = [
            s for s, r in STREAM_RETENTION.items() if r.max_age_days > 0
        ]
        assert len(minid_calls) == len(aged_streams)

        # Only the two streams the lake never saves are cut to the entry.
        assert {c[0][0] for c in minid_calls if not c[1]["approximate"]} == set(self.FOUNDRY)

        # MINID math: now - max_age_days for the first aged stream
        first_stream = minid_calls[0][0][0]
        retention = STREAM_RETENTION[first_stream]
        minid = minid_calls[0][1]["minid"]
        expected_low = before_ms - retention.max_age_days * 86_400_000
        expected_high = after_ms - retention.max_age_days * 86_400_000
        assert expected_low <= minid <= expected_high

    def test_marker_check_error_disables_age_trim(self):
        hub, mock_client = self._make_hub()
        mock_client.xtrim.return_value = 0
        mock_client.exists.side_effect = Exception("valkey error")

        with patch("config.settings.is_feature_enabled", return_value=True):
            hub.trim_streams()

        assert self._gated_calls(mock_client) == []
