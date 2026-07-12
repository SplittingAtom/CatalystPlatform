"""Real-PyIceberg metadata builders for Iceberg REST serializer tests.

Since CAT-70 the REST adapter serializes responses straight from PyIceberg's
own TableMetadata models (model_dump), so test tables must carry REAL
TableMetadata instances — hand-rolled fake objects no longer work. These
helpers build them from spec-shaped golden dicts.
"""

import copy
from types import SimpleNamespace
from unittest.mock import MagicMock

from pyiceberg.table.metadata import TableMetadataUtil


def fake_settings(
    warehouse_path: str = "s3://catalyst/warehouse",
    default_format_version: int = 2,
) -> SimpleNamespace:
    """A get_settings() stub covering every field the REST adapter reads.

    Grow this in ONE place when the adapter starts reading a new setting —
    per-test SimpleNamespace stubs go stale silently.
    """
    return SimpleNamespace(
        s3=SimpleNamespace(
            warehouse_path=warehouse_path,
            endpoint="http://test-minio:9000",
            region="us-east-1",
            access_key="test-access-key",
            secret_key="test-secret-key",
            bucket="test-bucket",
        ),
        catalog=SimpleNamespace(
            name="catalyst",
            default_format_version=default_format_version,
        ),
    )

TABLE_LOCATION = "s3://catalyst/warehouse/ns/test_table"
METADATA_LOCATION = f"{TABLE_LOCATION}/metadata/v1.metadata.json"

# Minimal v2 table: three primitive columns, no snapshots.
BASE_METADATA: dict = {
    "format-version": 2,
    "table-uuid": "12345678-1234-1234-1234-123456789abc",
    "location": TABLE_LOCATION,
    "last-sequence-number": 1,
    "last-updated-ms": 1700000000000,
    "last-column-id": 3,
    "current-schema-id": 0,
    "schemas": [
        {
            "type": "struct",
            "schema-id": 0,
            "fields": [
                {"id": 1, "name": "id", "required": True, "type": "long"},
                {"id": 2, "name": "name", "required": False, "type": "string"},
                {"id": 3, "name": "value", "required": False, "type": "double"},
            ],
        }
    ],
    "default-spec-id": 0,
    "partition-specs": [{"spec-id": 0, "fields": []}],
    "last-partition-id": 999,
    "default-sort-order-id": 0,
    "sort-orders": [{"order-id": 0, "fields": []}],
    "properties": {"owner": "test"},
}

# Same table with three snapshots (100 -> 200 -> 300), a main branch on 300,
# rich snapshot summaries, and snapshot/metadata logs.
SNAPSHOTTED_METADATA: dict = {
    **copy.deepcopy(BASE_METADATA),
    "last-sequence-number": 3,
    "last-updated-ms": 1700000002000,
    "current-snapshot-id": 300,
    "snapshots": [
        {
            "snapshot-id": 100,
            "timestamp-ms": 1700000000000,
            "sequence-number": 1,
            "schema-id": 0,
            "manifest-list": "s3://catalyst/warehouse/ns/test_table/metadata/snap-100.avro",
            "summary": {
                "operation": "append",
                "added-data-files": "2",
                "added-records": "100",
                "total-records": "100",
            },
        },
        {
            "snapshot-id": 200,
            "timestamp-ms": 1700000001000,
            "parent-snapshot-id": 100,
            "sequence-number": 2,
            "schema-id": 0,
            "manifest-list": "s3://catalyst/warehouse/ns/test_table/metadata/snap-200.avro",
            "summary": {"operation": "append", "added-records": "50"},
        },
        {
            "snapshot-id": 300,
            "timestamp-ms": 1700000002000,
            "parent-snapshot-id": 200,
            "sequence-number": 3,
            "schema-id": 0,
            "manifest-list": "s3://catalyst/warehouse/ns/test_table/metadata/snap-300.avro",
            "summary": {"operation": "overwrite", "deleted-records": "5"},
        },
    ],
    "refs": {"main": {"snapshot-id": 300, "type": "branch"}},
    "snapshot-log": [
        {"snapshot-id": 100, "timestamp-ms": 1700000000000},
        {"snapshot-id": 200, "timestamp-ms": 1700000001000},
        {"snapshot-id": 300, "timestamp-ms": 1700000002000},
    ],
    "metadata-log": [
        {
            "metadata-file": f"{TABLE_LOCATION}/metadata/v0.metadata.json",
            "timestamp-ms": 1700000000000,
        }
    ],
}

# Table exercising the spec's complex/parameterized types and a real sort
# order — the shapes the old hand-rolled serializer mangled.
COMPLEX_METADATA: dict = {
    **copy.deepcopy(BASE_METADATA),
    "last-column-id": 12,
    "schemas": [
        {
            "type": "struct",
            "schema-id": 0,
            "fields": [
                {"id": 1, "name": "id", "required": True, "type": "long"},
                {
                    "id": 2,
                    "name": "price",
                    "required": False,
                    "type": "decimal(10, 2)",
                },
                {
                    "id": 3,
                    "name": "tags",
                    "required": False,
                    "type": {
                        "type": "list",
                        "element-id": 4,
                        "element": "string",
                        "element-required": False,
                    },
                },
                {
                    "id": 5,
                    "name": "attrs",
                    "required": False,
                    "type": {
                        "type": "map",
                        "key-id": 6,
                        "key": "string",
                        "value-id": 7,
                        "value": "double",
                        "value-required": False,
                    },
                },
                {
                    "id": 8,
                    "name": "point",
                    "required": False,
                    "type": {
                        "type": "struct",
                        "fields": [
                            {
                                "id": 9,
                                "name": "x",
                                "required": True,
                                "type": "double",
                            },
                            {
                                "id": 10,
                                "name": "y",
                                "required": True,
                                "type": "double",
                            },
                        ],
                    },
                },
                {"id": 11, "name": "ts", "required": False, "type": "timestamptz"},
                {"id": 12, "name": "raw", "required": False, "type": "binary"},
            ],
        }
    ],
    "default-sort-order-id": 1,
    "sort-orders": [
        {
            "order-id": 1,
            "fields": [
                {
                    "source-id": 1,
                    "transform": "identity",
                    "direction": "asc",
                    "null-order": "nulls-first",
                },
                {
                    "source-id": 2,
                    "transform": "identity",
                    "direction": "desc",
                    "null-order": "nulls-last",
                },
            ],
        }
    ],
}


def metadata_dict(kind: str = "base") -> dict:
    """Return a deep copy of a golden metadata dict: base|snapshotted|complex."""
    source = {
        "base": BASE_METADATA,
        "snapshotted": SNAPSHOTTED_METADATA,
        "complex": COMPLEX_METADATA,
    }[kind]
    return copy.deepcopy(source)


class MetadataTable:
    """Test double whose .metadata is a REAL PyIceberg TableMetadata."""

    def __init__(self, md: dict | None = None, catalog=None):
        raw = md or metadata_dict("base")
        self.metadata = TableMetadataUtil.parse_obj(raw)
        self.metadata_location = METADATA_LOCATION
        self.catalog = catalog or MagicMock()

    def location(self) -> str:
        return self.metadata.location
