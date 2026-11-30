"""CAT-253: lake reads need query:reader+ (off = audit, on = enforce)."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import api.lake_read_gate as gate
import core.lake_read_gate as core_gate
import api.routes.query as query_routes
from api.query_errors import QueryHTTPException, query_exception_handler
from models.auth import AccessLevel, CurrentUser, PermissionMatrix


def _user(level=None, super_admin=False, service=False):
    perms = {"query": level} if level else {}
    return CurrentUser(
        id=uuid4(), email="u@x.io", is_super_admin=super_admin, is_service_account=service,
        effective_permissions=PermissionMatrix(perms),
    )


READER = _user(AccessLevel.READER)
CONTRIB = _user(AccessLevel.CONTRIBUTOR)
NONE = _user(None)
SUPER = _user(None, super_admin=True)
API_KEY_NONE = _user(None, service=True)
API_KEY_READER = _user(AccessLevel.READER, service=True)


def _request(user):
    return SimpleNamespace(state=SimpleNamespace(user=user))


@pytest.fixture
def flag(monkeypatch):
    state = {"on": False, "denied": 0}
    monkeypatch.setattr(core_gate, "gate_mode", lambda: "enforce" if state["on"] else "audit")
    monkeypatch.setattr(core_gate, "_record_would_deny", lambda engine: state.__setitem__("denied", state["denied"] + 1))
    return state


@pytest.mark.parametrize("user", [READER, CONTRIB, SUPER, API_KEY_READER])
@pytest.mark.parametrize("on", [False, True])
def test_permitted_principals_pass_without_counting(flag, user, on):
    flag["on"] = on
    gate.require_lake_read(_request(user))
    assert flag["denied"] == 0


@pytest.mark.parametrize("user", [NONE, API_KEY_NONE, None])
def test_off_audits_but_never_blocks(flag, user):
    gate.require_lake_read(_request(user))
    assert flag["denied"] == 1


@pytest.mark.parametrize("user", [NONE, API_KEY_NONE, None])
def test_on_denies_with_policy_denied(flag, user):
    flag["on"] = True
    with pytest.raises(QueryHTTPException) as exc:
        gate.require_lake_read(_request(user))
    assert exc.value.status_code == 403
    assert exc.value.error_code == "POLICY_DENIED"
    assert "query access required" in exc.value.detail.lower()
    assert flag["denied"] == 0


def test_flag_key_is_the_documented_one():
    assert gate.FLAG_KEY == "query_engine_gbac_enforced"
    assert core_gate._flag._key == "query_engine_gbac_enforced"


def _client(user, monkeypatch):
    monkeypatch.setattr(query_routes, "get_catalog", lambda: MagicMock())
    app = FastAPI()
    app.include_router(query_routes.router)
    app.add_exception_handler(QueryHTTPException, query_exception_handler)

    @app.middleware("http")
    async def _set_user(request: Request, call_next):
        request.state.user = user
        return await call_next(request)

    return TestClient(app)


ROUTES = [
    ("post", "/query/sql", {"sql": "SELECT 1"}),
    ("post", "/query/sql/paginated", {"sql": "SELECT 1"}),
    ("post", "/query/sql/column-stats", {"sql": "SELECT 1", "column": "a"}),
    ("post", "/query/explain", {"sql": "SELECT 1"}),
    ("post", "/query", {"table_identifier": "a.b.c"}),
    ("get", "/query/a.b/c/count", None),
    ("get", "/query/a.b/c", None),
]


@pytest.mark.parametrize("method, path, body", ROUTES)
def test_every_lake_read_route_is_gated_when_enforced(flag, monkeypatch, method, path, body):
    flag["on"] = True
    client = _client(NONE, monkeypatch)
    resp = getattr(client, method)(path, **({"json": body} if body is not None else {}))
    assert resp.status_code == 403
    assert resp.json()["error_code"] == "POLICY_DENIED"


@pytest.mark.parametrize("method, path, body", ROUTES)
def test_routes_audit_without_blocking_when_off(flag, monkeypatch, method, path, body):
    client = _client(NONE, monkeypatch)
    resp = getattr(client, method)(path, **({"json": body} if body is not None else {}))
    assert resp.status_code != 403 or resp.json().get("error_code") != "POLICY_DENIED" or "query access" not in resp.json()["detail"].lower()
    assert flag["denied"] == 1


def test_worker_app_serves_the_gated_router():
    from api.query_worker import app

    assert "/query/sql" in app.openapi()["paths"]
    assert query_routes.require_lake_read is gate.require_lake_read
