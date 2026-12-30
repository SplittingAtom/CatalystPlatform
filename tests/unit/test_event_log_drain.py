"""Unit tests for core/event_log_drain.py — the events:all -> Iceberg drain."""

import time
from unittest.mock import MagicMock, patch

import pytest

from core.event_log_drain import EventLogDrain, _entry_id_tuple


def _make_config(**overrides):
    from config.settings import EventLogConfig

    config = EventLogConfig()
    for key, value in overrides.items():
        object.__setattr__(config, key, value)
    return config


def _make_drain(**config_overrides):
    drain = EventLogDrain(
        config=_make_config(**config_overrides), consumer_name="test-pod"
    )
    drain._catalog = MagicMock()
    return drain


def _fields(stream="events:catalog", event_type="table.created"):
    from models.events import EventEnvelope, Subject

    env = EventEnvelope(
        event_type=event_type,
        subject=Subject(type="table", identifier="t"),
    )
    fields = env.to_stream_dict()
    fields["stream"] = stream
    return fields


class TestEntryIdTuple:
    def test_parses_and_orders(self):
        assert _entry_id_tuple("1720000000000-3") == (1720000000000, 3)
        assert _entry_id_tuple("5-0") < _entry_id_tuple("5-1")
        assert _entry_id_tuple("5-9") < _entry_id_tuple("6-0")

    def test_garbage_is_zero(self):
        assert _entry_id_tuple("garbage") == (0, 0)


class TestFlushPolicy:
    def test_never_flushes_empty(self):
        drain = _make_drain()
        hub = MagicMock()
        drain._flush(hub)
        drain._catalog.get_table.assert_not_called()
        hub.ack.assert_not_called()

    def test_ack_only_after_successful_append(self):
        drain = _make_drain()
        hub = MagicMock()
        drain._ingest_entries(hub, [("1-0", _fields()), ("2-0", _fields())])

        calls = []
        table = MagicMock()
        table.append.side_effect = lambda *_: calls.append("append")
        hub.ack.side_effect = lambda *a: calls.append("ack") or 2
        drain._catalog.get_table.return_value = table

        drain._flush(hub)

        assert calls == ["append", "ack"]
        assert drain._buffer == []
        ack_args = hub.ack.call_args[0]
        assert ack_args[0] == "events:all"
        assert set(ack_args[2:]) == {"1-0", "2-0"}

    def test_no_ack_and_buffer_kept_on_append_failure(self):
        drain = _make_drain()
        hub = MagicMock()
        drain._ingest_entries(hub, [("1-0", _fields())])
        hub.ack.reset_mock()

        table = MagicMock()
        table.append.side_effect = RuntimeError("s3 down")
        drain._catalog.get_table.return_value = table

        drain._flush(hub)

        hub.ack.assert_not_called()
        assert len(drain._buffer) == 1

    def test_batch_size_triggers_flush(self):
        drain = _make_drain(flush_batch_size=2, flush_interval_seconds=9999)
        drain._ready = True
        hub = MagicMock()
        hub.subscribe.return_value = [("1-0", _fields()), ("2-0", _fields())]
        hub.group_lag.return_value = 0

        with patch.object(drain, "_enabled", return_value=True), \
             patch("core.event_hub.get_event_hub", return_value=hub), \
             patch.object(drain, "_flush") as mock_flush:
            drain._cycle()
        mock_flush.assert_called_once()

    def test_interval_not_elapsed_no_flush(self):
        drain = _make_drain(flush_batch_size=1000, flush_interval_seconds=60)
        drain._ready = True
        drain._last_flush = time.monotonic()
        hub = MagicMock()
        hub.subscribe.return_value = [("1-0", _fields())]
        hub.group_lag.return_value = 0

        with patch.object(drain, "_enabled", return_value=True), \
             patch("core.event_hub.get_event_hub", return_value=hub), \
             patch.object(drain, "_flush") as mock_flush:
            drain._cycle()
        mock_flush.assert_not_called()
        assert len(drain._buffer) == 1


class TestExcludedStreams:
    def test_excluded_stream_acked_not_buffered(self):
        drain = _make_drain()  # default excludes events:auth
        hub = MagicMock()

        drain._ingest_entries(hub, [
            ("1-0", _fields(stream="events:auth", event_type="user.login")),
            ("2-0", _fields(stream="events:catalog")),
        ])

        assert [eid for eid, _ in drain._buffer] == ["2-0"]
        ack_args = hub.ack.call_args[0]
        assert ack_args[2:] == ("1-0",)


class TestIdentityEventsNeverPersisted:
    """CAT-208: events:auth stays out of the lake whatever the config says."""

    @pytest.mark.parametrize("env", ["", "events:foo", " events:foo , events:foo "])
    def test_env_cannot_remove_events_auth(self, monkeypatch, env):
        from config.settings import EventLogConfig

        monkeypatch.setenv("EVENT_LOG_EXCLUDED_STREAMS", env)
        streams = EventLogConfig().excluded_streams
        assert streams[0] == "events:auth"
        assert len(streams) == len(set(streams))

    def test_env_extras_are_added(self, monkeypatch):
        from config.settings import EventLogConfig

        monkeypatch.setenv("EVENT_LOG_EXCLUDED_STREAMS", "events:foo,events:auth")
        assert EventLogConfig().excluded_streams == (
            "events:auth", "events:serving", "events:compute", "events:foo")

    def test_ingest_skips_auth_even_with_empty_config(self):
        drain = _make_drain(excluded_streams=())
        hub = MagicMock()
        drain._ingest_entries(hub, [("1-0", _fields(stream="events:auth"))])
        assert drain._buffer == []
        assert hub.ack.call_args[0][2:] == ("1-0",)

    def test_recovery_skips_auth_even_with_empty_config(self):
        drain = _make_drain(excluded_streams=())
        hub = MagicMock()
        hub.autoclaim.side_effect = [[("100-0", _fields(stream="events:auth"))], []]
        with patch.object(drain, "_max_persisted_ids_by_stream", return_value=None):
            drain._recover_pending(hub)
        assert drain._buffer == []

    def test_backfill_skips_auth_even_with_empty_config(self):
        drain = _make_drain(excluded_streams=())
        hub = MagicMock()
        hub.stream_info.return_value = None
        hub.read.return_value = []
        drain._run_backfill(hub)
        assert "events:auth" not in {c[0][0] for c in hub.read.call_args_list}

class TestRestartCheck:
    def test_already_persisted_entries_acked_not_rebuffered(self):
        drain = _make_drain()
        hub = MagicMock()
        hub.autoclaim.side_effect = [
            [("100-0", _fields()), ("200-0", _fields())],
            [],
        ]

        with patch.object(
            drain,
            "_max_persisted_ids_by_stream",
            return_value={"events:catalog": (150, 0)},
        ):
            drain._recover_pending(hub)

        # 100-0 was already persisted (<= max), 200-0 was not
        assert [eid for eid, _ in drain._buffer] == ["200-0"]
        ack_args = hub.ack.call_args[0]
        assert ack_args[2:] == ("100-0",)

    def test_unreadable_table_keeps_all_entries(self):
        drain = _make_drain()
        hub = MagicMock()
        hub.autoclaim.side_effect = [[("100-0", _fields())], []]

        with patch.object(
            drain, "_max_persisted_ids_by_stream", return_value=None
        ):
            drain._recover_pending(hub)

        assert [eid for eid, _ in drain._buffer] == ["100-0"]
        hub.ack.assert_not_called()


class TestBackfill:
    def test_backfills_domain_history_and_sets_marker(self):
        drain = _make_drain(read_count=10)
        hub = MagicMock()
        # Firehose starts at 1000-0; older domain entries need backfill
        hub.stream_info.return_value = {"first-entry": ("1000-0", {})}

        def read(stream, last_id="0", count=10):
            if stream == "events:catalog" and last_id == "0":
                return [
                    ("500-0", _fields(stream="")),   # pre-firehose -> backfill
                    ("1500-0", _fields(stream="")),  # post-firehose -> mirrored
                ]
            return []

        hub.read.side_effect = read

        appended = []
        with patch.object(
            drain, "_append_rows", side_effect=lambda rows: appended.extend(rows)
        ):
            drain._run_backfill(hub)

        assert [r["entry_id"] for r in appended] == ["500-0"]
        assert appended[0]["stream"] == "events:catalog"
        hub.set_backfill_marker.assert_called_once()

    def test_excluded_streams_not_backfilled(self):
        drain = _make_drain()
        hub = MagicMock()
        hub.stream_info.return_value = None
        hub.read.return_value = []

        drain._run_backfill(hub)

        streams_read = {c[0][0] for c in hub.read.call_args_list}
        assert "events:auth" not in streams_read
        assert "events:all" not in streams_read
        assert "events:catalog" in streams_read


class TestCycleGating:
    def test_disabled_flag_skips_everything(self):
        drain = _make_drain()
        hub = MagicMock()
        with patch.object(drain, "_enabled", return_value=False), \
             patch("core.event_hub.get_event_hub", return_value=hub):
            wait = drain._cycle()
        hub.subscribe.assert_not_called()
        assert wait >= 5

    def test_hub_unavailable_backs_off(self):
        drain = _make_drain()
        with patch.object(drain, "_enabled", return_value=True), \
             patch("core.event_hub.get_event_hub", return_value=None):
            wait = drain._cycle()
        assert wait >= 5
        assert drain._ready is False

    def test_backpressure_stops_reading_when_buffer_full(self):
        drain = _make_drain(flush_batch_size=1)
        drain._ready = True
        # Buffer already holds >= 2 batches
        drain._buffer = [("1-0", {}), ("2-0", {})]
        hub = MagicMock()
        hub.group_lag.return_value = 0

        with patch.object(drain, "_enabled", return_value=True), \
             patch("core.event_hub.get_event_hub", return_value=hub), \
             patch.object(drain, "_flush"):
            drain._cycle()
        hub.subscribe.assert_not_called()

    def test_cycle_errors_never_raise(self):
        drain = _make_drain()
        with patch.object(
            drain, "_cycle", side_effect=RuntimeError("boom")
        ):
            wait = drain.run_cycle()
        assert wait > 0


class TestRestartClaimIdleThreshold:
    def test_autoclaim_uses_min_idle_threshold(self):
        from core.event_log_drain import RESTART_CLAIM_MIN_IDLE_MS

        drain = _make_drain()
        hub = MagicMock()
        hub.autoclaim.return_value = []

        drain._recover_pending(hub)

        assert (
            hub.autoclaim.call_args[1]["min_idle_ms"]
            == RESTART_CLAIM_MIN_IDLE_MS
        )
        assert RESTART_CLAIM_MIN_IDLE_MS >= 30_000

    def test_default_consumer_name_is_per_process(self):
        import os
        from core.event_log_drain import EventLogDrain
        from config.settings import EventLogConfig

        drain = EventLogDrain(config=EventLogConfig())
        assert drain._consumer.endswith(f"-{os.getpid()}")
