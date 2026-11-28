"""H2: saved views go through the same Shield enforcement as /query/sql.

* ``GET /views/{id}/data`` runs the view SQL with the CALLER's row filters and
  masks applied at registration (and denies), behind the CAT-253 lake gate.
* View schema inference runs over policy-applied relations, so
  ``PIVOT ... ON <masked column>`` cannot turn raw values into column names.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyarrow as pa
import pytest

from core.data_policies.enforcement import TablePolicy
from core.data_policies.models import MaskingDirective

TABLE = "c.n.t"
RAW = pa.table({
    "id": [1, 2, 3, 4],
    "region": ["east", "west", "east", "west"],
    "ssn": ["111-11-1111", "222-22-2222", "333-33-3333", "444-44-4444"],
})
RAW_SSNS = set(RAW.column("ssn").to_pylist())
MASKED = TablePolicy(
    ("region = 'east'",),
    (MaskingDirective(table=TABLE, column="ssn", function="redact", config={}, matched_policy="p"),),
)


def _iceberg_table(arrow: pa.Table) -> MagicMock:
    table = MagicMock()
    schema = MagicMock()
    schema.fields = [SimpleNamespace(name=n) for n in arrow.column_names]
    table.schema.return_value = schema

    def scan(selected_fields=("*",), row_filter=None, **_):
        s = MagicMock()
        cols = arrow.column_names if tuple(selected_fields) == ("*",) else list(selected_fields)
        s.to_arrow.return_value = arrow.select(cols)
        s.count.return_value = arrow.num_rows
        return s

    table.scan.side_effect = scan
    return table


@pytest.fixture
def lake():
    catalog = MagicMock()
    catalog.list_namespaces.return_value = ["c.n"]
    catalog.list_tables.return_value = ["t"]
    catalog.get_table.return_value = _iceberg_table(RAW)
    cfg = SimpleNamespace(memory_limit="256MB", threads=1, temp_directory="/tmp",
                          max_result_rows=0, streaming_enabled=False)
    with patch("core.query._get_available_views", return_value={}), \
         patch("core.query._get_fusion_identifiers", return_value={}), \
         patch("core.query.count_only_projection", return_value=None), \
         patch("config.settings.get_duckdb_config", return_value=cfg), \
         patch("core.catalog.Catalog", return_value=catalog):
        yield catalog


def _resolver(policy=MASKED):
    def resolve(tables):
        return {TABLE: policy} if TABLE in tables else {}
    return resolve


def _deny(tables):
    raise PermissionError(f"Access denied to table(s): {TABLE}.")


def _repo_with_view(sql: str):
    from core.views_repository import ViewsRepository

    repo = ViewsRepository.__new__(ViewsRepository)
    repo.get_view = MagicMock(return_value=SimpleNamespace(sql=sql))
    cursor = MagicMock()
    ctx = MagicMock()
    ctx.__enter__.return_value = cursor
    repo._get_cursor = MagicMock(return_value=ctx)
    return repo


# ------------------------------------------------------- execute_view ----

class TestExecuteViewAppliesCallerPolicy:
    def test_masks_and_row_filters_apply(self, lake):
        repo = _repo_with_view("SELECT id, ssn FROM c.n.t ORDER BY id")
        out = repo.execute_view(uuid4(), uuid4(), 100, policy_resolver=_resolver())
        assert out["data"]["id"] == [1, 3]
        assert out["data"]["ssn"] == ["***", "***"]

    def test_denied_table_raises_permission_error(self, lake):
        repo = _repo_with_view("SELECT * FROM c.n.t")
        with pytest.raises(PermissionError):
            repo.execute_view(uuid4(), uuid4(), 100, policy_resolver=_deny)

    def test_without_resolver_runs_as_the_user_id(self, lake):
        user_id = uuid4()
        repo = _repo_with_view("SELECT ssn FROM c.n.t")
        with patch("core.data_policies.principal.resolver_for_owner",
                   return_value=_resolver()) as owner:
            out = repo.execute_view(uuid4(), user_id, 100)
        owner.assert_called_once_with(user_id)
        assert set(out["data"]["ssn"]) == {"***"}


# --------------------------------------------------- schema inference ----

class TestSchemaInferenceIsPolicyApplied:
    def test_pivot_on_masked_column_never_names_columns_with_raw_values(self, lake):
        from core.views_repository import infer_view_schema

        fields = infer_view_schema("PIVOT c.n.t ON ssn USING count(*)", policy_resolver=_resolver())
        names = {f.name for f in fields}
        assert names, "inference should still succeed over masked data"
        assert not names & RAW_SSNS
        assert "***" in names

    def test_pivot_respects_row_filter(self, lake):
        from core.views_repository import infer_view_schema

        policy = TablePolicy(("region = 'east'",), ())
        fields = infer_view_schema("PIVOT c.n.t ON ssn USING count(*)", policy_resolver=_resolver(policy))
        names = {f.name for f in fields}
        assert names & RAW_SSNS == {"111-11-1111", "333-33-3333"}

    def test_denied_inference_returns_no_schema(self, lake):
        from core.views_repository import infer_view_schema

        assert infer_view_schema("PIVOT c.n.t ON ssn USING count(*)", policy_resolver=_deny) == []

    def test_create_view_infers_as_the_owner(self, lake):
        from core.views_repository import ViewsRepository

        owner_id = uuid4()
        repo = ViewsRepository.__new__(ViewsRepository)
        repo._get_cursor = MagicMock(side_effect=RuntimeError("stop after inference"))
        with patch("core.views_repository.infer_view_schema", return_value=[]) as infer, \
             patch("core.data_policies.principal.resolver_for_owner",
                   return_value="owner-resolver") as owner, \
             patch("core.view_access.ensure_not_lake_table"), \
             pytest.raises(RuntimeError):
            view = SimpleNamespace(sql="SELECT 1", catalog="c", namespace="n", name="v")
            repo.create_view(view, owner_id)
        owner.assert_called_once_with(owner_id)
        infer.assert_called_once_with("SELECT 1", policy_resolver="owner-resolver")


# --------------------------------------------------------------- route ----

class TestViewDataRoute:
    def _user(self):
        return SimpleNamespace(id=uuid4(), groups=[], is_super_admin=False, email="u@x")

    def test_route_gates_lake_read_and_passes_caller_resolver(self):
        from api.routes import views as views_routes

        user = self._user()
        request = SimpleNamespace(state=SimpleNamespace(user=user))
        repo = MagicMock()
        repo.execute_view.return_value = {"ok": True}
        with patch.object(views_routes, "get_repository", return_value=repo), \
             patch("api.routes.views.require_lake_read") as gate:
            assert views_routes.get_view_data(uuid4(), request, 10, user) == {"ok": True}
        gate.assert_called_once_with(request)
        resolver = repo.execute_view.call_args.kwargs["policy_resolver"]
        assert resolver.viewer.user_id == str(user.id)

    def test_policy_denial_is_403_policy_denied(self):
        from api.query_errors import QueryHTTPException
        from api.routes import views as views_routes

        user = self._user()
        request = SimpleNamespace(state=SimpleNamespace(user=user))
        repo = MagicMock()
        repo.execute_view.side_effect = PermissionError("Access denied to table(s): c.n.t.")
        with patch.object(views_routes, "get_repository", return_value=repo), \
             patch("api.routes.views.require_lake_read"), \
             pytest.raises(QueryHTTPException) as exc:
            views_routes.get_view_data(uuid4(), request, 10, user)
        assert exc.value.status_code == 403
        assert exc.value.error_code == "POLICY_DENIED"


class TestViewWriteRoutes:
    def test_post_views_is_routed_to_create_view(self):
        from api.routes import views as views_routes

        posts = [r for r in views_routes.router.routes
                 if "POST" in getattr(r, "methods", set()) and r.path == "/views"]
        assert [r.endpoint for r in posts] == [views_routes.create_view]

    def test_create_infers_as_the_caller_behind_the_lake_gate(self):
        from api.routes import views as views_routes

        user = SimpleNamespace(id=uuid4(), groups=[], is_super_admin=False, email="u@x")
        request = SimpleNamespace(state=SimpleNamespace(user=user))
        repo = MagicMock()
        body = SimpleNamespace(visibility=None, group_ids=None, catalog="c", namespace="n", name="v")
        with patch.object(views_routes, "get_repository", return_value=repo), \
             patch("api.routes.views.require_lake_read") as gate:
            views_routes.create_view(body, request, user)
        gate.assert_called_once_with(request)
        resolver = repo.create_view.call_args.kwargs["policy_resolver"]
        assert resolver.viewer.user_id == str(user.id)

    def test_update_infers_as_the_caller_behind_the_lake_gate(self):
        from api.routes import views as views_routes

        user = SimpleNamespace(id=uuid4(), groups=[], is_super_admin=False, email="u@x")
        request = SimpleNamespace(state=SimpleNamespace(user=user))
        repo = MagicMock()
        update = SimpleNamespace(visibility=None, group_ids=None, sql="SELECT 1")
        with patch.object(views_routes, "get_repository", return_value=repo), \
             patch("api.routes.views.require_lake_read") as gate:
            views_routes.update_view(uuid4(), update, request, user)
        gate.assert_called_once_with(request)
        resolver = repo.update_view.call_args.kwargs["policy_resolver"]
        assert resolver.viewer.user_id == str(user.id)


def test_policy_engine_unavailable_is_503_policy_error():
    from api.query_errors import classify
    from core.data_policies.principal import PolicyEngineUnavailable

    status, code, _ = classify(PolicyEngineUnavailable("Shield down"))
    assert (status, code) == (503, "POLICY_ERROR")
