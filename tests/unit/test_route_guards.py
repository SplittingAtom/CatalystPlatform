"""CAT-371: every route of the API has a permission guard or a stated reason not to.

Walks the real app, so a new route fails here until it declares a guard or is
added to EXCEPTIONS with the reason. Handlers never run: requests go only to
routes whose guard was found first, and only while it refuses.
"""

import re
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient

from api.main import app
from api.middleware import permissions
from api.middleware.auth import create_module_anonymous_user
from core import route_permission_rollout as rollout
from models.auth import AccessLevel, CurrentUser, PermissionMatrix

R, C = AccessLevel.READER, AccessLevel.CONTRIBUTOR

EXCEPTIONS = {
    "public: health, build and status only": """
        GET /health
        GET /health/simple
        GET /health/build
        GET /info
        GET /metrics
        GET /auth/supabase/health
        GET /gists/health
        GET /views/health
        GET /reactors/health
        GET /api/fusion/health
        GET /event-hub/health
        GET /query-history/health
        GET /infrastructure/status
        GET /terminal/status
        GET /v1/config
    """,
    "signing in: the caller has no session yet, or presents the credential in the request": """
        GET /auth/status
        POST /auth/login
        POST /auth/refresh
        POST /auth/webhook/password-changed
        POST /auth/introspect
        POST /ingest/events/s3
        GET /auth/sso/providers
        GET /auth/sso/start/{slug}
        GET /auth/sso/callback/{slug}
        POST /auth/sso/exchange
        GET /auth/sso/link-intent
        DELETE /auth/sso/link-intent
        GET /.well-known/oauth-authorization-server
        GET /oauth/authorize
        POST /oauth/token
        POST /oauth/revoke
        POST /oauth/register
        POST /v1/oauth/tokens
    """,
    "the caller's own account, keys, history and connections": """
        GET /auth/user
        GET /auth/me
        GET /auth/permissions
        POST /auth/sync
        POST /auth/logout
        POST /auth/change-password
        GET /auth/sso/me/identities
        DELETE /auth/sso/me/identities/{provider_id}
        GET /oauth/consent/{request_id}
        POST /oauth/consent/{request_id}
        GET /oauth/connections
        DELETE /oauth/connections/{grant_id}
        GET /api-keys
        POST /api-keys
        GET /api-keys/{key_id}
        POST /api-keys/{key_id}/rotate
        DELETE /api-keys/{key_id}
        GET /query-history
        POST /query-history
        DELETE /query-history
        POST /query-history/bulk
        GET /query-history/analytics
        GET /query-history/export
        GET /query-history/{entry_id}
        DELETE /query-history/{entry_id}
    """,
    "lake read gate, called in the handler (core/lake_read_gate.py)": """
        POST /query
        POST /query/sql
        POST /query/sql/paginated
        POST /query/sql/column-stats
        POST /query/explain
        POST /query/ctas
        GET /query/{namespace:path}/{table_name}
        GET /query/{namespace:path}/{table_name}/count
        GET /export/arrow
        GET /data/{catalog_name}/{namespace_name}/{table_name}
        POST /data/{catalog_name}/{namespace_name}/{table_name}
        GET /data/{catalog_name}/{namespace_name}/{table_name}/stats
    """,
    "the handler checks the caller or the reactor's own token": """
        POST /reactors/register
        POST /reactors/callback/progress
        POST /reactors/callback/complete
        POST /reactors/{reactor_id}/heartbeat
        DELETE /reactors/{reactor_id}
        POST /event-hub/publish
        GET /event-hub/streams/{stream_name}/events
        GET /event-hub/subscriptions
        POST /event-hub/subscriptions
        DELETE /event-hub/subscriptions/{subscription_id}
        POST /event-hub/subscriptions/{subscription_id}/test
        POST /event-hub/filter-trial
        POST /event-hub/streams/{stream_name}/groups/{group}/read
        POST /event-hub/streams/{stream_name}/groups/{group}/ack
        GET /event-hub/streams/{stream_name}/groups/{group}/status
        GET /event-hub/streams/{stream_name}/groups/{group}/dead-letter
        POST /event-hub/streams/{stream_name}/groups/{group}/dead-letter/ack
        GET /event-hub/sse
        GET /terminal/config/files
        PUT /terminal/config/files
        POST /terminal/rebuild
        GET /terminal/rebuild/{build_id}
        WS /terminal/ws
    """,
    "any signed-in caller: stream names, lengths and retention, never events": """
        GET /event-hub/streams
    """,
    "any signed-in caller: documentation with made-up samples, never events": """
        GET /event-hub/catalog
    """,
    "forwarded with the caller's credential to the compute service, which checks it": """
        WS /workspaces/{workspace_id}/ws/terminal
        GET /workspaces
        POST /workspaces
        GET /workspaces/{path:path}
        POST /workspaces/{path:path}
        PUT /workspaces/{path:path}
        PATCH /workspaces/{path:path}
        DELETE /workspaces/{path:path}
        GET /compute/{path:path}
        POST /compute/{path:path}
        PUT /compute/{path:path}
        PATCH /compute/{path:path}
        DELETE /compute/{path:path}
        GET /agents/{path:path}
        POST /agents/{path:path}
    """,
}


def _routes(routes=None):
    for route in app.routes if routes is None else routes:
        if isinstance(route, (APIRoute, APIWebSocketRoute)):
            yield route
        elif getattr(route, "original_router", None) is not None:
            yield from _routes(route.original_router.routes)


def _calls(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


def _is_guard(call) -> bool:
    return hasattr(call, "guard_module") or bool(
        re.search(r"\b(require_|iceberg_permission)", getattr(call, "__qualname__", ""))
    )


def _is_log_first(call) -> bool:
    return getattr(call, "guard_log_first", False) or call is permissions.require_super_admin_log_first


ROUTES = [(m, r) for r in _routes() for m in sorted(getattr(r, "methods", None) or {"WS"})]
LOG_FIRST = {(m, r.path): next(c for c in _calls(r.dependant) if _is_log_first(c)) for m, r in ROUTES if any(map(_is_log_first, _calls(r.dependant)))}


def test_every_route_has_a_guard_or_a_reason():
    excepted = [tuple(line.split()) for block in EXCEPTIONS.values() for line in block.strip().splitlines()]
    unguarded = {(m, r.path) for m, r in ROUTES if not any(map(_is_guard, _calls(r.dependant)))}
    assert len(excepted) == len(set(excepted))
    assert unguarded == set(excepted)


@pytest.mark.parametrize("path", ["/storage", "/storage/breakdown"])
def test_storage_sizes_need_a_signed_in_caller(monkeypatch, path):
    """The middleware used to list both as public."""
    from api.middleware import auth

    monkeypatch.setattr(permissions, "is_auth_enabled", lambda: True)
    assert not auth.is_public_endpoint(path)
    bare = FastAPI()
    bare.router.routes.extend(app.router.routes)
    assert TestClient(bare).get(path).status_code == 401


def _needs(method, path):
    guard = LOG_FIRST[(method, path)]
    if guard is permissions.require_super_admin_log_first:
        return "super admin"
    return guard.guard_module, guard.guard_level


CATALOG_STORAGE = {"/storage/status", "/storage/buckets", "/storage/buckets/{bucket_id}", "/storage/resolve", "/storage/tier/{tier}"}
PREVIEWS = {"/ingest/preview", "/ingest/bulk/preview", "/ingest/api/preview"}


def _expected(method, path):
    level = R if method == "GET" else C
    group = path.split("/")[1]
    if group in ("tables", "namespaces", "catalog", "maintenance", "data"):
        return "catalog", level
    if group == "ingest":
        return "ingestion", R if path in PREVIEWS else level
    if group == "storage":
        return "catalog" if method == "GET" and path in CATALOG_STORAGE else "configurations", level
    if group == "databases" and path != "/databases/status":
        return "super admin"
    return {"audit": "logs"}.get(group, "configurations"), level


def test_the_new_guards_ask_for_the_documented_access():
    assert len(LOG_FIRST) > 100
    assert {k: _needs(*k) for k in LOG_FIRST} == {k: _expected(*k) for k in LOG_FIRST}


def _user(grants=None, **kw) -> CurrentUser:
    return CurrentUser(
        id=UUID("11111111-1111-1111-1111-111111111111"),
        supabase_id=None,
        email="test@example.com",
        display_name="Test",
        role=None,
        groups=[],
        is_super_admin=kw.get("super_admin", False),
        effective_permissions=PermissionMatrix(grants or {}),
        is_service_account=kw.get("service", False),
    )


@pytest.fixture
def as_user(monkeypatch):
    """Sign requests in as a given user, with no database behind the guards."""
    who = SimpleNamespace(user=_user())
    monkeypatch.setattr(permissions, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(permissions, "get_current_user", lambda request: who.user)
    monkeypatch.setattr(permissions, "_log_permission_denied", MagicMock())
    monkeypatch.setattr(permissions, "_warn_if_unregistered", lambda module: None)
    return who


def test_a_caller_with_no_permissions_is_refused_on_every_new_guard(as_user, monkeypatch):
    monkeypatch.setenv(rollout.PIN_ENV, "enforce")
    bare = FastAPI()  # the app's routes without its middleware
    bare.router.routes.extend(app.router.routes)
    client = TestClient(bare)
    got = {k: client.request(k[0], re.sub(r"\{[^}]+\}", "1", k[1])).status_code for k in LOG_FIRST}
    assert {k: s for k, s in got.items() if s != 403} == {}


@pytest.fixture
def toy(as_user):
    """One route per kind of guard, with a handler that is safe to run."""
    toy_app = FastAPI()
    for path, dep in {
        "/read": permissions.require_access("catalog", R, log_first=True),
        "/write": permissions.require_access("catalog", C, log_first=True),
        "/admin/{item}": permissions.require_super_admin_log_first,
        "/plain": permissions.require_access("catalog", R),
    }.items():
        toy_app.get(path, dependencies=[Depends(dep)])(lambda: "ok")
    client = TestClient(toy_app)
    return lambda path: client.get(path).status_code


def test_log_only_lets_through_and_names_the_caller(toy, as_user, monkeypatch, caplog):
    monkeypatch.setenv(rollout.PIN_ENV, "audit")
    as_user.user = _user(service=True)
    assert [toy("/read"), toy("/write"), toy("/admin/secret-name"), toy("/plain")] == [200, 200, 200, 403]
    lines = [r.getMessage() for r in caplog.records if "would be denied" in r.getMessage()]
    assert [line.split("needs=")[1] for line in lines] == [
        "catalog:reader route=GET /read",
        "catalog:contributor route=GET /write",
        "platform:super_admin route=GET /admin/{item}",
    ]
    assert all("kind=service_account" in line and "1111" in line and "@" not in line for line in lines)


def test_a_caller_with_the_grant_is_never_logged(toy, as_user, monkeypatch, caplog):
    monkeypatch.setenv(rollout.PIN_ENV, "audit")
    as_user.user = _user({"catalog": C}, super_admin=True)
    assert [toy("/read"), toy("/write"), toy("/admin/1")] == [200, 200, 200]
    assert "would be denied" not in caplog.text


def test_an_anonymous_caller_only_ever_reads(toy, as_user, monkeypatch):
    monkeypatch.setenv(rollout.PIN_ENV, "audit")
    as_user.user = create_module_anonymous_user("catalog")
    assert [toy("/read"), toy("/write"), toy("/admin/1")] == [200, 403, 403]


@pytest.mark.parametrize("pin,flag,expected", [
    ("audit", True, False), ("enforce", False, True), ("adit", False, True),
    ("", True, True), ("", False, False), ("", None, True),
])
def test_mode(monkeypatch, pin, flag, expected):
    monkeypatch.setenv(rollout.PIN_ENV, pin)
    monkeypatch.setattr(rollout, "_flag", SimpleNamespace(state=lambda: flag))
    assert rollout.enforced() is expected


def test_a_signed_out_caller_is_not_let_through(toy, monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setenv(rollout.PIN_ENV, "audit")
    monkeypatch.setattr(permissions, "get_current_user", MagicMock(side_effect=HTTPException(401)))
    assert [toy("/read"), toy("/admin/1")] == [401, 401]
