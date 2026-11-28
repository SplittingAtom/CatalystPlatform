"""L10: only views the caller may see are spliced into their query, and a view
can never shadow a real lake table (reject at creation; real tables win on load).
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyarrow as pa
import pytest

from core.data_policies.principal import BoundResolver, Viewer
from core.view_access import ViewNameConflict, ViewRecord, can_view, visible_views

OWNER = str(uuid4())
OTHER = str(uuid4())


def _resolver(viewer):
    return BoundResolver(lambda tables: {}, viewer)


class TestVisibility:
    RECORDS = {
        "c.n.mine": ViewRecord("SELECT 1 AS a", OWNER, "private"),
        "c.n.theirs": ViewRecord("SELECT 2 AS a", OTHER, "private"),
        "c.n.pub": ViewRecord("SELECT 3 AS a", OTHER, "public"),
        "c.n.team": ViewRecord("SELECT 4 AS a", OTHER, "group", frozenset({"g1"})),
    }

    def test_owner_public_and_member_groups_only(self):
        viewer = Viewer(OWNER, frozenset({"g1"}))
        assert set(visible_views(self.RECORDS, viewer, set())) == {"c.n.mine", "c.n.pub", "c.n.team"}

    def test_non_member_does_not_see_group_view(self):
        assert set(visible_views(self.RECORDS, Viewer(OWNER), set())) == {"c.n.mine", "c.n.pub"}

    def test_unknown_caller_sees_public_only(self):
        assert set(visible_views(self.RECORDS, None, set())) == {"c.n.pub"}

    def test_lake_table_wins_over_view(self):
        assert "c.n.pub" not in visible_views(self.RECORDS, Viewer(OWNER), {"c.n.pub"})

    def test_values_are_sql(self):
        assert visible_views(self.RECORDS, Viewer(OWNER), set())["c.n.mine"] == "SELECT 1 AS a"

    def test_can_view_rules(self):
        assert can_view(Viewer(OWNER), ViewRecord("x", OWNER, "private"))
        assert not can_view(Viewer(OWNER), ViewRecord("x", OTHER, "private"))


# --------------------------------------------------------- query engine ----

RAW = pa.table({"id": [1, 2], "secret": ["s1", "s2"]})


@pytest.fixture
def lake():
    table = MagicMock()
    schema = MagicMock()
    schema.fields = [SimpleNamespace(name=n) for n in RAW.column_names]
    table.schema.return_value = schema

    def scan(selected_fields=("*",), row_filter=None, **_):
        s = MagicMock()
        cols = RAW.column_names if tuple(selected_fields) == ("*",) else list(selected_fields)
        s.to_arrow.return_value = RAW.select(cols)
        s.count.return_value = RAW.num_rows
        return s

    table.scan.side_effect = scan
    catalog = MagicMock()
    catalog.list_namespaces.return_value = ["c.n"]
    catalog.list_tables.return_value = ["t"]
    catalog.get_table.return_value = table
    cfg = SimpleNamespace(memory_limit="256MB", threads=1, temp_directory="/tmp",
                          max_result_rows=0, streaming_enabled=False)
    with patch("core.query._get_fusion_identifiers", return_value={}), \
         patch("core.query.count_only_projection", return_value=None), \
         patch("config.settings.get_duckdb_config", return_value=cfg):
        yield catalog


def _query(catalog, sql, views, viewer):
    from core.query import query_sql

    with patch("core.query._get_available_views", return_value=views):
        return query_sql(catalog, sql, policy_resolver=_resolver(viewer)).to_pydict()


class TestQueryEngineSplicing:
    def test_owner_view_is_expanded(self, lake):
        views = {"c.n.v": ViewRecord("SELECT 42 AS answer", OWNER, "private")}
        assert _query(lake, "SELECT * FROM c.n.v", views, Viewer(OWNER)) == {"answer": [42]}

    def test_other_users_private_view_is_not_expanded(self, lake):
        views = {"c.n.v": ViewRecord("SELECT 42 AS answer", OTHER, "private")}
        with pytest.raises(Exception) as exc:
            _query(lake, "SELECT * FROM c.n.v", views, Viewer(OWNER))
        assert "42" not in str(exc.value)

    def test_view_cannot_shadow_a_lake_table(self, lake):
        views = {"c.n.t": ViewRecord("SELECT 'poisoned' AS secret", OTHER, "public")}
        out = _query(lake, "SELECT secret FROM c.n.t ORDER BY id", views, Viewer(OWNER))
        assert out == {"secret": ["s1", "s2"]}


class TestLoadAvailableViews:
    def test_loads_access_metadata(self):
        import core.query as q

        row = {"catalog": "C", "namespace": "n", "name": "v", "sql_text": "SELECT 1",
               "owner_id": OWNER, "visibility": "group", "group_ids": ["g1", None]}
        cursor = MagicMock()
        cursor.fetchall.return_value = [row]
        ctx = MagicMock()
        ctx.__enter__.return_value = cursor
        repo = MagicMock()
        repo._get_cursor.return_value = ctx
        with patch("config.settings.get_catalog_db_uri", return_value="pg://x"), \
             patch("core.views_repository.ViewsRepository", return_value=repo):
            views = q._load_available_views()
        assert views == {"c.n.v": ViewRecord("SELECT 1", OWNER, "group", frozenset({"g1"}))}
        assert "view_group_access" in cursor.execute.call_args.args[0]


class TestQueryRouteResolverCarriesViewer:
    def test_policy_resolver_knows_the_caller(self):
        from api.routes.query import _policy_resolver

        user = SimpleNamespace(id=uuid4(), groups=[SimpleNamespace(id="g1", name="x")])
        request = SimpleNamespace(state=SimpleNamespace(user=user))
        assert _policy_resolver(request).viewer == Viewer(str(user.id), frozenset({"g1"}))


# -------------------------------------------------------------- creation ----

class TestCreationRejectsTableNames:
    def test_create_view_rejects_existing_table_identifier(self):
        from core.views_repository import ViewsRepository

        repo = ViewsRepository.__new__(ViewsRepository)
        repo._get_cursor = MagicMock(side_effect=AssertionError("must not write"))
        catalog = MagicMock()
        catalog.table_exists.return_value = True
        view = SimpleNamespace(catalog="c", namespace="n", name="t", sql="SELECT 1")
        with patch("core.catalog.Catalog", return_value=catalog), \
             pytest.raises(ViewNameConflict):
            repo.create_view(view, uuid4(), schema=[])
        catalog.table_exists.assert_called_once_with("c.n.t")

    def test_rename_view_rejects_existing_table_identifier(self):
        from core.views_repository import ViewsRepository

        repo = ViewsRepository.__new__(ViewsRepository)
        repo._get_cursor = MagicMock(side_effect=AssertionError("must not write"))
        catalog = MagicMock()
        catalog.table_exists.return_value = True
        with patch("core.catalog.Catalog", return_value=catalog), \
             pytest.raises(ViewNameConflict):
            repo.rename_view("c", "n", "v", "c", "n", "t")

    def test_route_maps_conflict_to_409(self):
        from fastapi import HTTPException

        from api.routes import views as views_routes

        user = SimpleNamespace(id=uuid4(), groups=[], is_super_admin=False, email="u@x")
        request = SimpleNamespace(state=SimpleNamespace(user=user))
        repo = MagicMock()
        repo.create_view.side_effect = ViewNameConflict("c.n.t is a lake table")
        body = SimpleNamespace(visibility=None, group_ids=None, catalog="c", namespace="n", name="t")
        with patch.object(views_routes, "get_repository", return_value=repo), \
             patch("api.routes.views.require_lake_read"), \
             pytest.raises(HTTPException) as exc:
            views_routes.create_view(body, request, user)
        assert exc.value.status_code == 409
