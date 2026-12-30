"""Token exchange and the internal token (CAT-358), on a real Postgres.

The real AuthMiddleware (the one the API and compute both mount), the real
/oauth/token and /auth/introspect routes, the real /query/sql route up to the
point where a query would run, and the real repositories. Service account keys
and session tokens are resolved by small fakes, as in tests/unit/test_auth_introspect.py.

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
import api.routes.auth_introspect as introspect_routes
import api.routes.query as query_routes
import api.services.introspection as introspection_service
import api.services.oauth_principal as oauth_principal
from api.middleware.rate_limit import SlidingWindowRateLimiter
from api.routes import oauth
from api.routes import oauth_common as common
from core.oauth import tokens
from core.oauth.pending import PendingStore
from core.oauth.repository import OAuthRepository
from core.oauth.server import GRANT_TOKEN_EXCHANGE, TOKEN_TYPE_ACCESS, AuthorizationServer
from core.oauth.settings import Deployment, OAuthSettings
from core.sso.one_time import MemoryKeyValue
from models.auth import CurrentUser, PermissionMatrix
from tests.integration.oauth_support import DB, Clock, _connect, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

CATALYST = "https://api.example.test/mcp"
FOUNDRY = "https://mcp.foundry.example.test/mcp"
REDIRECT = "https://client.example.test/callback"
CATALYST_KEY = "sk_live_" + "c" * 40      # the Catalyst MCP server's own service credential
FOUNDRY_KEY = "sk_live_" + "f" * 40       # the Foundry MCP server's
OTHER_KEY = "sk_live_" + "o" * 40         # an ordinary service account, not an MCP server
PERSONAL_KEY = "pk_live_" + "p" * 40
MODULES = {"catalog": ("read", "write", "manage"), "query": ("read", "write"),
           "user_management": ("read", "write", "manage")}
PERSON = {"catalog": "admin", "query": "admin", "user_management": "admin"}


@pytest.fixture(scope="module")
def database():
    with fresh_database("oauth_x") as url:
        yield url


@pytest.fixture
def sql(database):
    conn = _connect(database)
    yield conn.cursor()
    conn.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def accounts(sql):
    """Three service accounts; two of them are registered as MCP servers."""
    ids = {}
    for key in (CATALYST_KEY, FOUNDRY_KEY, OTHER_KEY):
        sql.execute("INSERT INTO public.service_accounts (name, key_prefix, key_hash) VALUES (%s, %s, 'x') "
                    "RETURNING id", (f"sa-{uuid4().hex[:10]}", f"sk_live_{uuid4().hex[:6]}"))
        ids[key] = str(sql.fetchone()[0])
    return ids


@pytest.fixture
def repo(database, clock, accounts, monkeypatch):
    monkeypatch.setattr("core.oauth.repository_base.record_audit_event", lambda *a, **k: None)
    repository = OAuthRepository(database, clock=clock, use_pool=False)
    repository.save_resource(slug="catalyst-mcp", resource=CATALYST, display_name="Catalyst",
                             service_account_id=accounts[CATALYST_KEY])
    repository.save_resource(slug="foundry-mcp", resource=FOUNDRY, display_name="Foundry",
                             service_account_id=accounts[FOUNDRY_KEY])
    return repository


@pytest.fixture
def switches():
    return {"settings": OAuthSettings(enabled=True, dynamic_registration=False)}


@pytest.fixture
def http(database, repo, clock, accounts, switches, monkeypatch):
    from core.user_api_keys_repository import UserApiKeysRepository

    monkeypatch.setattr(oauth_principal, "_oauth_repository", lambda: repo)
    monkeypatch.setattr(oauth_principal, "_sign_in_allowed", lambda kind: switches["settings"].allows(kind))
    monkeypatch.setattr(oauth_principal, "_restricted_user", lambda user_id: UserApiKeysRepository(
        database, use_pool=False).restricted_user_context(user_id))
    monkeypatch.setattr(introspection_service, "_registered_module_actions", lambda: MODULES)
    monkeypatch.setattr(introspect_routes, "_introspect_rate_limiter", SlidingWindowRateLimiter(
        requests_per_minute=10000, requests_per_hour=100000))
    server = AuthorizationServer(
        repository=repo, settings=lambda: switches["settings"],
        deployment=Deployment(issuer="https://api.example.test", ui_base_url="https://ui.example.test",
                              allowed_hosts=(), test_insecure_origins=()),
        pending=lambda: PendingStore(MemoryKeyValue()), clock=clock)
    monkeypatch.setattr(common, "get_server", lambda: server)
    limiters = {}
    monkeypatch.setattr(common, "_limiter", lambda n: limiters.setdefault(n, SlidingWindowRateLimiter(
        requests_per_minute=10000, requests_per_hour=100000)))

    def service_account(key):
        return CurrentUser(id=accounts[key], email="svc@service-account.local", is_super_admin=False,
                           is_service_account=True, effective_permissions=PermissionMatrix({"catalog": "admin"}))

    key_owner = CurrentUser(id=uuid4(), email="pk@example.test", is_super_admin=False,
                            effective_permissions=PermissionMatrix({"catalog": "admin"}))

    class AuthRepo:
        def validate_api_key(self, key):
            return service_account(key) if key in accounts else None

    class PersonalKeys:
        def validate_personal_key(self, key):
            return key_owner if key == PERSONAL_KEY else None

    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(authmod, "is_dev_super_admin_bypass", lambda: False)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: AuthRepo())
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_user_api_keys_repository", lambda self: PersonalKeys())

    async def no_mode(self, module):
        return None

    monkeypatch.setattr(authmod.AuthMiddleware, "_get_module_auth_mode", no_mode)
    authmod.reset_auth_enabled_cache()

    app = FastAPI()
    app.add_middleware(authmod.AuthMiddleware)
    app.include_router(oauth.router)
    app.include_router(introspect_routes.router)
    app.include_router(query_routes.router)

    def who(request: Request) -> dict:
        user = request.state.user
        return {"sub": str(user.id), "super": user.is_super_admin, "service": user.is_service_account,
                "permissions": {m: l.value for m, l in user.effective_permissions.root.items()},
                "via": getattr(request.state, "authenticated_via", None),
                "read_only": getattr(request.state, "oauth_read_only", None)}

    # Stand-ins for ordinary endpoints of the API and of compute (same middleware).
    for method, path in (("GET", "/catalog/things"), ("POST", "/catalog/things"), ("PUT", "/catalog/things"),
                         ("PATCH", "/catalog/things"), ("DELETE", "/catalog/things"), ("GET", "/runtimes"),
                         ("POST", "/runtimes"), ("GET", "/api-keys"), ("POST", "/api-keys"),
                         ("POST", "/me/ssh-keys"), ("GET", "/auth/me"), ("POST", "/auth/change-password"),
                         ("POST", "/service-accounts"), ("GET", "/users"), ("GET", "/oauth/consent/x")):
        app.add_api_route(path, who, methods=[method])
    with TestClient(app) as client:
        yield client
    authmod.reset_auth_enabled_cache()


@pytest.fixture
def person(sql):
    def make(permissions=PERSON, *, super_admin=False) -> str:
        sql.execute("INSERT INTO public.roles (name) VALUES (%s) RETURNING id", (f"role-{uuid4().hex[:10]}",))
        role_id = sql.fetchone()[0]
        for module, access in permissions.items():
            sql.execute("INSERT INTO public.role_permissions (role_id, module, access) VALUES (%s, %s, %s)",
                        (role_id, module, access))
        sql.execute("INSERT INTO public.users (email, display_name, supabase_id, role_id, is_super_admin) "
                    "VALUES (%s, 'Ada', %s, %s, %s) RETURNING id",
                    (f"ada-{uuid4().hex[:10]}@example.test", str(uuid4()), role_id, super_admin))
        return str(sql.fetchone()[0])
    return make


@pytest.fixture
def connect(repo, person):
    def make(scope=("read", "write"), resource=CATALYST, user_id=None, **person_kwargs) -> dict:
        user_id = user_id or person(**person_kwargs)
        client, _ = repo.save_metadata_client(
            client_id=f"https://client-{uuid4().hex[:8]}.example.test/client.json", client_name="Example",
            client_uri=None, redirect_uris=[REDIRECT], metadata={}, expires_at=repo._now() + timedelta(hours=1))
        grant = repo.record_consent(user_id=user_id, oauth_client_id=client.id, resource=resource, scope=scope,
                                    lifetime_seconds=90 * 86400)
        code = repo.create_authorization_code(grant_id=grant.id, redirect_uri=REDIRECT, scope=scope,
                                              code_challenge="c" * 43)
        redeemed = repo.redeem_authorization_code(code)
        issued = repo.issue_tokens(grant_id=grant.id, family_id=redeemed.code.family_id, scope=scope,
                                   access_ttl_seconds=3600, refresh_ttl_seconds=30 * 86400)
        return {"client": client, "grant": grant, "access": issued.access_token, "refresh": issued.refresh_token,
                "user_id": user_id, "code": code}
    return make


def exchange(http, subject: str, key=CATALYST_KEY, *, key_header="X-API-Key", **overrides):
    form = {"grant_type": GRANT_TOKEN_EXCHANGE, "subject_token": subject, "subject_token_type": TOKEN_TYPE_ACCESS}
    form.update(overrides)
    headers = {}
    if key is not None:
        headers = {"X-API-Key": key} if key_header == "X-API-Key" else {"Authorization": f"Bearer {key}"}
    return http.post("/oauth/token", data={k: v for k, v in form.items() if v is not None}, headers=headers)


def internal(http, app: dict, key=CATALYST_KEY) -> str:
    response = exchange(http, app["access"], key)
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def oauth_error(response, error: str, status: int = 400) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"] == error and set(response.json()) == {"error", "error_description"}
    assert response.headers["cache-control"] == "no-store"


# -- ac-1: who may exchange, and for which token ---------------------------------------

def test_the_mcp_server_exchanges_a_token_issued_for_it(http, connect, repo):
    app = connect(scope=("read",))
    response = exchange(http, app["access"])
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"access_token", "issued_token_type", "token_type", "expires_in", "scope"}
    assert body["issued_token_type"] == TOKEN_TYPE_ACCESS and body["token_type"] == "Bearer"
    assert body["scope"] == "read" and "refresh_token" not in body
    assert tokens.is_kind(body["access_token"], tokens.INTERNAL) and body["access_token"] != app["access"]
    info = repo.resolve_token(body["access_token"], tokens.INTERNAL)
    assert (info.user_id, info.resource, info.scope, info.client_id) == (
        app["user_id"], CATALYST, ("read",), app["client"].client_id)
    # The key may also travel as a bearer, as MCP servers send it elsewhere.
    assert exchange(http, app["access"], key_header="Authorization").status_code == 200


def test_only_the_server_a_token_was_issued_for_may_exchange_it(http, connect, sql):
    for_catalyst, for_foundry = connect(), connect(resource=FOUNDRY)
    oauth_error(exchange(http, for_catalyst["access"], FOUNDRY_KEY), "invalid_target")
    oauth_error(exchange(http, for_foundry["access"], CATALYST_KEY), "invalid_target")
    assert exchange(http, for_foundry["access"], FOUNDRY_KEY).status_code == 200
    sql.execute("SELECT details->>'reason', details->>'grant_id' FROM public.auth_audit_log "
                "WHERE event_type = 'oauth_request_refused' ORDER BY id DESC LIMIT 1")
    assert sql.fetchone() == ("exchange_wrong_server", for_foundry["grant"].id)


@pytest.mark.parametrize("key,status,error", [
    (None, 401, "invalid_client"),                       # no credential at all
    ("sk_live_" + "z" * 40, 401, "invalid_client"),      # an unknown key
    (PERSONAL_KEY, 401, "invalid_client"),               # a person's key is not a server
    (OTHER_KEY, 400, "invalid_target"),                  # a real service account that is no MCP server
])
def test_callers_that_are_not_the_registered_mcp_server_are_refused(http, connect, key, status, error):
    app = connect()
    oauth_error(exchange(http, app["access"], key), error, status)


def test_a_sign_in_token_cannot_authenticate_its_own_exchange(http, connect):
    app = connect()
    oauth_error(exchange(http, app["access"], app["access"], key_header="Authorization"), "invalid_client", 401)
    oauth_error(exchange(http, app["access"], app["access"]), "invalid_client", 401)


def test_a_resource_without_a_service_account_cannot_be_exchanged_for(http, connect, repo, accounts):
    repo.save_resource(slug="foundry-mcp", resource=FOUNDRY, display_name="Foundry", service_account_id=None)
    oauth_error(exchange(http, connect(resource=FOUNDRY)["access"], FOUNDRY_KEY), "invalid_target")


@pytest.mark.parametrize("subject", [
    lambda app: tokens.generate(tokens.ACCESS), lambda app: app["refresh"], lambda app: app["code"],
    lambda app: "eyJhbGciOiJIUzI1NiJ9.e30.x", lambda app: PERSONAL_KEY, lambda app: CATALYST_KEY,
])
def test_only_a_live_sign_in_access_token_can_be_exchanged(http, connect, subject):
    oauth_error(exchange(http, subject(connect())), "invalid_grant")


def test_an_internal_token_cannot_be_exchanged_again(http, connect):
    app = connect()
    oauth_error(exchange(http, internal(http, app)), "invalid_grant")


@pytest.mark.parametrize("overrides", [
    {"subject_token": None}, {"subject_token_type": None},
    {"subject_token_type": "urn:ietf:params:oauth:token-type:refresh_token"},
    {"subject_token_type": "urn:ietf:params:oauth:token-type:jwt"},
    {"requested_token_type": "urn:ietf:params:oauth:token-type:refresh_token"},
    {"scope": "read write"},                      # the scope cannot be chosen, let alone widened
    {"actor_token": "x", "actor_token_type": TOKEN_TYPE_ACCESS},
])
def test_malformed_exchange_requests(http, connect, overrides):
    oauth_error(exchange(http, connect(scope=("read",))["access"], **overrides), "invalid_request")


def test_exchange_is_not_advertised_and_refuses_while_sign_in_is_off(http, connect, switches):
    assert GRANT_TOKEN_EXCHANGE not in http.get("/.well-known/oauth-authorization-server").json()[
        "grant_types_supported"]
    app = connect()
    token = internal(http, app)
    switches["settings"] = OAuthSettings(enabled=False, dynamic_registration=False, web_enabled=True)
    oauth_error(exchange(http, app["access"]), "temporarily_unavailable", 503)
    assert http.get("/catalog/things", headers=bearer(token)).status_code == 401   # and existing ones stop


# -- ac-2: lifetime, person, scope, and the parent ------------------------------------------

def test_internal_token_lives_five_minutes(http, connect, clock):
    app = connect()
    response = exchange(http, app["access"])
    assert response.json()["expires_in"] == 300
    token = response.json()["access_token"]
    assert http.get("/catalog/things", headers=bearer(token)).status_code == 200
    clock.advance(299)
    assert http.get("/catalog/things", headers=bearer(token)).status_code == 200
    clock.advance(2)
    assert http.get("/catalog/things", headers=bearer(token)).status_code == 401


def test_internal_token_never_outlives_its_parent(http, connect, clock):
    app = connect()
    clock.advance(3600 - 90)
    response = exchange(http, app["access"])
    assert response.json()["expires_in"] == 90
    clock.advance(91)
    assert http.get("/catalog/things", headers=bearer(response.json()["access_token"])).status_code == 401
    oauth_error(exchange(http, app["access"]), "invalid_grant")


def test_it_names_the_person_and_carries_the_scope(http, connect):
    app = connect(scope=("read", "write"))
    seen = http.get("/catalog/things", headers=bearer(internal(http, app))).json()
    assert seen == {"sub": app["user_id"], "super": False, "service": False, "via": "mcp_internal",
                    "read_only": False, "permissions": {"catalog": "admin", "query": "admin"}}
    read = connect(scope=("read",))
    seen = http.get("/catalog/things", headers=bearer(internal(http, read))).json()
    assert seen["read_only"] is True and seen["permissions"] == {"catalog": "reader", "query": "reader"}


def test_a_super_admins_internal_token_is_not_super_admin(http, connect):
    seen = http.get("/catalog/things", headers=bearer(internal(http, connect(super_admin=True)))).json()
    assert seen["super"] is False and "user_management" not in seen["permissions"]


@pytest.mark.parametrize("ending", ["parent_revoked", "grant_revoked", "client_blocked", "person_deactivated",
                                    "refresh_reuse", "resource_disabled"])
def test_internal_token_is_refused_once_its_parent_is_gone(http, connect, repo, sql, ending):
    app = connect()
    token = internal(http, app)
    assert http.get("/catalog/things", headers=bearer(token)).status_code == 200
    if ending == "parent_revoked":
        http.post("/oauth/revoke", data={"token": app["access"]})
    elif ending == "grant_revoked":
        repo.revoke_grant(app["grant"].id, reason="user")
    elif ending == "client_blocked":
        repo.set_client_blocked(app["client"].id, True)
    elif ending == "person_deactivated":
        sql.execute("UPDATE public.users SET is_active = FALSE WHERE id = %s", (app["user_id"],))
    elif ending == "refresh_reuse":
        for _ in range(2):
            repo.rotate_refresh_token(app["refresh"], client_id=app["client"].client_id,
                                      access_ttl_seconds=3600, refresh_ttl_seconds=86400)
    elif ending == "resource_disabled":
        repo.save_resource(slug="catalyst-mcp", resource=CATALYST, display_name="Catalyst", enabled=False,
                           service_account_id=repo.get_resource(CATALYST).service_account_id)
    refused = http.get("/catalog/things", headers=bearer(token))     # the very next request
    assert refused.status_code == 401 and refused.json() == {"detail": "Invalid or expired token"}
    assert http.post("/auth/introspect", headers=bearer(token)).json() == {"active": False}


def test_flight_can_validate_an_internal_token_by_introspection(http, connect):
    """Flight introspects what it is given, with no ``resource``."""
    app = connect(scope=("read",))
    token = internal(http, app)
    body = http.post("/auth/introspect", headers=bearer(token)).json()
    assert body["active"] is True and body["ver"] == "1" and body["token_type"] == "mcp_internal"
    assert body["sub"] == app["user_id"] and body["is_super_admin"] is False
    assert body["permissions"] == {"catalog": "reader", "query": "reader"} and body["oauth_scope"] == "read"
    assert body["aud"] == CATALYST and body["client_id"] == app["client"].client_id
    assert 0 < body["exp"]
    assert http.post("/auth/introspect", json={"token": tokens.generate(tokens.INTERNAL)}).json() == {
        "active": False}


# -- ac-3: a sign-in token presented directly ------------------------------------------------

@pytest.mark.parametrize("path", ["/catalog/things", "/runtimes", "/query/sql", "/auth/me"])
def test_a_sign_in_token_sent_directly_to_the_api_or_compute_is_refused(http, connect, path):
    app = connect()
    for headers in (bearer(app["access"]), {"X-API-Key": app["access"]}, bearer(app["refresh"]),
                    bearer(app["code"])):
        response = http.request("POST" if path == "/query/sql" else "GET", path, headers=headers,
                                json={"sql": "SELECT 1"} if path == "/query/sql" else None)
        assert response.status_code == 401 and response.json() == {"detail": "Invalid or expired token"}


def test_a_sign_in_token_in_a_cookie_or_query_string_is_refused(http, connect):
    app = connect()
    token = internal(http, app)
    for value in (app["access"], token):   # not even the internal token works outside a header
        assert http.get("/catalog/things", cookies={"sb-access-token": value}).status_code == 401
        assert http.get("/catalog/things", params={"token": value}).status_code == 401
    http.cookies.clear()


def test_flight_sees_a_sign_in_token_as_inactive(http, connect):
    """Flight validates by introspection and sends no ``resource`` (see
    rust-flight/src/flight/introspection.rs); an inactive answer is a refusal."""
    app = connect()
    for request in (lambda: http.post("/auth/introspect", headers=bearer(app["access"])),
                    lambda: http.post("/auth/introspect", headers={"X-API-Key": app["access"]}),
                    lambda: http.post("/auth/introspect", json={"token": app["access"]})):
        assert request().json() == {"active": False}


# -- ac-4: scope is enforced -------------------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("POST", "/catalog/things"), ("PUT", "/catalog/things"), ("PATCH", "/catalog/things"),
    ("DELETE", "/catalog/things"), ("POST", "/runtimes"),
])
def test_a_read_token_is_refused_on_changing_endpoints(http, connect, method, path):
    read, write = internal(http, connect(scope=("read",))), internal(http, connect(scope=("read", "write")))
    refused = http.request(method, path, headers=bearer(read))
    assert refused.status_code == 403
    assert refused.headers["www-authenticate"].startswith('Bearer error="insufficient_scope"')
    assert 'scope="write"' in refused.headers["www-authenticate"]
    assert refused.headers["x-catalyst-error"] == "insufficient_scope"
    allowed = http.request(method, path, headers=bearer(write))
    assert allowed.status_code == 200 and allowed.json()["read_only"] is False


def test_a_read_token_reads(http, connect):
    read = internal(http, connect(scope=("read",)))
    assert http.get("/catalog/things", headers=bearer(read)).status_code == 200
    assert http.get("/runtimes", headers=bearer(read)).status_code == 200
    assert http.head("/catalog/things", headers=bearer(read)).status_code in (200, 405)


def test_a_read_token_may_query_but_only_select(http, connect, monkeypatch):
    seen = []

    async def stop_before_running(body):
        seen.append(body.read_only)
        raise HTTPException(status_code=418, detail="would run")

    monkeypatch.setattr(query_routes, "_route_query", stop_before_running)
    monkeypatch.setattr(query_routes, "_check_query_rate_limit", lambda request: None)
    read, write = internal(http, connect(scope=("read",))), internal(http, connect())

    select = http.post("/query/sql", headers=bearer(read), json={"sql": "SELECT 1"})
    assert select.status_code == 418 and seen == [True]          # reached the engine, forced read-only
    for statement in ("INSERT INTO a.b.c VALUES (1)", "DELETE FROM a.b.c", "CREATE TABLE a.b.c AS SELECT 1",
                      "SELECT 1; DELETE FROM a.b.c", "UPDATE a.b.c SET x = 1"):
        refused = http.post("/query/sql", headers=bearer(read), json={"sql": statement, "read_only": False})
        assert refused.status_code in (400, 403), statement
    assert seen == [True]                                         # nothing else got as far as running
    http.post("/query/sql", headers=bearer(write), json={"sql": "SELECT 1"})
    assert seen == [True, False]                                  # a write token is not forced

    # The real persistent-write endpoint: closed to a read token by the
    # middleware, reached by a write token (422: this test sends it no body).
    ctas = http.post("/query/ctas", headers=bearer(read))
    assert ctas.status_code == 403 and ctas.headers["x-catalyst-error"] == "insufficient_scope"
    assert http.post("/query/ctas", headers=bearer(write)).status_code == 422


@pytest.mark.parametrize("method,path", [
    ("POST", "/api-keys"), ("GET", "/api-keys"), ("POST", "/me/ssh-keys"), ("POST", "/auth/change-password"),
    ("GET", "/auth/me"), ("POST", "/service-accounts"), ("GET", "/users"), ("GET", "/oauth/consent/x"),
])
def test_no_internal_token_can_manage_accounts_or_credentials(http, connect, method, path):
    """Otherwise a connection could mint a key that outlives its own consent."""
    for scope in (("read",), ("read", "write")):
        response = http.request(method, path, headers=bearer(internal(http, connect(scope=scope))))
        assert response.status_code == 403
        assert response.headers["x-catalyst-error"] == "credential_management_not_allowed"


def test_keys_and_their_paths_are_untouched(http):
    for key in (CATALYST_KEY, PERSONAL_KEY):
        seen = http.post("/catalog/things", headers={"X-API-Key": key})
        assert seen.status_code == 200 and seen.json()["via"] == "api_key" and seen.json()["read_only"] is None
    assert http.post("/api-keys", headers={"X-API-Key": PERSONAL_KEY}).status_code == 200
    assert http.get("/catalog/things").status_code == 401
    assert http.get("/catalog/things", headers=bearer("eyJhbGciOiJIUzI1NiJ9.e30.x")).status_code == 401


def test_no_token_reaches_a_log_line_or_an_error_body(http, connect, repo, sql, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    app = connect(scope=("read",))
    token = internal(http, app)
    bodies = [exchange(http, app["access"], FOUNDRY_KEY).text, exchange(http, app["refresh"]).text,
              http.post("/catalog/things", headers=bearer(token)).text,
              http.get("/catalog/things", headers=bearer(app["access"])).text]
    monkeypatch.setattr(oauth_principal, "_oauth_repository", lambda: (_ for _ in ()).throw(
        RuntimeError(f"cannot look up {token}")))
    failed = http.get("/catalog/things", headers=bearer(token))
    assert failed.status_code == 401                                # fails closed
    bodies.append(failed.text)
    server = [r for r in caplog.records if not r.name.startswith("httpx")]
    assert any("Internal token resolution failed closed" in r.getMessage() for r in server)
    logged = "\n".join(r.getMessage() + repr(r.args) for r in server)
    sql.execute("SELECT coalesce(string_agg(row_to_json(a)::text, ' '), '') FROM public.auth_audit_log a")
    audit = sql.fetchone()[0]
    for secret in (token, app["access"], app["refresh"], CATALYST_KEY, FOUNDRY_KEY):
        for haystack in (logged, audit, "".join(bodies)):
            assert secret not in haystack and secret[-20:] not in haystack
