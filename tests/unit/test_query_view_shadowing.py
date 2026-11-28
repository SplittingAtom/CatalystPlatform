"""Wave-2 L7: table-reference detection accepts any whitespace; catalog failure fails closed."""

from unittest.mock import MagicMock, patch

import pytest

from core.query import _lake_tables_and_views
from core.view_access import ViewRecord

VIEWS = {"c.n.t": ViewRecord("SELECT 1 AS a", None, "public")}


def _catalog(tables=("c.n.t",)):
    cat = MagicMock()
    cat.list_namespaces.return_value = ["c.n"]
    cat.list_tables.return_value = [t.split(".")[-1] for t in tables]
    return cat


@pytest.mark.parametrize("sql", [
    "SELECT * FROM c.n.t",
    "SELECT * FROM\nc.n.t",
    "SELECT * FROM\tc.n.t",
    "select * from\r\n  c.n.t",
    "SELECT * FROM(c.n.t)",
    "SELECT * FROM c.n.x JOIN\nc.n.t ON true",
])
def test_lake_table_wins_over_colliding_view_for_any_whitespace(sql):
    with patch("core.query._get_available_views", return_value=VIEWS), \
         patch("core.query._list_lake_tables", return_value={"c.n.t"}):
        tables, listed, views = _lake_tables_and_views(_catalog(), sql, None)
    assert listed and "c.n.t" in tables
    assert views == {}


def test_catalog_failure_skips_all_view_splicing():
    views = {"c.n.v": ViewRecord("SELECT 1 AS a", None, "public"), **VIEWS}
    with patch("core.query._get_available_views", return_value=views), \
         patch("core.query._list_lake_tables", side_effect=RuntimeError("catalog down")):
        tables, listed, resolved = _lake_tables_and_views(_catalog(), "SELECT * FROM c.n.t", None)
    assert (tables, listed, resolved) == (set(), False, {})
