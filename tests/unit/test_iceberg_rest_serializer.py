"""Golden-file round-trip tests for the PyIceberg-model serializer (CAT-70).

The REST adapter serializes loadTable/commit responses straight from
PyIceberg's TableMetadata models and validates request schemas through
PyIceberg's Schema model. These tests pin the wire shapes the old
hand-rolled serializer mangled: complex/parameterized column types, sort
orders with real fields, full snapshot summaries, snapshot-log and
metadata-log, plus Valkey cache JSON round-trips.
"""

import json
from unittest.mock import MagicMock

import pytest

from core.iceberg_rest_adapter import IcebergRestAdapter
from models.iceberg_rest import IcebergSchema
from tests.unit.iceberg_metadata_helpers import (
    MetadataTable,
    metadata_dict,
)


@pytest.fixture
def adapter():
    mock_catalog = MagicMock()
    a = IcebergRestAdapter(catalog=mock_catalog)
    mock_storage_repo = MagicMock()
    mock_storage_repo.resolve_bucket.return_value = None
    a._storage_repo = mock_storage_repo
    return a


def _load(adapter, table, **kwargs) -> dict:
    adapter.catalog.get_table.return_value = table
    return adapter.load_table_as_dict(["test_ns"], "test_table", **kwargs)


# =============================================================================
# ac-1: complex/parameterized types round-trip as spec JSON, not strings
# =============================================================================


class TestComplexTypeRoundTrip:
    def test_complex_columns_serialize_as_spec_json(self, adapter):
        golden = metadata_dict("complex")
        result = _load(adapter, MetadataTable(golden))
        fields = result["metadata"]["schemas"][0]["fields"]
        golden_fields = golden["schemas"][0]["fields"]

        assert fields == golden_fields  # byte-faithful, incl. nested type objects

    def test_list_map_struct_are_objects_not_strings(self, adapter):
        result = _load(adapter, MetadataTable(metadata_dict("complex")))
        by_name = {
            f["name"]: f for f in result["metadata"]["schemas"][0]["fields"]
        }

        assert by_name["tags"]["type"]["type"] == "list"
        assert by_name["attrs"]["type"]["type"] == "map"
        assert by_name["point"]["type"]["type"] == "struct"
        assert by_name["price"]["type"] == "decimal(10, 2)"

    def test_request_schema_round_trips_complex_types(self, adapter):
        """create-side: spec schema JSON -> PyIceberg Schema -> same spec JSON."""
        golden_schema = metadata_dict("complex")["schemas"][0]
        request_schema = IcebergSchema.model_validate(golden_schema)

        py_schema = adapter._parse_request_schema(request_schema)
        dumped = py_schema.model_dump(mode="json", by_alias=True)

        assert dumped["fields"] == golden_schema["fields"]


# =============================================================================
# ac-2: sort orders carry real fields
# =============================================================================


class TestSortOrderSerialization:
    def test_sort_order_fields_not_empty(self, adapter):
        golden = metadata_dict("complex")
        result = _load(adapter, MetadataTable(golden))

        assert result["metadata"]["sort-orders"] == golden["sort-orders"]
        assert result["metadata"]["sort-orders"][0]["fields"], (
            "sort order fields must not be empty"
        )

    def test_default_sort_order_id_preserved(self, adapter):
        result = _load(adapter, MetadataTable(metadata_dict("complex")))
        assert result["metadata"]["default-sort-order-id"] == 1


# =============================================================================
# ac-3: snapshot summaries, snapshot-log, metadata-log
# =============================================================================


class TestSnapshotFidelity:
    def test_snapshots_round_trip_byte_faithfully(self, adapter):
        golden = metadata_dict("snapshotted")
        result = _load(adapter, MetadataTable(golden))

        assert result["metadata"]["snapshots"] == golden["snapshots"]

    def test_logs_and_refs_round_trip(self, adapter):
        golden = metadata_dict("snapshotted")
        result = _load(adapter, MetadataTable(golden))
        md = result["metadata"]

        assert md["snapshot-log"] == golden["snapshot-log"]
        assert md["metadata-log"] == golden["metadata-log"]
        assert md["refs"] == golden["refs"]

    def test_refs_mode_preserves_shapes_while_filtering(self, adapter):
        golden = metadata_dict("snapshotted")
        result = _load(
            adapter, MetadataTable(golden), snapshot_mode="refs"
        )
        snapshots = result["metadata"]["snapshots"]

        assert [s["snapshot-id"] for s in snapshots] == [300]
        golden_300 = golden["snapshots"][2]
        assert snapshots[0] == golden_300


# =============================================================================
# ac-5: Valkey cache JSON round-trip
# =============================================================================


class TestCacheRoundTrip:
    @pytest.mark.parametrize("kind", ["base", "snapshotted", "complex"])
    def test_response_survives_json_round_trip(self, adapter, kind):
        """What the route caches in Valkey deserializes to the same response."""
        result = _load(adapter, MetadataTable(metadata_dict(kind)))

        assert json.loads(json.dumps(result)) == result
