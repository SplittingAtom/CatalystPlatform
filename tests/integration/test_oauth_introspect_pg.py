"""POST /auth/introspect for MCP sign-in access tokens (CAT-357), on a real Postgres.

The real route, the real introspection service, the real repositories and the
real permission calculation. Session tokens and keys are covered, unchanged,
by tests/unit/test_auth_introspect.py; one test here shows they still work
side by side with the new type.

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.middleware.auth as authmod
import api.routes.auth_introspect as introspect_routes
import api.services.introspection as service
import api.services.oauth_principal as oauth_principal
from api.middleware.rate_limit import SlidingWindowRateLimiter
from core.introspection import CONTRACT_VERSION
from core.oauth import tokens
from core.oauth.repository import OAuthRepository
from models.auth import CurrentUser, PermissionMatrix
from tests.integration.oauth_support import DB, Clock, _connect, fresh_database

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

INACTIVE = {"active": False}
CATALYST = "https://api.example.test/mcp"
FOUNDRY = "https://mcp.foundry.example.test/mcp"
REDIRECT = "https://client.example.test/callback"
MODULES = {"catalog": ("read", "write", "manage"), "query": ("read", "write"),
           "user_management": ("read", "write", "manage"), "workspaces": ("read", "write", "manage")}
SERVICE_KEY = "sk_live_" + "s" * 40


@pytest.fixture(scope="module")
def database():
    with fresh_database("oauth_i") as url:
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
def repo(database, clock, monkeypatch):
    monkeypatch.setattr("core.oauth.repository_base.record_audit_event", lambda *a, **k: None)
    repository = OAuthRepository(database, clock=clock, use_pool=False)
    repository.save_resource(slug="catalyst-mcp", resource=CATALYST, display_name="Catalyst")
    repository.save_resource(slug="foundry-mcp", resource=FOUNDRY, display_name="Foundry")
    return repository


@pytest.fixture
def switches():
    return {"mcp": True, "web": True}


@pytest.fixture
def http(database, repo, switches, monkeypatch):
    from core.user_api_keys_repository import UserApiKeysRepository

    # The same repository method as in production, on this test's database
    # instead of the application's shared pool.
    monkeypatch.setattr(oauth_principal, "_restricted_user", lambda user_id: UserApiKeysRepository(
        database, use_pool=False).restricted_user_context(user_id))
    monkeypatch.setattr(oauth_principal, "_oauth_repository", lambda: repo)
    monkeypatch.setattr(oauth_principal, "_sign_in_allowed", lambda kind: switches[kind])
    monkeypatch.setattr(service, "_registered_module_actions", lambda: MODULES)
    monkeypatch.setattr(introspect_routes, "_introspect_rate_limiter", SlidingWindowRateLimiter(
        requests_per_minute=10000, requests_per_hour=100000))

    # The real middleware, so keys resolve the way they do in production. One
    # service key with user_management:read stands in for a registered caller.
    caller = CurrentUser(id=uuid4(), email="svc@example.test", is_super_admin=False, is_service_account=True,
                         effective_permissions=PermissionMatrix({"user_management": "reader"}))

    class Keys:
        def validate_api_key(self, key):
            return caller if key == SERVICE_KEY else None

    monkeypatch.setattr(authmod, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(authmod, "is_dev_super_admin_bypass", lambda: False)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_auth_repository", lambda self: Keys())

    async def no_mode(self, module):
        return None

    monkeypatch.setattr(authmod.AuthMiddleware, "_get_module_auth_mode", no_mode)
    authmod.reset_auth_enabled_cache()
    app = FastAPI()
    app.add_middleware(authmod.AuthMiddleware)
    app.include_router(introspect_routes.router)
    with TestClient(app) as client:
        yield client
    authmod.reset_auth_enabled_cache()


@pytest.fixture
def person(sql):
    def make(permissions=None, *, super_admin=False, group_permissions=None) -> str:
        role_id = None
        if permissions:
            sql.execute("INSERT INTO public.roles (name) VALUES (%s) RETURNING id", (f"role-{uuid4().hex[:10]}",))
            role_id = sql.fetchone()[0]
            for module, access in permissions.items():
                sql.execute("INSERT INTO public.role_permissions (role_id, module, access) VALUES (%s, %s, %s)",
                            (role_id, module, access))
        sql.execute("INSERT INTO public.users (email, display_name, supabase_id, role_id, is_super_admin) "
                    "VALUES (%s, 'Ada', %s, %s, %s) RETURNING id",
                    (f"ada-{uuid4().hex[:10]}@example.test", str(uuid4()), role_id, super_admin))
        user_id = str(sql.fetchone()[0])
        if group_permissions:
            sql.execute("INSERT INTO public.groups (name) VALUES (%s) RETURNING id", (f"g-{uuid4().hex[:10]}",))
            group_id = sql.fetchone()[0]
            sql.execute("INSERT INTO public.user_groups (user_id, group_id) VALUES (%s, %s)", (user_id, group_id))
            for module, access in group_permissions.items():
                sql.execute("INSERT INTO public.group_permissions (group_id, module, access) VALUES (%s, %s, %s)",
                            (group_id, module, access))
        return user_id
    return make


@pytest.fixture
def connect(repo):
    def make(user_id: str, scope=("read", "write"), resource=CATALYST):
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
        return {"client": client, "grant": grant, "code": code, "access": issued.access_token,
                "refresh": issued.refresh_token, "user_id": user_id}
    return make


def ask(http, token: str, resource=CATALYST, **kwargs):
    """Introspect the way an MCP server does: the token as its own credential,
    and the address of the server asking."""
    body = {} if resource is None else {"resource": resource}
    return http.post("/auth/introspect", headers={"Authorization": f"Bearer {token}"}, json=body, **kwargs)


def inactive(response) -> None:
    assert response.status_code == 200
    assert response.json() == INACTIVE                    # exactly this, nothing else
    assert response.headers["cache-control"] == "no-store"


# -- ac-1: active, expired, revoked, unknown ---------------------------------------

def test_active_token(http, person, connect, repo):
    app = connect(person({"catalog": "contributor", "query": "reader"}))
    response = ask(http, app["access"])
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["active"] is True and body["ver"] == CONTRACT_VERSION == "1"   # additive: version not bumped
    assert body["token_type"] == "mcp_oauth" and body["principal_type"] == "user"
    assert body["sub"] == app["user_id"] and body["email"].startswith("ada-") and body["display_name"] == "Ada"
    assert body["aud"] == CATALYST and body["client_id"] == app["client"].client_id
    assert body["oauth_scope"] == "read write"
    assert body["exp"] == int(repo.resolve_token(app["access"]).expires_at.timestamp())
    assert body["exp"] - int(repo._now().timestamp()) == 3600
    assert body["is_super_admin"] is False
    assert set(body) == {"active", "ver", "token_type", "sub", "principal_type", "email", "display_name",
                         "is_super_admin", "groups", "permissions", "scope", "exp", "aud", "client_id",
                         "oauth_scope"}
    assert None not in body.values()


def test_expired_token(http, person, connect, clock):
    app = connect(person())
    assert ask(http, app["access"]).json()["active"] is True
    clock.advance(3599)
    assert ask(http, app["access"]).json()["active"] is True
    clock.advance(2)
    inactive(ask(http, app["access"]))


def test_revoked_token_is_inactive_on_the_very_next_call(http, person, connect, repo):
    app = connect(person())
    assert ask(http, app["access"]).json()["active"] is True      # nothing is cached server-side
    assert repo.revoke_token(app["access"], client_id=None) is True
    inactive(ask(http, app["access"]))


@pytest.mark.parametrize("ending", ["grant_revoked", "client_blocked", "person_deactivated", "person_deleted",
                                    "refresh_reuse", "resource_disabled", "sign_in_off"])
def test_every_way_a_connection_ends_is_seen_at_once(http, person, connect, repo, sql, switches, ending):
    app = connect(person())
    assert ask(http, app["access"]).json()["active"] is True
    if ending == "grant_revoked":
        repo.revoke_grant(app["grant"].id, reason="user")
    elif ending == "client_blocked":
        repo.set_client_blocked(app["client"].id, True)
    elif ending == "person_deactivated":
        sql.execute("UPDATE public.users SET is_active = FALSE WHERE id = %s", (app["user_id"],))
    elif ending == "person_deleted":
        sql.execute("DELETE FROM public.users WHERE id = %s", (app["user_id"],))
    elif ending == "refresh_reuse":
        for _ in range(2):   # the second use of one refresh token ends the grant
            repo.rotate_refresh_token(app["refresh"], client_id=app["client"].client_id,
                                      access_ttl_seconds=3600, refresh_ttl_seconds=86400)
    elif ending == "resource_disabled":
        repo.save_resource(slug="catalyst-mcp", resource=CATALYST, display_name="Catalyst", enabled=False)
    elif ending == "sign_in_off":
        switches["mcp"] = False
    try:
        inactive(ask(http, app["access"]))
    finally:
        repo.save_resource(slug="catalyst-mcp", resource=CATALYST, display_name="Catalyst", enabled=True)


@pytest.mark.parametrize("kind,other", [("mcp", "web"), ("web", "mcp")])
def test_a_token_answers_to_the_switch_of_its_own_kind_only(http, repo, person, connect, switches, kind, other):
    app = connect(person())
    try:
        repo.save_resource(slug="catalyst-mcp", resource=CATALYST, display_name="Catalyst", kind=kind)
        switches[other] = False
        assert ask(http, app["access"]).json()["active"] is True
        switches.update({other: True, kind: False})
        inactive(ask(http, app["access"]))
    finally:
        repo.save_resource(slug="catalyst-mcp", resource=CATALYST, display_name="Catalyst", kind="mcp")


@pytest.mark.parametrize("make", [
    lambda app: tokens.generate(tokens.ACCESS),              # well formed, never issued
    lambda app: app["access"][:-1],                          # truncated
    lambda app: app["access"] + "x",
    lambda app: app["access"].upper(),
    lambda app: app["refresh"],                              # a refresh token is not an access token
    lambda app: app["code"],                                 # nor is a (spent) authorization code
    lambda app: tokens.generate(tokens.INTERNAL),
    lambda app: "cmcp_at_",
    lambda app: "cmcp_zz_" + "a" * 43,
    lambda app: app["client"].client_id if app["client"].client_id.startswith("cmcp_") else "cmcp_client_x",
])
def test_unknown_and_wrong_kind_values_are_inactive(http, person, connect, make):
    app = connect(person())
    inactive(ask(http, make(app)))


def test_every_inactive_answer_is_byte_identical(http, person, connect, repo, clock):
    expired, revoked = connect(person()), connect(person())
    repo.revoke_token(revoked["access"], client_id=None)
    other = connect(person())
    bodies = {ask(http, tokens.generate(tokens.ACCESS)).content,
              ask(http, revoked["access"]).content,
              ask(http, other["access"], resource=FOUNDRY).content,
              ask(http, other["access"], resource=None).content}
    clock.advance(3601)
    bodies.add(ask(http, expired["access"]).content)
    assert bodies == {b'{"active":false}'}


# -- the audience rule ---------------------------------------------------------------

@pytest.mark.parametrize("resource", [
    None, FOUNDRY, CATALYST + "/", CATALYST.upper(), "https://api.example.test", CATALYST + "?x=1",
    "https://unknown.example.test/mcp", " " + CATALYST,
])
def test_a_token_is_active_only_for_the_server_it_was_issued_for(http, person, connect, resource):
    app = connect(person())
    inactive(ask(http, app["access"], resource=resource))
    assert ask(http, app["access"]).json()["aud"] == CATALYST


def test_a_caller_that_names_no_server_sees_every_sign_in_token_as_inactive(http, person, connect):
    """Flight, the REST API and MCP servers built before sign-in introspect
    without ``resource``. They must not be able to accept a sign-in token."""
    app = connect(person({"query": "admin"}))
    for request in (
        lambda: http.post("/auth/introspect", headers={"Authorization": f"Bearer {app['access']}"}),
        lambda: http.post("/auth/introspect", headers={"X-API-Key": app["access"]}),
        lambda: http.post("/auth/introspect", json={"token": app["access"]}),
        lambda: http.post("/auth/introspect", data={"token": app["access"]}),
        lambda: http.post("/auth/introspect", json={"token": app["access"]},
                          headers={"X-API-Key": SERVICE_KEY}),
    ):
        inactive(request())


def test_resource_in_a_form_body_and_with_the_token_parameter(http, person, connect):
    app = connect(person())
    as_form = http.post("/auth/introspect", data={"token": app["access"], "resource": CATALYST})
    as_json = http.post("/auth/introspect", json={"token": app["access"], "resource": CATALYST})
    assert as_form.json()["active"] is True and as_form.json() == as_json.json()


@pytest.mark.parametrize("resource", ["", 5, ["https://api.example.test/mcp"], "x" * 2049])
def test_malformed_resource_parameter_is_a_bad_request(http, person, connect, resource):
    app = connect(person())
    response = http.post("/auth/introspect", json={"token": app["access"], "resource": resource})
    assert response.status_code == 400 and response.json() == {"error": "invalid_request"}


def test_third_party_introspection_follows_the_existing_caller_policy(http, person, connect):
    app = connect(person())
    allowed = http.post("/auth/introspect", json={"token": app["access"], "resource": CATALYST},
                        headers={"X-API-Key": SERVICE_KEY})
    assert allowed.json()["active"] is True and allowed.json()["sub"] == app["user_id"]
    # A sign-in token is never a caller: it cannot be used to look at another credential.
    other = connect(person())
    as_caller = http.post("/auth/introspect", json={"token": other["access"], "resource": CATALYST},
                          headers={"Authorization": f"Bearer {app['access']}"})
    assert as_caller.status_code == 401 and as_caller.json() == {"error": "invalid_client"}


# -- ac-2: rights, narrowed by scope ----------------------------------------------------

PERSON = {"catalog": "admin", "query": "contributor", "workspaces": "reader", "user_management": "admin"}


def test_write_scope_carries_the_persons_levels_without_user_management(http, person, connect):
    body = ask(http, connect(person(PERSON), scope=("read", "write"))["access"]).json()
    assert body["permissions"] == {"catalog": "admin", "query": "contributor", "workspaces": "reader"}
    assert body["oauth_scope"] == "read write"
    assert body["scope"] == "catalog:manage catalog:read catalog:write query:read query:write workspaces:read"


def test_read_scope_caps_every_module_at_reader(http, person, connect):
    body = ask(http, connect(person(PERSON), scope=("read",))["access"]).json()
    assert body["permissions"] == {"catalog": "reader", "query": "reader", "workspaces": "reader"}
    assert body["oauth_scope"] == "read"
    assert body["scope"] == "catalog:read query:read workspaces:read"
    assert ":write" not in body["scope"] and ":manage" not in body["scope"]


def test_write_alone_implies_read(http, person, connect, repo):
    body = ask(http, connect(person(PERSON), scope=("write",))["access"]).json()
    assert body["permissions"]["catalog"] == "admin" and "catalog:read" in body["scope"]


def test_a_super_admins_token_is_never_super_admin(http, person, connect):
    plain = ask(http, connect(person(super_admin=True))["access"]).json()
    assert plain["is_super_admin"] is False and plain["permissions"] == {} and plain["scope"] == ""
    with_role = ask(http, connect(person(PERSON, super_admin=True))["access"]).json()
    assert with_role["is_super_admin"] is False
    assert "user_management" not in with_role["permissions"] and "user_management" not in with_role["scope"]
    assert with_role["permissions"]["catalog"] == "admin"   # what the role grants, not what super admin would


def test_group_rights_count_and_user_management_from_a_group_is_dropped_too(http, person, connect):
    who = person({"query": "reader"}, group_permissions={"catalog": "contributor", "user_management": "admin"})
    body = ask(http, connect(who)["access"]).json()
    assert body["permissions"] == {"catalog": "contributor", "query": "reader"}
    assert len(body["groups"]) == 1 and body["groups"][0]["name"].startswith("g-")
    read_only = ask(http, connect(who, scope=("read",))["access"]).json()
    assert read_only["permissions"] == {"catalog": "reader", "query": "reader"}


def test_a_change_to_the_persons_rights_is_seen_on_the_next_call(http, person, connect, sql):
    who = person({"catalog": "admin"})
    app = connect(who)
    assert ask(http, app["access"]).json()["permissions"] == {"catalog": "admin"}
    sql.execute("UPDATE public.role_permissions SET access = 'reader' WHERE role_id = "
                "(SELECT role_id FROM public.users WHERE id = %s)", (who,))
    assert ask(http, app["access"]).json()["permissions"] == {"catalog": "reader"}


def test_two_servers_two_tokens(http, person, connect):
    who = person(PERSON)
    catalyst, foundry = connect(who, scope=("read",)), connect(who, resource=FOUNDRY)
    assert ask(http, catalyst["access"]).json()["aud"] == CATALYST
    assert ask(http, foundry["access"], resource=FOUNDRY).json()["oauth_scope"] == "read write"
    inactive(ask(http, catalyst["access"], resource=FOUNDRY))
    inactive(ask(http, foundry["access"], resource=CATALYST))


# -- ac-3 (in part): the other credential types, side by side ----------------------------

def test_keys_are_unaffected_by_the_resource_parameter(http):
    for body in ({}, {"resource": CATALYST}, {"resource": FOUNDRY}):
        answer = http.post("/auth/introspect", headers={"X-API-Key": SERVICE_KEY}, json=body).json()
        assert answer["active"] is True and answer["token_type"] == "service_key"
        assert "aud" not in answer and "client_id" not in answer and "oauth_scope" not in answer


def test_no_token_reaches_a_log_line(http, person, connect, repo, caplog, monkeypatch):
    import logging

    caplog.set_level(logging.DEBUG)
    app = connect(person())
    ask(http, app["access"])
    ask(http, app["access"], resource=FOUNDRY)
    monkeypatch.setattr(oauth_principal, "_oauth_repository", lambda: (_ for _ in ()).throw(
        RuntimeError(f"cannot look up {app['access']}")))
    inactive(ask(http, app["access"]))                      # fails closed
    server = [r for r in caplog.records if not r.name.startswith("httpx")]
    assert any("Introspection failed closed" in r.getMessage() for r in server)
    logged = "\n".join(r.getMessage() + repr(r.args) for r in server)
    assert app["access"] not in logged and app["access"][-20:] not in logged


# -- Isotope: the credentials it accepts, asked about the way it asks (CAT-352) --------------------

ISOTOPE = "https://isotope.example.test"
ISOTOPE_GROUPS = ["Isotope Administrators", "Isotope Members", "Isotope Owners", "Isotope Viewers"]


def ask_as_isotope(http, credential: str) -> dict:
    """The person's credential in the body, Isotope's address, and no caller credential:
    the credential vouches for itself, so Isotope needs no permission in Catalyst."""
    response = http.post("/auth/introspect", json={"token": credential, "resource": ISOTOPE})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def isotope(repo, database, sql, monkeypatch):
    from core.user_api_keys_repository import UserApiKeysRepository
    from tests.integration.oauth_support import ROOT, _run_script

    # The fresh-install files do not create the personal key table; these do.
    sql.execute("SET search_path TO public")
    for name in ("add_user_api_keys", "user_api_keys_never_expire", "add_app_lake_keys"):
        _run_script(sql, ROOT / f"docker/supabase/migrations/{name}.sql")

    keys = UserApiKeysRepository(database, use_pool=False)
    monkeypatch.setattr(authmod.AuthMiddleware, "_get_user_api_keys_repository", lambda self: keys)
    repo.save_resource(slug="isotope", resource=ISOTOPE, display_name="Isotope", kind="web")
    return keys


def test_the_isotope_groups_are_seeded_once_and_give_nothing_in_catalyst(sql):
    from tests.integration.oauth_support import INIT_DIR, ROOT, _run_script

    def groups():
        sql.execute("SELECT id::text, name, role_id, description FROM public.groups WHERE name LIKE 'Isotope %' "
                    "ORDER BY name")
        return sql.fetchall()

    seeded = groups()
    assert [g[1] for g in seeded] == ISOTOPE_GROUPS and all(g[2] is None for g in seeded)
    sql.execute("SELECT count(*) FROM public.group_permissions WHERE group_id = ANY(%s::uuid[])",
                ([g[0] for g in seeded],))
    assert sql.fetchone()[0] == 0
    # An administrator's own group of that name, from before the migration, stays theirs.
    own = str(uuid4())
    sql.execute("UPDATE public.groups SET id = %s, description = 'ours' WHERE name = 'Isotope Viewers'", (own,))
    for script in (ROOT / "docker/supabase/migrations/add_isotope_groups.sql", INIT_DIR / "31-isotope-groups.sql"):
        _run_script(sql, script)
    after = groups()
    assert [g[1] for g in after] == ISOTOPE_GROUPS and (own, "Isotope Viewers", None, "ours") in after


def test_isotope_sees_the_person_and_their_groups_for_a_sign_in_token_and_a_personal_key(
        http, isotope, person, connect, sql):
    user_id = person({"catalog": "reader"})
    sql.execute("INSERT INTO public.user_groups (user_id, group_id) SELECT %s, id FROM public.groups "
                "WHERE name IN ('Isotope Administrators', 'Isotope Members')", (user_id,))
    key, _ = isotope.create_instance_key(user_id, "isotope-test")
    for credential, kind in ((connect(user_id, scope=("read",), resource=ISOTOPE)["access"], "mcp_oauth"),
                             (key, "personal_key")):
        body = ask_as_isotope(http, credential)
        assert body["active"] is True and body["ver"] == "1" and body["token_type"] == kind
        assert body["principal_type"] == "user" and body["sub"] == user_id
        assert sorted(g["name"] for g in body["groups"]) == ["Isotope Administrators", "Isotope Members"]
        assert body["permissions"].get("catalog") == "reader"      # the Isotope groups add nothing here


def test_isotope_is_told_nothing_about_a_token_for_another_product(http, isotope, person, connect):
    user_id = person()
    assert ask_as_isotope(http, connect(user_id, resource=CATALYST)["access"]) == INACTIVE
    inactive(ask(http, connect(user_id, resource=ISOTOPE)["access"], resource=CATALYST))


def test_a_super_admin_is_not_marked_as_one_to_isotope(http, isotope, person, connect):
    """Isotope's administrators are a group, so nothing else may look like an answer."""
    body = ask_as_isotope(http, connect(person(super_admin=True), resource=ISOTOPE)["access"])
    assert body["active"] is True and body["is_super_admin"] is False and body["groups"] == []
