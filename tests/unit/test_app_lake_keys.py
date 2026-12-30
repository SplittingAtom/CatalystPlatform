"""CAT-384: an application's key reads its declared tables and nothing else.

The HTTP tests run the real AuthMiddleware, the real /query routes and the real
DuckDB engine over a two-table fake lake; only the key store is faked.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pyarrow as pa
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
import api.routes.query as query_routes
import core.compute.provisioner as prov
from core.compute.config import get_compute_settings
from core.compute.lake_declaration import declared_lake_tables
from core.introspection import TokenType, classify_credential
from core.user_api_keys_repository import AppKeyPrincipal
from core.view_access import ViewRecord
from models.auth import AccessLevel, CurrentUser, PermissionMatrix
from tests.unit.test_view_policy_enforcement import _iceberg_table

KEY = "ak_live_" + "k" * 43
OPEN, SECRET = "c.n.open", "c.n.secret"


def _user(level=AccessLevel.READER):
    return CurrentUser(id=uuid4(), supabase_id=None, email="o@example.com", display_name="o", role=None, groups=[],
                       is_super_admin=False, effective_permissions=PermissionMatrix({"query": level}),
                       is_service_account=False)


@pytest.fixture
def app(monkeypatch):
    world = SimpleNamespace(principal=AppKeyPrincipal(_user(), frozenset({OPEN})), denied=set(), views={}, lookups=0)

    class Keys:
        def validate_app_key(self, key):
            world.lookups += 1
            return world.principal if key == KEY else None

        def validate_personal_key(self, key):
            raise AssertionError("an application key must never be tried as a personal key")

    catalog = MagicMock()
    catalog.list_namespaces.return_value = ["c.n"]
    catalog.list_tables.return_value = ["open", "secret"]
    rows = _iceberg_table(pa.table({"id": [1, 2]}))
    catalog.get_table.return_value = rows
    world.catalog = catalog

    def shield(tables, request):
        denied = [t for t in tables if t in world.denied]
        if denied:
            raise PermissionError(f"Access denied to table(s): {', '.join(denied)}")
        return [], []

    cfg = SimpleNamespace(memory_limit="256MB", threads=1, temp_directory="/tmp", max_result_rows=0,
                          streaming_enabled=False)

    async def key_auth(self, module):
        return "key_auth"

    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(authmod, "is_dev_super_admin_bypass", lambda: False)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_user_api_keys_repository", lambda self: Keys())
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: None)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_module_auth_mode", key_auth)
    monkeypatch.setattr(query_routes, "get_catalog", lambda: catalog)
    monkeypatch.setattr(query_routes, "_evaluate_table_policies", shield)
    monkeypatch.setattr(query_routes, "_check_query_rate_limit", lambda request: None)
    monkeypatch.setattr(query_routes, "_audit_query", lambda *a, **k: None)
    monkeypatch.setattr(query_routes, "_publish_query_event", lambda *a, **k: None)
    monkeypatch.setattr(query_routes, "_execute_on_datafusion",
                        AsyncMock(side_effect=AssertionError("DataFusion does not know the table limit")))
    monkeypatch.setattr("core.query._get_available_views", lambda: world.views)
    monkeypatch.setattr("core.query._get_fusion_identifiers", lambda: {})
    monkeypatch.setattr("config.settings.get_duckdb_config", lambda: cfg)
    authmod.reset_auth_enabled_cache()

    api = FastAPI()
    api.add_middleware(authmod.AuthMiddleware)
    api.include_router(query_routes.router)

    @api.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def anything_else(path: str, request: Request):
        raise AssertionError(f"reached {request.method} /{path}")

    world.client = TestClient(api)
    yield world
    authmod.reset_auth_enabled_cache()


def _sql(world, sql, **body):
    return world.client.post("/query/sql", json={"sql": sql, **body}, headers={"X-API-Key": KEY})


def test_a_declared_table_can_be_read(app):
    response = _sql(app, f"SELECT id FROM {OPEN} ORDER BY id")
    assert response.status_code == 200, response.text
    assert response.json()["data"]["id"] == [1, 2]


@pytest.mark.parametrize("sql", [
    f"SELECT * FROM {SECRET}",
    f"SELECT COUNT(*) FROM {SECRET}",
    "SELECT COUNT(*) FROM secret",
    'SELECT * FROM "c"."n"."secret"',
    "SELECT * FROM C.N.SECRET",
    f"SELECT * FROM {OPEN} UNION ALL SELECT * FROM {SECRET}",
    f"SELECT * FROM {OPEN} WHERE id IN (SELECT id FROM {SECRET})",
    f"WITH x AS (SELECT * FROM {SECRET}) SELECT * FROM x",
    f"DESCRIBE {SECRET}",
    f"SUMMARIZE {SECRET}",
])
def test_no_form_of_sql_reads_another_table(app, sql):
    response = _sql(app, sql)
    assert response.status_code in (400, 403), response.text
    assert "data" not in response.json()
    assert all("secret" not in str(c).lower() for c in app.catalog.get_table.call_args_list)


@pytest.mark.parametrize("engine", ["datafusion", "auto"])
def test_the_engine_that_does_not_know_the_limit_is_never_used(app, engine):
    assert _sql(app, f"SELECT id FROM {OPEN}", engine=engine).json()["engine"] == "duckdb"


def test_a_view_needs_every_table_behind_it_declared(app):
    owner = str(app.principal.user.id)
    app.views = {
        "c.n.v_open": ViewRecord(sql=f"SELECT id FROM {OPEN}", owner_id=owner, visibility="private",
                                   group_ids=frozenset()),
        "c.n.v_secret": ViewRecord(sql=f"SELECT id FROM {SECRET}", owner_id=owner, visibility="private",
                                     group_ids=frozenset()),
    }
    assert _sql(app, "SELECT * FROM c.n.v_open").status_code == 200
    assert _sql(app, "SELECT * FROM c.n.v_secret").status_code == 403


def test_the_owner_losing_a_table_takes_it_from_the_application(app):
    assert _sql(app, f"SELECT id FROM {OPEN}").status_code == 200
    app.denied.add(OPEN)
    assert _sql(app, f"SELECT id FROM {OPEN}").status_code == 403


def test_an_owner_without_query_access_gives_none(app, monkeypatch):
    monkeypatch.setattr("core.lake_read_gate.gate_mode", lambda: "enforce")
    app.principal = AppKeyPrincipal(_user(AccessLevel.NONE), frozenset({OPEN}))
    assert _sql(app, f"SELECT id FROM {OPEN}").status_code == 403


@pytest.mark.parametrize("sql", ["CREATE TABLE t AS SELECT 1", "SELECT 1; SELECT 2", "INSERT INTO c.n.open VALUES (1)"])
def test_it_is_read_only(app, sql):
    assert _sql(app, sql).status_code == 400


@pytest.mark.parametrize("method,path", [
    ("POST", "/query/sql/paginated"), ("POST", "/query/sql/column-stats"), ("POST", "/query/explain"),
    ("POST", "/query"), ("POST", "/query/ctas"), ("GET", "/query/c.n/open"), ("GET", "/query/sql"),
    ("POST", "/query/sql/"), ("POST", "//query/sql"), ("GET", "/tables"), ("GET", "/v1/catalyst/namespaces"),
    ("GET", "/features/views"), ("POST", "/data/ingest"), ("GET", "/me/api-keys"), ("GET", "/runtimes"),
    ("POST", "/agents/x/invoke"),
])
@pytest.mark.parametrize("header", ["X-API-Key", "Authorization"])
def test_every_other_request_is_refused(app, method, path, header):
    value = KEY if header == "X-API-Key" else f"Bearer {KEY}"
    assert app.client.request(method, path, json={}, headers={header: value}).status_code == 403


def test_unknown_key_is_refused_and_only_good_answers_are_cached(app):
    headers = {"X-API-Key": "ak_live_" + "x" * 43}
    for _ in range(2):
        assert app.client.post("/query/sql", json={"sql": "SELECT 1"}, headers=headers).status_code == 401
    assert app.lookups == 2


def test_introspection_never_reports_it_active(app):
    """Flight and the MCP servers would then treat it as the owner."""
    assert asyncio.run(authmod.AuthMiddleware(app=None).resolve_credential(KEY)) is None
    assert classify_credential(KEY) is TokenType.JWT  # i.e. no key kind of its own


# ----------------------------------------------- AutoML Studio's deploy key ---

BASE = "/workspaces/acme/projects/demo/models"


@pytest.mark.parametrize("method,path,allowed", [
    ("POST", BASE, True), ("POST", f"{BASE}/m-1/versions", True), ("POST", f"{BASE}/m-1/deployment", True),
    ("POST", f"{BASE}/m-1/deployment/promote", True), ("GET", f"{BASE}/m-1/deployment", True),
    ("POST", f"{BASE}/m-1/deployment/keys", True),
    ("GET", BASE, False), ("GET", f"{BASE}/m-1", False), ("DELETE", f"{BASE}/m-1", False),
    ("DELETE", f"{BASE}/m-1/deployment", False), ("POST", f"{BASE}/m-1/deployment/auth-mode", False),
    ("POST", f"{BASE}/m-1/versions/from-runtime", False), ("POST", f"{BASE}/m-1/versions/from-forge", False),
    ("POST", f"{BASE}/m-1/deployment/rollback", False), ("PATCH", f"{BASE}/m-1/deployment/settings", False),
    ("POST", "/workspaces/acme/projects/other/models", False), ("POST", "/workspaces/x/projects/demo/models", False),
    ("POST", f"{BASE}x", False), ("POST", f"{BASE}/../../other/models", False), ("POST", f"{BASE}/a%2Fb/versions", False),
    ("POST", "/query/sql", False), ("POST", "/runtimes", False), ("GET", "/features/views", False),
])
def test_deploy_key(method, path, allowed):
    assert authmod._app_key_allows(AppKeyPrincipal(_user(), deploy_project="acme/demo"), method, path) is allowed
    assert authmod._app_key_allows(AppKeyPrincipal(_user(), frozenset({OPEN})), method, path) is (path == "/query/sql")


def test_a_key_without_limits_may_do_nothing():
    for method, path in [("POST", "/query/sql"), ("POST", "/workspaces//projects//models"), ("POST", BASE)]:
        assert not authmod._app_key_allows(AppKeyPrincipal(_user()), method, path)


def test_deploy_key_cannot_query_through_the_app(app):
    app.principal = AppKeyPrincipal(_user(), deploy_project="acme/demo")
    assert _sql(app, "SELECT 1").status_code == 403


@pytest.mark.parametrize("fails", [False, True])
def test_serving_uses_a_temporary_key_for_compute_and_revokes_it(monkeypatch, fails):
    import services.serving.deployments_api as deploy

    store, key_id, seen = MagicMock(), uuid4(), []
    store.create_instance_key.return_value = ("pk_live_temporary", key_id)
    monkeypatch.setattr("core.user_api_keys_repository.UserApiKeysRepository", lambda uri: store)
    user = _user()
    request = SimpleNamespace(state=SimpleNamespace(authenticated_via="app_key"), headers={"X-API-Key": KEY})

    async def run():
        credential, temporary = await deploy._compute_credential(request, user)

        async def work():
            store.deactivate_key_by_id.assert_not_called()
            seen.append(credential)
            if fails:
                raise RuntimeError("deploy failed")

        await deploy._then_revoke(work(), temporary)

    if fails:
        with pytest.raises(RuntimeError):
            asyncio.run(run())
    else:
        asyncio.run(run())
    assert seen == ["pk_live_temporary"]
    assert store.create_instance_key.call_args.args == (user.id,)
    store.deactivate_key_by_id.assert_called_once_with(key_id)


@pytest.mark.parametrize("step", ["create_deployment", "history_start", "set_status"])
def test_temporary_key_is_revoked_when_the_deployment_cannot_be_recorded(monkeypatch, step):
    import services.serving.deployments_api as deploy

    async def nothing(*args, **kwargs):
        return None

    key_id, revoked = uuid4(), []

    async def credential(request, user):
        return "pk_live_temporary", key_id

    async def revoke(key):
        revoked.append(key)

    monkeypatch.setattr(deploy, "_require_access", nothing)
    monkeypatch.setattr(deploy, "_model_or_404", lambda *a: {"id": "m"})
    monkeypatch.setattr(deploy, "_resolve_version", lambda *a: {"id": "v", "version": 1})
    monkeypatch.setattr(deploy, "_compute_credential", credential)
    monkeypatch.setattr(deploy, "_revoke", revoke)
    monkeypatch.setattr(deploy, "publish_serving_event", MagicMock())
    state = MagicMock()
    monkeypatch.setattr(deploy, "_state", lambda request: state)
    getattr(state.deployments, step).side_effect = RuntimeError("database is down")
    if step == "set_status":
        found = deploy.da.Target({"id": "m", "slug": "m", "workspace": "acme", "project": "demo"},
                                 {"id": "d", "status": "healthy"}, "owner")

        async def authorized(*args):
            return found

        monkeypatch.setattr(deploy.da, "authorize", authorized)
        call = deploy._promote_impl(None, "acme", "demo", "m", 1, _user(), action="promote")
    else:
        state.deployments.get_by_model.return_value = None
        call = deploy.create_deployment(None, "acme", "demo", "m", deploy.DeploymentCreate(), _user())
    with pytest.raises(RuntimeError):
        asyncio.run(call)
    assert revoked == [key_id]
    state.orchestrator.run_deploy.assert_not_called()


def test_other_callers_keep_their_own_credential():
    import services.serving.deployments_api as deploy

    request = SimpleNamespace(state=SimpleNamespace(authenticated_via="api_key"), headers={"X-API-Key": "pk_live_x"})
    assert asyncio.run(deploy._compute_credential(request, _user())) == ("pk_live_x", None)


# ------------------------------------------------------------ foundry.yaml ---

def test_declaration():
    assert declared_lake_tables({}) is None
    assert declared_lake_tables({"lake_tables": None}) == ()
    assert declared_lake_tables({"lake_tables": []}) == ()
    assert declared_lake_tables({"lake_tables": ["C.n.T", "c.n.t", " c.n.u "]}) == ("c.n.t", "c.n.u")


@pytest.mark.parametrize("bad", ["c.n.t", ["c.n"], ["c.n.*"], ["*"], [1], {"c": 1}, ["c.n.t; x"], ["a.b.c.d"],
                                 [f"c.n.t{i}" for i in range(51)]])
def test_malformed_declaration_is_an_error(bad):
    with pytest.raises(ValueError):
        declared_lake_tables({"lake_tables": bad})


# ------------------------------------------------------------- provisioner ---

def _provisioner(**settings):
    from dataclasses import replace

    p = prov.WorkspaceProvisioner(repository=MagicMock(), k8s=AsyncMock(), settings=replace(
        get_compute_settings(), **{"forgejo_admin_token": "t", **settings}))
    p._lake_repo = MagicMock()
    p._lake_repo.create_instance_key.return_value = (KEY, uuid4())
    return p


def test_key_follows_the_declaration():
    p = _provisioner()
    assert p._mint_lake_credential(uuid4(), "s", ()) == ("", None)
    p._lake_repo.create_instance_key.assert_not_called()
    p._mint_lake_credential(uuid4(), "s", (OPEN,))
    assert p._lake_repo.create_instance_key.call_args.kwargs["tables"] == (OPEN,)
    p._mint_lake_credential(uuid4(), "s", None)
    assert "tables" not in p._lake_repo.create_instance_key.call_args.kwargs
    p._mint_lake_credential(uuid4(), "s", (), "acme/demo")
    assert p._lake_repo.create_instance_key.call_args.kwargs["deploy_project"] == "acme/demo"


def test_environment():
    p = _provisioner()
    assert p._lake_env("") == {}
    assert set(p._lake_env(KEY)) == {"CATALYST_API_URL", "CATALYST_API_KEY"}
    assert "CATALYST_ICEBERG_URI" in p._lake_env("pk_live_x")
    assert p._lake_env(KEY, "automl-studio") == {"CATALYST_DEPLOY_KEY": KEY}


@pytest.mark.parametrize("stored,file,expected", [
    (None, {}, None),                              # before CAT-384 and not moved: owner's key
    (None, {"lake_tables": []}, ()),               # moved, reads nothing
    (None, {"lake_tables": [OPEN]}, (OPEN,)),      # moved
    ([OPEN], {"lake_tables": [SECRET]}, (SECRET,)),
    ([OPEN], {}, ()),                              # entry removed: never back to the owner's key
    ([OPEN], None, (OPEN,)),                       # unreadable: last known answer
    ([], None, ()),
    (None, None, None),
])
def test_restart(monkeypatch, stored, file, expected):
    monkeypatch.setattr(prov, "_read_foundry_app", lambda *a: file)
    ws = SimpleNamespace(type=prov.RuntimeType.APPLICATION, lake_tables=stored, project_ref="o/r", slug="s")
    assert asyncio.run(_provisioner()._lake_tables_on_start(ws, "python-app")) == expected


def test_restart_of_a_development_runtime_and_of_automl(monkeypatch):
    monkeypatch.setattr(prov, "_read_foundry_app", lambda *a: {"lake_tables": [OPEN]})
    p = _provisioner()
    dev = SimpleNamespace(type=prov.RuntimeType.DEVELOPMENT, lake_tables=None, project_ref="o/r", slug="s")
    studio = SimpleNamespace(type=prov.RuntimeType.APPLICATION, lake_tables=None, project_ref="o/r", slug="s")
    assert asyncio.run(p._lake_tables_on_start(dev, "jupyterlab")) is None
    assert asyncio.run(p._lake_tables_on_start(studio, "automl-studio")) == ()


@pytest.mark.parametrize("status,body,expected", [
    (200, "app:\n  lake_tables: [c.n.open]\n", {"lake_tables": ["c.n.open"]}),
    (404, "", {}), (500, "", None), (401, "", None), (200, "a: [", None),
])
def test_an_unreadable_file_is_not_mistaken_for_a_missing_one(monkeypatch, status, body, expected):
    monkeypatch.setattr("httpx.get", lambda *a, **k: SimpleNamespace(status_code=status, text=body))
    assert prov._read_foundry_app("http://git/o/r.git", None) == expected
    assert prov._fetch_foundry_yaml("http://git/o/r.git", None) == (expected or {})
