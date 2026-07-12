"""Unit tests for honoring createTable/dropTable inputs (CAT-73).

Covers the three previously-ignored inputs: purgeRequested plumbs through
to the catalog (with a table.purged event mapping), write-order is applied
at create, and location is validated-within-tier (decision Q3).
"""

from unittest.mock import MagicMock

import pytest

from core import event_types
from core.event_type_mapping import CATALOG_EVENT_MAP
from core.iceberg_rest_adapter import IcebergRestAdapter
from models.audit import CatalogOperationType
from models.iceberg_rest import (
    CreateTableRequest,
    IcebergNestedField,
    IcebergSchema,
    IcebergSortField,
    IcebergSortOrder,
)
from tests.unit.iceberg_metadata_helpers import MetadataTable


@pytest.fixture
def adapter():
    mock_catalog = MagicMock()
    a = IcebergRestAdapter(catalog=mock_catalog)
    mock_storage_repo = MagicMock()
    mock_storage_repo.resolve_bucket.return_value = None
    a._storage_repo = mock_storage_repo
    return a


def _accepting_catalog(adapter, tier="bronze"):
    adapter.catalog.list_namespaces.return_value = ["baseball.mlb"]
    adapter.catalog.table_exists.return_value = False
    adapter.catalog.get_namespace_properties.return_value = {"quality": tier}
    target = MagicMock()
    adapter.catalog.get_catalog_for_tier.return_value = target
    adapter.catalog.get_table.return_value = MetadataTable()
    return target


def _request(**kwargs) -> CreateTableRequest:
    schema = IcebergSchema(
        schema_id=0,
        fields=[IcebergNestedField(id=1, name="id", required=True, type="long")],
    )
    return CreateTableRequest(name="test_table", schema_=schema, **kwargs)


# =============================================================================
# purge
# =============================================================================


class TestPurgePlumbing:
    def test_drop_passes_purge_to_catalog(self, adapter):
        adapter.catalog.table_exists.return_value = True

        adapter.drop_table(["baseball", "mlb"], "batting", purge=True)

        adapter.catalog.drop_table.assert_called_once_with(
            "baseball.mlb.batting", purge=True
        )

    def test_drop_without_purge(self, adapter):
        adapter.catalog.table_exists.return_value = True

        adapter.drop_table(["baseball", "mlb"], "batting")

        adapter.catalog.drop_table.assert_called_once_with(
            "baseball.mlb.batting", purge=False
        )

    def test_purge_event_mapping(self):
        stream, event = CATALOG_EVENT_MAP[CatalogOperationType.PURGE_TABLE]
        assert stream == "events:catalog"
        assert event == event_types.TABLE_PURGED == "table.purged"
        assert (
            event_types.TABLE_PURGED
            in event_types.EVENT_TYPES_BY_STREAM["events:catalog"]
        )


# =============================================================================
# write-order
# =============================================================================


class TestWriteOrderApplied:
    def test_sort_order_passed_to_create(self, adapter):
        target = _accepting_catalog(adapter)
        request = _request(
            write_order=IcebergSortOrder(
                order_id=1,
                fields=[
                    IcebergSortField(
                        source_id=1,
                        transform="identity",
                        direction="asc",
                        null_order="nulls-first",
                    )
                ],
            )
        )

        adapter.create_table(["baseball", "mlb"], request)

        kwargs = target.create_table.call_args.kwargs
        assert "sort_order" in kwargs
        assert kwargs["sort_order"].order_id == 1
        assert len(kwargs["sort_order"].fields) == 1

    def test_no_write_order_omits_kwarg(self, adapter):
        target = _accepting_catalog(adapter)

        adapter.create_table(["baseball", "mlb"], _request())

        assert "sort_order" not in target.create_table.call_args.kwargs


# =============================================================================
# location: validate-within-tier (decision Q3)
# =============================================================================


class TestLocationValidation:
    ROOT = "s3://catalystbronze/warehouse"

    def _bucket(self, adapter):
        bucket = MagicMock()
        bucket.warehouse_path = self.ROOT
        adapter.catalog.resolve_bucket_for_tier.return_value = bucket

    def test_location_inside_tier_is_honored(self, adapter):
        target = _accepting_catalog(adapter)
        self._bucket(adapter)
        request = _request(location=f"{self.ROOT}/custom/path/")

        adapter.create_table(["baseball", "mlb"], request)

        kwargs = target.create_table.call_args.kwargs
        assert kwargs["location"] == f"{self.ROOT}/custom/path"

    def test_location_outside_tier_is_400(self, adapter):
        _accepting_catalog(adapter)
        self._bucket(adapter)
        request = _request(location="s3://other-bucket/warehouse/t")

        with pytest.raises(ValueError, match="outside the namespace's"):
            adapter.create_table(["baseball", "mlb"], request)

    def test_bucket_name_prefix_trick_rejected(self, adapter):
        """s3://catalystbronze-evil/... must not pass the root check."""
        _accepting_catalog(adapter)
        self._bucket(adapter)
        request = _request(location="s3://catalystbronze/warehouse-evil/t")

        with pytest.raises(ValueError, match="outside the namespace's"):
            adapter.create_table(["baseball", "mlb"], request)

    def test_no_bucket_falls_back_to_default_warehouse(self, adapter):
        from types import SimpleNamespace
        from unittest.mock import patch

        target = _accepting_catalog(adapter)
        adapter.catalog.resolve_bucket_for_tier.return_value = None
        root = "s3://fallback-bucket/warehouse"
        fake_settings = SimpleNamespace(
            s3=SimpleNamespace(
                warehouse_path=root,
                endpoint="http://minio:9000",
                region="us-east-1",
                access_key="test-key",
                secret_key="test-secret",
            )
        )
        request = _request(location=f"{root}/tbl")

        with patch(
            "core.iceberg_rest_adapter.get_settings", return_value=fake_settings
        ):
            adapter.create_table(["baseball", "mlb"], request)

        assert target.create_table.call_args.kwargs["location"] == f"{root}/tbl"

    def test_no_location_omits_kwarg(self, adapter):
        target = _accepting_catalog(adapter)

        adapter.create_table(["baseball", "mlb"], _request())

        assert "location" not in target.create_table.call_args.kwargs
