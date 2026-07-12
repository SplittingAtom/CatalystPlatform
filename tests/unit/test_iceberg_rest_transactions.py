"""Unit tests for multi-table commit_transaction validation (CAT-75).

The atomic apply/conflict paths run against a real catalog in the
conformance suite; these cover request validation and the Q6
cross-catalog rejection.
"""

from unittest.mock import MagicMock

import pytest

from core.iceberg_rest_adapter import IcebergRestAdapter
from tests.unit.iceberg_metadata_helpers import MetadataTable


@pytest.fixture
def adapter():
    mock_catalog = MagicMock()
    a = IcebergRestAdapter(catalog=mock_catalog)
    a._storage_repo = MagicMock()
    return a


def _change(name: str) -> dict:
    return {
        "identifier": {"namespace": ["baseball", "mlb"], "name": name},
        "requirements": [],
        "updates": [{"action": "set-properties", "updates": {"k": "v"}}],
    }


class TestCommitTransactionValidation:
    def test_empty_changes_rejected(self, adapter):
        with pytest.raises(ValueError, match="No table-changes"):
            adapter.commit_transaction({"table-changes": []})

    def test_missing_identifier_rejected(self, adapter):
        change = _change("t1")
        del change["identifier"]
        with pytest.raises(ValueError, match="missing identifier"):
            adapter.commit_transaction({"table-changes": [change]})

    def test_missing_updates_rejected(self, adapter):
        change = _change("t1")
        change["updates"] = []
        adapter.catalog.get_table.return_value = MetadataTable()
        with pytest.raises(ValueError, match="No updates provided"):
            adapter.commit_transaction({"table-changes": [change]})

    def test_unknown_table_maps_to_not_found(self, adapter):
        adapter.catalog.get_table.side_effect = Exception("boom")
        with pytest.raises(ValueError, match="Table not found"):
            adapter.commit_transaction({"table-changes": [_change("ghost")]})

    def test_invalid_requirement_shape_rejected(self, adapter):
        change = _change("t1")
        change["requirements"] = [{"type": "not-a-requirement"}]
        with pytest.raises(ValueError, match="Invalid requirements"):
            adapter.commit_transaction({"table-changes": [change]})

    def test_cross_catalog_transaction_rejected(self, adapter):
        """Decision Q6: tables resolving to different tier catalogs → 400."""
        table_bronze = MetadataTable(catalog=MagicMock(name="bronze-catalog"))
        table_gold = MetadataTable(catalog=MagicMock(name="gold-catalog"))
        adapter.catalog.get_table.side_effect = [table_bronze, table_gold]

        with pytest.raises(ValueError, match="cross-catalog"):
            adapter.commit_transaction(
                {"table-changes": [_change("t_bronze"), _change("t_gold")]}
            )
