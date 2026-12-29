"""Replacing a table never loses the old one.

CTAS ``replace`` and bulk-import ``overwrite`` used to drop the table, create
an empty one and then write, so a failed write lost the data. The replacement
is now written in full first and swapped in with one catalog update.
Runs against a real SQLite-backed Iceberg catalog.
"""

from unittest.mock import patch

import pyarrow as pa
import pytest
from pyiceberg.catalog.sql import SqlCatalog

from core.catalog import Catalog
from core.ingestion import SchemaDriftError, replace_dataframe
from models import PartitionField, PartitionTransform

NS, NAME = "c.n", "t"
TABLE = f"{NS}.{NAME}"
OLD = pa.table({"id": [1, 2, 3]})
NEW = pa.table({"name": ["a", "b"], "day": ["x", "y"]})


@pytest.fixture
def catalog(tmp_path):
    sql = SqlCatalog("test", uri=f"sqlite:///{tmp_path}/c.db", warehouse=f"file://{tmp_path}/wh")
    cat = Catalog()
    cat._catalog = sql
    with patch.object(Catalog, "resolve_bucket_for_tier", return_value=None), \
         patch.object(Catalog, "_audit_log") as audit, \
         patch.object(Catalog, "invalidate_table_cache") as invalidate:
        cat.create_table_from_arrow(NS, NAME, OLD.schema)
        sql.load_table(TABLE).append(OLD)
        audit.reset_mock()
        invalidate.reset_mock()
        yield cat


def rows(catalog):
    return catalog.catalog.load_table(TABLE).scan().to_arrow().to_pydict()


def test_replaces_schema_rows_properties_and_partitioning(catalog):
    day = PartitionField(source_column="day", transform=PartitionTransform.IDENTITY)
    result = replace_dataframe(catalog, NS, NAME, NEW, properties={"created_by": "ctas"}, partition_by=[day])
    table = catalog.catalog.load_table(TABLE)
    assert result.rows == 2
    assert sorted(rows(catalog)["name"]) == ["a", "b"]
    assert table.properties["created_by"] == "ctas"
    assert [f.source_id for f in table.spec().fields] == [table.schema().find_field("day").field_id]
    assert catalog.catalog.list_tables(NS) == [("c", "n", "t")]


def test_metadata_matches_a_normal_create_and_append(catalog):
    day = [PartitionField(source_column="day", transform=PartitionTransform.IDENTITY)]
    catalog.create_table_from_arrow(NS, "normal", NEW.schema, {"k": "v"}, partition_by=day)
    catalog.catalog.load_table(f"{NS}.normal").append(NEW)
    replace_dataframe(catalog, NS, NAME, NEW, properties={"k": "v"}, partition_by=day)

    def structure(name):
        meta = catalog.catalog.load_table(f"{NS}.{name}").metadata
        dump = meta.model_dump(include={
            "format_version", "schemas", "current_schema_id", "partition_specs", "default_spec_id",
            "last_partition_id", "sort_orders", "default_sort_order_id", "properties",
            "last_column_id", "last_sequence_number",
        })
        return {**dump, "snapshots": len(meta.snapshots), "refs": list(meta.refs)}

    assert structure(NAME) == structure("normal")
    assert len(structure(NAME)["schemas"]) == 1


def test_the_replaced_table_accepts_further_writes(catalog):
    replace_dataframe(catalog, NS, NAME, NEW)
    catalog.catalog.load_table(TABLE).append(NEW)
    assert len(rows(catalog)["name"]) == 4


def test_replace_creates_a_missing_table_and_namespace(catalog):
    replace_dataframe(catalog, "c.other", "fresh", NEW)
    assert catalog.catalog.load_table("c.other.fresh").scan().to_arrow().num_rows == 2


@pytest.mark.parametrize("target", [
    "pyiceberg.table.Transaction.append",
    "core.catalog.ToOutputFile.table_metadata",
    "core.catalog.Catalog._swap_table_metadata",
])
def test_a_failure_at_any_step_keeps_the_old_table(catalog, target):
    with patch(target, side_effect=OSError("storage down")):
        with pytest.raises(OSError):
            replace_dataframe(catalog, NS, NAME, NEW)
    assert rows(catalog) == OLD.to_pydict()


def test_unsupported_data_keeps_the_old_table(catalog):
    bad = pa.table({"at": pa.array([1], pa.timestamp("us", "UTC"))})
    with pytest.raises(SchemaDriftError, match="does not fit c.n.t"):
        replace_dataframe(catalog, NS, NAME, bad)
    assert rows(catalog) == OLD.to_pydict()


def test_the_table_is_readable_until_the_swap(catalog):
    seen = []
    swap = Catalog._swap_table_metadata

    def spy(self, *args):
        seen.append(rows(catalog))
        return swap(self, *args)

    with patch.object(Catalog, "_swap_table_metadata", spy):
        replace_dataframe(catalog, NS, NAME, NEW)
    assert seen == [OLD.to_pydict()]


def test_a_write_based_on_the_old_table_cannot_undo_the_replace(catalog):
    from pyiceberg.exceptions import CommitFailedException

    stale = catalog.catalog.load_table(TABLE)
    replace_dataframe(catalog, NS, NAME, NEW)
    with pytest.raises((CommitFailedException, ValueError)):
        stale.append(OLD)
    assert sorted(rows(catalog)["name"]) == ["a", "b"]


def test_readers_and_the_audit_log_are_told(catalog):
    replace_dataframe(catalog, NS, NAME, NEW)
    catalog.invalidate_table_cache.assert_called()
    entry = catalog._audit_log.call_args.kwargs
    assert (entry["operation"].value, entry["resource_id"]) == ("update_table", TABLE)
    assert entry["metadata"] == {"action": "replace", "rows": 2}


def test_ctas_replace_failure_keeps_the_old_table(catalog):
    from api.routes.query import _execute_ctas_sync

    with patch("api.routes.query.query_sql", return_value=NEW), \
         patch("pyiceberg.table.Transaction.append", side_effect=OSError("storage down")):
        with pytest.raises(OSError):
            _execute_ctas_sync(catalog, "SELECT 1", TABLE, "replace", None)
    assert rows(catalog) == OLD.to_pydict()


def test_ctas_replace_reports_the_rows_written(catalog):
    from api.routes.query import _execute_ctas_sync

    with patch("api.routes.query.query_sql", return_value=NEW):
        result = _execute_ctas_sync(catalog, "SELECT 1", TABLE, "replace", "why")
    assert result["rows_written"] == 2
    assert catalog.catalog.load_table(TABLE).properties["description"] == "why"


class TestBulkMergeOverwrite:
    def _post(self, api_client, catalog, table=NAME):
        with patch("api.routes.ingestion.get_catalog", return_value=catalog), \
             patch("api.routes.ingestion.validate_bucket_configured", return_value=None), \
             patch("api.middleware.auth.is_auth_enabled", return_value=False):
            return api_client.post(
                "/ingest/bulk/merge",
                params={"domain": "c", "database": "n", "table_name": table, "mode": "overwrite"},
                files=[("files", ("a.csv", b"name,day\na,x\nb,y\n", "text/csv"))],
            )

    @pytest.mark.parametrize("table", [NAME, "brand_new"])
    def test_overwrites_or_creates(self, api_client, catalog, table):
        response = self._post(api_client, catalog, table)
        assert response.status_code == 200, response.text
        assert response.json()["total_rows"] == 2
        assert catalog.catalog.load_table(f"{NS}.{table}").scan().to_arrow().num_rows == 2

    def test_unwritable_data_is_a_422_and_keeps_the_old_table(self, api_client, catalog):
        with patch("pyiceberg.table.Transaction.append", side_effect=ValueError("bad type")):
            response = self._post(api_client, catalog)
        assert response.status_code == 422, response.text
        assert rows(catalog) == OLD.to_pydict()
