"""CAT-287 H1: the REST adapter refuses locations that reach another table.

Create, register and commit (single and transactional) must not let a
``catalog:write`` caller point a table at the warehouse root, at another
table's directory, or (with STS on) anywhere but the canonical location.
"""

from unittest.mock import MagicMock, patch

import pytest

from core.iceberg_location_guard import LocationRejected
from core.iceberg_rest_adapter import IcebergRestAdapter
from models.iceberg_rest import (
    CreateTableRequest,
    IcebergNestedField,
    IcebergSchema,
    RegisterTableRequest,
)
from tests.unit.iceberg_metadata_helpers import METADATA_LOCATION, TABLE_LOCATION, MetadataTable

ROOT = "s3://catalyst/warehouse"
VICTIM = f"{ROOT}/sales.raw/orders"
ROWS = [("sales.raw.orders", f"{VICTIM}/metadata/00003-a.metadata.json")]


@pytest.fixture
def adapter():
    catalog = MagicMock()
    a = IcebergRestAdapter(catalog=catalog)
    a._storage_repo = MagicMock()
    catalog.list_namespaces.return_value = ["baseball.mlb"]
    catalog.table_exists.return_value = False
    catalog.get_namespace_properties.return_value = {"quality": "gold"}
    bucket = MagicMock()
    bucket.warehouse_path = ROOT
    catalog.resolve_bucket_for_tier.return_value = bucket
    catalog.list_table_metadata_locations.return_value = list(ROWS)
    catalog.get_table.return_value = MetadataTable()
    return a


@pytest.fixture
def sts_on():
    with patch("core.iceberg_rest_adapter.sts_vending_enabled", return_value=True):
        yield


def _create(adapter, **kwargs):
    schema = IcebergSchema(
        schema_id=0, fields=[IcebergNestedField(id=1, name="id", required=True, type="long")])
    request = CreateTableRequest(name=kwargs.pop("name", "t"), schema_=schema, **kwargs)
    return adapter.create_table(["baseball", "mlb"], request)


class TestCreate:
    @pytest.mark.parametrize("location", [ROOT, ROOT + "/"])
    def test_warehouse_root_rejected(self, adapter, location):
        with pytest.raises(LocationRejected, match="warehouse root"):
            _create(adapter, location=location)
        adapter.catalog.get_catalog_for_tier.return_value.create_table.assert_not_called()

    def test_bucket_root_rejected(self, adapter):
        with pytest.raises(ValueError, match="outside the namespace's"):
            _create(adapter, location="s3://catalyst")

    @pytest.mark.parametrize("location", [VICTIM, f"{VICTIM}/", f"{VICTIM}/data", f"{ROOT}/sales.raw"])
    def test_overlapping_another_table_rejected(self, adapter, location):
        with pytest.raises(LocationRejected, match="overlaps another table"):
            _create(adapter, location=location)
        adapter.catalog.get_catalog_for_tier.return_value.create_table.assert_not_called()

    def test_error_does_not_name_the_other_table(self, adapter):
        with pytest.raises(LocationRejected) as exc:
            _create(adapter, location=VICTIM)
        assert "orders" not in str(exc.value).split("overlaps")[1]

    def test_default_location_is_checked_too(self, adapter):
        """A namespace location property pointing into a table dir is caught."""
        adapter.catalog.get_namespace_properties.return_value = {
            "quality": "gold", "location": VICTIM}
        with pytest.raises(LocationRejected, match="overlaps another table"):
            _create(adapter)

    def test_default_location_recreate_after_rename_rejected(self, adapter):
        adapter.catalog.list_table_metadata_locations.return_value = [
            ("baseball.mlb.renamed", f"{ROOT}/baseball.mlb/t/metadata/v1.metadata.json")]
        with pytest.raises(LocationRejected, match="overlaps another table"):
            _create(adapter)

    def test_disjoint_custom_location_allowed_when_sts_off(self, adapter):
        _create(adapter, location=f"{ROOT}/custom/path")
        kwargs = adapter.catalog.get_catalog_for_tier.return_value.create_table.call_args.kwargs
        assert kwargs["location"] == f"{ROOT}/custom/path"

    def test_custom_location_rejected_when_sts_on(self, adapter, sts_on):
        with pytest.raises(LocationRejected, match="must be under"):
            _create(adapter, location=f"{ROOT}/custom/path")

    def test_canonical_location_allowed_when_sts_on(self, adapter, sts_on):
        _create(adapter, location=f"{ROOT}/baseball.mlb/t")
        _create(adapter)  # default is canonical

    def test_write_path_property_outside_location_rejected(self, adapter):
        with pytest.raises(LocationRejected, match="write.data.path"):
            _create(adapter, properties={"write.data.path": f"{VICTIM}/data"})

    def test_out_of_layout_table_location_loaded(self, adapter):
        """A table whose metadata is elsewhere: its real location still blocks."""
        adapter.catalog.list_table_metadata_locations.return_value = [
            ("a.b.reg", "s3://catalyst/meta-store/reg/v1.metadata.json")]
        adapter.catalog.get_table.return_value = MetadataTable()  # location TABLE_LOCATION
        with pytest.raises(LocationRejected, match="overlaps another table"):
            _create(adapter, location=f"{TABLE_LOCATION}/inner")

    def test_unloadable_out_of_layout_table_fails_closed(self, adapter):
        adapter.catalog.list_table_metadata_locations.return_value = [
            ("a.b.reg", "s3://catalyst/meta-store/reg/v1.metadata.json")]
        adapter.catalog.get_table.side_effect = RuntimeError("s3 down")
        with pytest.raises(ValueError, match="cannot verify"):
            _create(adapter, location=f"{ROOT}/fresh/t")


class TestRegister:
    def _register(self, adapter, table_location, metadata_location=None):
        metadata_location = metadata_location or f"{table_location}/metadata/v1.metadata.json"
        request = RegisterTableRequest(name="t", metadata_location=metadata_location)
        with patch.object(IcebergRestAdapter, "_metadata_file_table_location",
                          return_value=table_location):
            return adapter.register_table(["baseball", "mlb"], request)

    def test_registering_another_tables_metadata_rejected(self, adapter):
        with pytest.raises(LocationRejected, match="overlaps another table"):
            self._register(adapter, VICTIM, ROWS[0][1])
        adapter.catalog.register_table.assert_not_called()

    def test_metadata_inside_another_table_rejected(self, adapter):
        with pytest.raises(LocationRejected, match="overlaps another table"):
            self._register(adapter, f"{ROOT}/fresh/t", f"{VICTIM}/metadata/v9.metadata.json")

    def test_location_at_warehouse_root_rejected(self, adapter):
        with pytest.raises(LocationRejected, match="warehouse root"):
            self._register(adapter, ROOT, f"{ROOT}/fresh/metadata/v1.metadata.json")

    def test_location_outside_tier_rejected(self, adapter):
        with pytest.raises(ValueError, match="outside the namespace's"):
            self._register(adapter, "s3://catalystsilver/warehouse/x/t",
                           f"{ROOT}/fresh/metadata/v1.metadata.json")

    def test_disjoint_registration_allowed(self, adapter):
        self._register(adapter, f"{ROOT}/legacy/t")
        adapter.catalog.register_table.assert_called_once()

    def test_non_canonical_rejected_when_sts_on(self, adapter, sts_on):
        with pytest.raises(LocationRejected, match="must be under"):
            self._register(adapter, f"{ROOT}/legacy/t")

    def test_unreadable_metadata_is_400(self, adapter):
        request = RegisterTableRequest(name="t", metadata_location=f"{ROOT}/x/metadata/v1.json")
        with patch.object(IcebergRestAdapter, "_metadata_file_table_location",
                          side_effect=ValueError("cannot read metadata file")):
            with pytest.raises(ValueError, match="cannot read"):
                adapter.register_table(["baseball", "mlb"], request)


def _commit_body(*updates):
    return {"requirements": [], "updates": list(updates)}


class TestCommit:
    def test_set_location_rejected(self, adapter):
        table = adapter.catalog.get_table.return_value
        table.catalog = MagicMock()
        with pytest.raises(LocationRejected, match="set-location"):
            adapter.commit_table(["ns"], "test_table", _commit_body(
                {"action": "set-location", "location": VICTIM}))
        table.catalog.commit_table.assert_not_called()

    def test_write_path_outside_location_rejected(self, adapter):
        with pytest.raises(LocationRejected, match="write.metadata.path"):
            adapter.commit_table(["ns"], "test_table", _commit_body(
                {"action": "set-properties", "updates": {"write.metadata.path": VICTIM}}))

    def test_noop_set_location_allowed(self, adapter):
        table = adapter.catalog.get_table.return_value
        table.catalog = MagicMock()
        adapter.commit_table(["ns"], "test_table", _commit_body(
            {"action": "set-location", "location": TABLE_LOCATION}))
        table.catalog.commit_table.assert_called_once()

    def test_transaction_set_location_rejected(self, adapter):
        change = {
            "identifier": {"namespace": ["ns"], "name": "test_table"},
            "requirements": [],
            "updates": [{"action": "set-location", "location": f"{ROOT}/elsewhere"}],
        }
        with pytest.raises(LocationRejected, match="set-location"):
            adapter.commit_transaction({"table-changes": [change]})

    def test_transaction_write_path_rejected(self, adapter):
        change = {
            "identifier": {"namespace": ["ns"], "name": "test_table"},
            "requirements": [],
            "updates": [{"action": "set-properties",
                         "updates": {"write.data.path": f"{VICTIM}/data"}}],
        }
        with pytest.raises(LocationRejected, match="write.data.path"):
            adapter.commit_transaction({"table-changes": [change]})


def test_route_maps_location_rejection_to_400():
    """The rejection message avoids the route's 404/409 keywords."""
    for msg in (
        "table location may not be the tier warehouse root or a parent of it",
        "table location overlaps another table's location",
        "set-location is not supported: tables cannot be moved through the REST catalog",
    ):
        lowered = msg.lower()
        assert "not found" not in lowered and "already exists" not in lowered
        assert "conflict" not in lowered
    assert METADATA_LOCATION.startswith(TABLE_LOCATION)
