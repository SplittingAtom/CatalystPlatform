"""Unit tests for core/event_log.py — schema and row flattening."""

import json
from datetime import datetime
from unittest.mock import MagicMock

from core.event_log import (
    EVENT_LOG_ARROW_SCHEMA,
    MAX_DATA_BYTES,
    ensure_event_log_table,
    rows_to_arrow,
    stream_entry_to_row,
)
from models.events import Actor, ActorType, EventEnvelope, EventMetadata, Subject


def _stream_fields(**overrides):
    env = EventEnvelope(
        event_type="table.created",
        source="catalog-service",
        actor=Actor(type=ActorType.USER, id="user-1", name="alice@test.com"),
        subject=Subject(
            type="table",
            identifier="baseball.mlb_raw.batting",
            catalog="baseball",
            namespace="mlb_raw",
        ),
        data={"rows": 42},
        metadata=EventMetadata(module="catalog"),
    )
    fields = env.to_stream_dict()
    fields["stream"] = "events:catalog"
    fields.update(overrides)
    return fields


class TestStreamEntryToRow:
    def test_roundtrip_envelope_to_arrow(self):
        row = stream_entry_to_row("123-0", _stream_fields())
        table = rows_to_arrow([row])

        assert table.num_rows == 1
        assert table.schema == EVENT_LOG_ARROW_SCHEMA
        record = table.to_pylist()[0]
        assert record["entry_id"] == "123-0"
        assert record["stream"] == "events:catalog"
        assert record["event_type"] == "table.created"
        assert record["actor_type"] == "user"
        assert record["actor_name"] == "alice@test.com"
        assert record["subject_identifier"] == "baseball.mlb_raw.batting"
        assert record["subject_catalog"] == "baseball"
        assert json.loads(record["data"]) == {"rows": 42}
        assert record["module"] == "catalog"
        assert isinstance(record["ts"], datetime)
        assert isinstance(record["ingested_at"], datetime)

    def test_ts_is_utc_naive(self):
        fields = _stream_fields(timestamp="2026-07-11T10:30:00+02:00")
        row = stream_entry_to_row("1-0", fields)
        assert row["ts"].tzinfo is None
        assert row["ts"].hour == 8  # converted to UTC

    def test_malformed_fields_do_not_raise(self):
        row = stream_entry_to_row("1-0", {
            "event_type": "x.y",
            "timestamp": "not-a-timestamp",
            "actor": "not-json",
            "subject": "[]",
            "metadata": "",
            "data": "",
        })
        assert row["ts"] is None
        assert row["actor_type"] == ""
        assert row["subject_identifier"] == ""
        assert row["module"] == ""
        # Must still be arrow-compatible
        assert rows_to_arrow([row]).num_rows == 1

    def test_oversized_data_truncated(self):
        big = json.dumps({"blob": "x" * (MAX_DATA_BYTES + 100)})
        row = stream_entry_to_row("1-0", _stream_fields(data=big))
        parsed = json.loads(row["data"])
        assert parsed["truncated"] is True
        assert parsed["original_bytes"] == len(big)


class TestEnsureEventLogTable:
    def test_creates_table_with_expected_layout(self):
        from models.catalog import PartitionTransform
        from models.storage import StorageTier

        catalog = MagicMock()
        catalog.create_table_from_arrow.return_value = "catalyst.system.events"

        result = ensure_event_log_table(catalog)

        assert result == "catalyst.system.events"
        kwargs = catalog.create_table_from_arrow.call_args[1]
        assert kwargs["namespace"] == "catalyst.system"
        assert kwargs["table_name"] == "events"
        assert kwargs["tier"] == StorageTier.BRONZE
        assert kwargs["arrow_schema"] == EVENT_LOG_ARROW_SCHEMA

        partition_by = kwargs["partition_by"]
        assert [
            (p.source_column, p.transform) for p in partition_by
        ] == [
            ("ts", PartitionTransform.DAY),
            ("stream", PartitionTransform.IDENTITY),
        ]

    def test_namespace_avoids_reserved_duckdb_catalog(self):
        # DuckDB reserves 'system' as a built-in catalog name; the default
        # namespace must not start with it.
        from config.settings import get_settings

        namespace = get_settings().event_log.namespace
        assert namespace.split(".")[0] != "system"
        assert len(namespace.split(".")) == 2  # 3-part table resolution
