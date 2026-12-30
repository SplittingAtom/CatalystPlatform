"""Connected applications, revocation, blocking and the switches (CAT-360),
over HTTP on a real Postgres.

Uses the fixtures of test_oauth_flow_pg.py: the real routes and repository,
with only the signed-in person, the clock and the metadata fetch substituted.
That these revocations reach a running MCP server within 30 seconds is shown
in test_mcp_gate_wire_pg.py.

Runs only when ``AUTH_TEST_DATABASE_URL`` is set (see oauth_support.py).
"""

from __future__ import annotations

import json
import logging
from uuid import UUID, uuid4

import pytest

from api.routes import oauth_admin
from core.auth_repository import AuthRepository
from core.config_repository import ConfigRepository
from core.oauth import hooks, settings as oauth_settings
from core.oauth.admin_settings import SettingsStore
from core.oauth.settings import FLAG_DYNAMIC_REGISTRATION, FLAG_ENABLED, FLAG_WEB_ENABLED, KEY_MAX_DAYS, KEY_REFRESH_DAYS
from models.auth import UserUpdate
from tests.integration.oauth_support import DB, _connect
from tests.integration.test_oauth_flow_pg import (  # noqa: F401  (fixtures)
    CLIENT_ID, FOUNDRY, REDIRECT, RESOURCE, database, flow, http, oauth_error, person, refused, sql, world,
)

pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")


def live(world, body: dict) -> bool:
    """Whether the access token still names a live connection."""
    return world.repo().resolve_token(body["access_token"]) is not None


def refresh_is_dead(f, body: dict) -> None:
    oauth_error(f.refresh(body["refresh_token"]), "invalid_grant")


def reason_of(sql, user_id: str) -> list:
    sql.execute("SELECT revoked_reason FROM public.oauth_grants WHERE user_id = %s ORDER BY consented_at",
                (user_id,))
    return [row[0] for row in sql.fetchall()]


def audit(sql, event: str) -> list[dict]:
    sql.execute("SELECT user_id::text, details FROM public.auth_audit_log WHERE event_type = %s "
                "ORDER BY created_at", (event,))
    return [{"actor": row[0], **row[1]} for row in sql.fetchall()]


@pytest.fixture
def admin(person):
    return person(super_admin=True)


@pytest.fixture(scope="module")
def accounts(database):
    """The user repository, on a database that also has the two GoTrue tables
    deactivation clears. GoTrue creates them itself in a deployment; the
    fresh-install SQL does not, so the test supplies their shape."""
    conn = _connect(database)
    cur = conn.cursor()
    cur.execute("CREATE SCHEMA IF NOT EXISTS auth")
    cur.execute("CREATE TABLE IF NOT EXISTS auth.sessions (id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
                "user_id UUID NOT NULL)")
    cur.execute("CREATE TABLE IF NOT EXISTS auth.refresh_tokens (id BIGSERIAL PRIMARY KEY, user_id VARCHAR(255))")
    conn.close()
    return AuthRepository(database, use_pool=False)


# -- the person's own list ----------------------------------------------------------------------

def test_a_person_sees_their_own_connections_and_nobody_elses(flow, http, world):
    mine, theirs = flow(scope="read"), flow()
    body = mine.connect()
    theirs.connect()
    world.repo().resolve_token(body["access_token"])
    response = http.get("/oauth/connections", headers=mine.person["headers"])
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    (connection,) = response.json()["connections"]
    assert connection["client"] == {
        "id": connection["client"]["id"], "name": "Kaiju", "kind": "metadata_document", "client_id": CLIENT_ID,
        "verified_host": "kaiju.example.test", "blocked": False}
    assert connection["resource"] == {"address": RESOURCE, "name": "Catalyst", "kind": "mcp"}
    assert connection["scope"] == ["read"] and connection["connected_at"] and connection["expires_at"]
    assert "user" not in connection
    assert not any(secret in response.text for secret in world.secrets_seen)


def test_last_used_follows_use(flow, http, world):
    f = flow()
    body = f.connect()
    first = http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"][0]["last_used_at"]
    world.clock.advance(3600)
    assert f.refresh(body["refresh_token"]).status_code == 200
    second = http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"][0]["last_used_at"]
    assert second and second != first


def test_a_claimed_name_never_becomes_a_verified_host(flow, http, admin):
    created = http.post("/oauth/admin/clients", headers=admin["headers"], json={
        "client_name": "accounts.google.com", "redirect_uris": ["http://127.0.0.1/cb"]}).json()
    f = flow(client_id=created["client_id"], redirect_uri="http://127.0.0.1:5123/cb")
    f.connect()
    (connection,) = http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"]
    assert connection["client"]["kind"] == "pre_registered" and connection["client"]["verified_host"] is None


def test_disconnecting_ends_access_at_once_and_only_that_connection(flow, http, world, person, sql):
    who = person()
    one, two = flow(who=who), flow(who=who, resource=FOUNDRY)
    first, second = one.connect(), two.connect()
    listed = {c["resource"]["address"]: c["id"] for c in
              http.get("/oauth/connections", headers=who["headers"]).json()["connections"]}
    response = http.delete(f"/oauth/connections/{listed[RESOURCE]}", headers=who["headers"])
    assert response.status_code == 200 and response.json() == {"disconnected": True}
    assert not live(world, first) and live(world, second)
    refresh_is_dead(one, first)
    assert two.refresh(second["refresh_token"]).status_code == 200
    assert [c["id"] for c in http.get("/oauth/connections", headers=who["headers"]).json()["connections"]] == [
        listed[FOUNDRY]]
    assert http.delete(f"/oauth/connections/{listed[RESOURCE]}", headers=who["headers"]).status_code == 404
    (entry,) = [e for e in audit(sql, "oauth_access_revoked") if e.get("grant_id") == listed[RESOURCE]]
    assert entry["reason"] == "user_revoked" and entry["actor"] == who["id"] and entry["target_user_id"] == who["id"]


def test_nobody_can_disconnect_another_persons_application(flow, http, world, person):
    f = flow()
    body = f.connect()
    (connection,) = http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"]
    for other in (person(), person(super_admin=True)):   # an administrator uses the administration route
        response = http.delete(f"/oauth/connections/{connection['id']}", headers=other["headers"])
        assert response.status_code == 404 and response.json()["detail"]["code"] == "not_found"
    unknown = http.delete(f"/oauth/connections/{uuid4()}", headers=f.person["headers"])
    assert unknown.status_code == 404 and unknown.json() == response.json()
    assert live(world, body)


def test_connections_need_a_signed_in_person_not_a_key_or_a_sign_in_token(flow, http, world, person):
    f = flow()
    body = f.connect()
    (connection,) = http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"]
    key = "pk_live_" + "k" * 32
    world.sessions[key] = world.sessions[f.person["session"]]
    for headers in ({}, {"X-API-Key": key}, {"Authorization": f"Bearer {body['access_token']}"},
                    person(service_account=True)["headers"]):
        assert http.get("/oauth/connections", headers=headers).status_code in (401, 403)
        assert http.delete(f"/oauth/connections/{connection['id']}", headers=headers).status_code in (401, 403)
    assert http.delete("/oauth/connections/not-a-uuid", headers=f.person["headers"]).status_code == 404
    assert live(world, body)


# -- administration ------------------------------------------------------------------------------

def test_the_new_administration_routes_need_a_super_admin(http, person, flow, world):
    f = flow()
    body = f.connect()
    (connection,) = http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"]
    client = connection["client"]["id"]
    calls = (lambda h: http.get("/oauth/admin/connections", headers=h),
             lambda h: http.delete(f"/oauth/admin/connections/{connection['id']}", headers=h),
             lambda h: http.post(f"/oauth/admin/clients/{client}/block", headers=h),
             lambda h: http.post(f"/oauth/admin/clients/{client}/unblock", headers=h),
             lambda h: http.get("/oauth/admin/settings", headers=h),
             lambda h: http.put("/oauth/admin/settings", headers=h, json={"enabled": False}))
    for call in calls:
        assert call(f.person["headers"]).status_code == 403
        assert call({}).status_code == 401
        assert call({"Authorization": f"Bearer {body['access_token']}"}).status_code == 401
    assert live(world, body)


def test_an_administrator_sees_everyones_connections_and_can_end_one(flow, http, world, admin, sql):
    one, two = flow(), flow()
    first, second = one.connect(), two.connect()
    listed = http.get("/oauth/admin/connections", headers=admin["headers"]).json()["connections"]
    by_person = {c["user"]["id"]: c for c in listed}
    assert {one.person["id"], two.person["id"]} <= set(by_person)
    assert by_person[one.person["id"]]["user"]["email"].endswith("@example.test")
    target = by_person[one.person["id"]]["id"]
    assert http.delete(f"/oauth/admin/connections/{target}", headers=admin["headers"]).json() == {
        "disconnected": True}
    assert not live(world, first) and live(world, second)
    refresh_is_dead(one, first)
    assert http.delete(f"/oauth/admin/connections/{target}", headers=admin["headers"]).status_code == 404
    (entry,) = [e for e in audit(sql, "oauth_access_revoked") if e.get("grant_id") == target]
    assert entry["reason"] == "admin_revoked" and entry["actor"] == admin["id"]
    assert entry["target_user_id"] == one.person["id"]
    assert not any(secret in json.dumps(listed) for secret in world.secrets_seen)


def test_blocking_a_client_ends_its_connections_and_refuses_new_ones(flow, http, world, admin, sql):
    other_client = world.publish("https://other.example.test/client.json",
                                 redirect_uris=["https://other.example.test/cb"])
    # Its own client: the database is shared by the tests of this file.
    target = {"client_id": world.publish(f"https://app-{uuid4().hex[:8]}.example.test/client.json"),
              "redirect_uri": REDIRECT}
    one, two = flow(**target), flow(**target)
    bystander = flow(client_id=other_client, redirect_uri="https://other.example.test/cb")
    first, second, untouched = one.connect(), two.connect(), bystander.connect()
    waiting = one.request_id(scope="read write", resource=FOUNDRY)       # consent open when the block lands
    (connection,) = http.get("/oauth/connections", headers=one.person["headers"]).json()["connections"]
    client = connection["client"]["id"]

    blocked = http.post(f"/oauth/admin/clients/{client}/block", headers=admin["headers"])
    assert blocked.status_code == 200 and blocked.json()["blocked"] is True
    assert not live(world, first) and not live(world, second) and live(world, untouched)
    refresh_is_dead(one, first)
    refresh_is_dead(two, second)
    assert reason_of(sql, one.person["id"]) == ["client_blocked"]
    refused(one.authorize(), "client_blocked", 403)
    late = one.decide(waiting)
    assert late.status_code == 403 and late.json()["detail"]["code"] == "client_blocked"
    assert http.get("/oauth/connections", headers=one.person["headers"]).json()["connections"] == []
    assert bystander.refresh(untouched["refresh_token"]).status_code == 200

    # Blocking twice changes nothing; unblocking does not bring connections back.
    assert http.post(f"/oauth/admin/clients/{client}/block", headers=admin["headers"]).json()["blocked"] is True
    unblocked = http.post(f"/oauth/admin/clients/{client}/unblock", headers=admin["headers"])
    assert unblocked.json()["blocked"] is False
    assert not live(world, first)
    refresh_is_dead(one, first)
    assert one.connect()["access_token"]                                 # the person approves it again
    changes = [e for e in audit(sql, "oauth_client_changed") if e.get("oauth_client_id") == client]
    assert [(e["action"], e["grants_revoked"]) for e in changes] == [("blocked", 2), ("unblocked", 0)]
    assert all(e["actor"] == admin["id"] for e in changes)
    assert http.post(f"/oauth/admin/clients/{uuid4()}/block", headers=admin["headers"]).status_code == 404


# -- automatic revocation ------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["update", "soft_delete"])
def test_deactivating_a_person_ends_their_connections_for_good(flow, world, accounts, admin, sql, how):
    f, other = flow(), flow()
    body, untouched = f.connect(), other.connect()
    user_id, actor = UUID(f.person["id"]), UUID(admin["id"])
    if how == "update":
        accounts.update_user(user_id, UserUpdate(is_active=False), actor_id=actor)
    else:
        assert accounts.delete_user(user_id, actor_id=actor) is True
    assert not live(world, body) and live(world, untouched)
    assert reason_of(sql, f.person["id"]) == ["user_deactivated"]
    # Coming back does not bring the connections back.
    sql.execute("UPDATE public.users SET is_active = TRUE WHERE id = %s", (f.person["id"],))
    assert not live(world, body)
    refresh_is_dead(f, body)
    (entry,) = [e for e in audit(sql, "oauth_access_revoked") if e.get("target_user_id") == f.person["id"]]
    assert entry == {"actor": admin["id"], "target": "user_grants", "reason": "user_deactivated", "count": 1,
                     "target_user_id": f.person["id"]}


def test_deactivation_and_revocation_commit_or_fail_together(flow, world, accounts, monkeypatch):
    f = flow()
    body = f.connect()

    def fail(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr("core.auth_repository.revoke_user_grants_in_tx", fail)
    with pytest.raises(RuntimeError):
        accounts.update_user(UUID(f.person["id"]), UserUpdate(is_active=False))
    assert live(world, body)                                # still active: nothing half done
    assert f.refresh(body["refresh_token"]).status_code == 200


def test_an_ordinary_edit_of_a_person_leaves_their_connections(flow, world, accounts):
    f = flow()
    body = f.connect()
    accounts.update_user(UUID(f.person["id"]), UserUpdate(display_name="New name"))
    assert live(world, body)


def test_a_password_change_ends_the_persons_connections(flow, world, sql, person):
    who = person()
    one, two, other = flow(who=who), flow(who=who, resource=FOUNDRY), flow()
    first, second, untouched = one.connect(), two.connect(), other.connect()
    assert hooks.end_connections_after_password_change(who["id"], actor_id=who["id"],
                                                       repository=world.repo()) == 2
    assert not live(world, first) and not live(world, second) and live(world, untouched)
    refresh_is_dead(one, first)
    assert reason_of(sql, who["id"]) == ["password_changed", "password_changed"]
    assert hooks.end_connections_after_password_change(who["id"], repository=world.repo()) == 0


def test_the_sso_kill_switch_ends_the_connections_of_sso_only_people(flow, world, sql):
    sso_only, with_password = flow(), flow()
    first, second = sso_only.connect(), with_password.connect()
    sql.execute("UPDATE public.users SET is_idp_managed = TRUE WHERE id = %s", (sso_only.person["id"],))
    assert hooks.end_sso_only_connections_for_kill_switch(world.repo()) >= 1
    assert not live(world, first) and live(world, second)
    assert reason_of(sql, sso_only.person["id"]) == ["sso_disabled"]
    assert reason_of(sql, with_password.person["id"]) == [None]
    assert hooks.end_sso_only_connections_for_kill_switch(world.repo()) == 0


# -- the switches and the two lifetimes ----------------------------------------------------------

@pytest.fixture
def stored(database, world, monkeypatch):
    """The settings routes on the real configuration tables, and the server
    reading its settings back from them the way production does."""
    config = ConfigRepository(database, use_pool=False)
    monkeypatch.setattr(oauth_admin, "_settings_store", lambda: SettingsStore(config))

    class Loader:
        _repository = config

        def is_db_available(self) -> bool:
            return True

    monkeypatch.setattr("config.settings.get_hybrid_loader", lambda: Loader())
    monkeypatch.setattr("config.settings.is_auth_enabled", lambda: True)
    type(world).settings = property(lambda self: oauth_settings.read_settings(), lambda self, value: None)
    yield config
    del type(world).settings
    SettingsStore(config).write(actor="test", enabled=True, web_enabled=True, dynamic_registration=False,
                                refresh_days=30, max_days=90)


def test_settings_start_as_the_migration_seeds_them(http, admin, stored):
    assert http.get("/oauth/admin/settings", headers=admin["headers"]).json() == {
        "enabled": True, "web_enabled": True, "dynamic_registration": False, "refresh_days": 30, "max_days": 90,
        "limits": {"min_days": 1, "max_days": 365}}


def test_the_off_switch_refuses_sign_in_and_keeps_connections_for_later(flow, http, admin, stored, world):
    f = flow()
    body = f.connect()
    off = http.put("/oauth/admin/settings", headers=admin["headers"], json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    assert stored.is_flag_enabled(FLAG_ENABLED) is False
    assert off.json()["web_enabled"] is True and stored.is_flag_enabled(FLAG_WEB_ENABLED) is True
    assert http.get("/.well-known/oauth-authorization-server").status_code == 200   # for web applications
    http.put("/oauth/admin/settings", headers=admin["headers"], json={"web_enabled": False})
    assert http.get("/.well-known/oauth-authorization-server").status_code == 404
    refused(f.authorize(), "disabled", 404)
    oauth_error(f.refresh(body["refresh_token"]), "temporarily_unavailable", 503)
    # Still there to look at and to disconnect, and the way back is still open.
    assert len(http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"]) == 1
    assert http.get("/oauth/admin/settings", headers=admin["headers"]).json()["enabled"] is False
    assert http.put("/oauth/admin/settings", headers=admin["headers"], json={"enabled": True}).json()["enabled"]
    assert http.get("/.well-known/oauth-authorization-server").status_code == 200
    assert f.refresh(body["refresh_token"]).status_code == 200


def test_an_administrator_marks_a_web_application_and_switches_only_that_off(flow, http, admin, stored, sql):
    address = "https://desk-admin.example.test"
    put = lambda path, body: http.put(path, headers=admin["headers"], json=body)  # noqa: E731
    made = put("/oauth/admin/resources/desk-admin", {"resource": address, "display_name": "Desk", "kind": "web"})
    assert made.status_code == 200 and made.json()["kind"] == "web"
    again = put("/oauth/admin/resources/desk-admin", {"resource": address, "display_name": "Desk 2"})
    assert again.json()["kind"] == "web"                                # left out: unchanged
    assert put("/oauth/admin/resources/desk-admin",
               {"resource": address, "display_name": "Desk", "kind": "other"}).status_code == 422
    desk, mcp = flow(resource=address), flow()
    desk_body, mcp_body = desk.connect(), mcp.connect()
    (shown,) = http.get("/oauth/connections", headers=desk.person["headers"]).json()["connections"]
    assert shown["resource"] == {"address": address, "name": "Desk 2", "kind": "web"}
    assert put("/oauth/admin/settings", {"web_enabled": False}).json()["enabled"] is True
    oauth_error(desk.refresh(desk_body["refresh_token"]), "temporarily_unavailable", 503)
    assert mcp.refresh(mcp_body["refresh_token"]).status_code == 200
    sql.execute("SELECT entity_key FROM public.audit_log WHERE actor = %s", (f"user:{admin['id']}",))
    assert {row[0] for row in sql.fetchall()} == {FLAG_WEB_ENABLED}


def test_the_dynamic_registration_switch(http, admin, stored):
    registration = {"client_name": "Example", "redirect_uris": ["http://127.0.0.1/cb"],
                    "token_endpoint_auth_method": "none"}
    assert http.post("/oauth/register", json=registration).status_code == 404
    on = http.put("/oauth/admin/settings", headers=admin["headers"], json={"dynamic_registration": True})
    assert on.json()["dynamic_registration"] is True and on.json()["enabled"] is True
    assert stored.is_flag_enabled(FLAG_DYNAMIC_REGISTRATION) is True
    assert "registration_endpoint" in http.get("/.well-known/oauth-authorization-server").json()
    assert http.post("/oauth/register", json=registration).status_code == 201
    http.put("/oauth/admin/settings", headers=admin["headers"], json={"dynamic_registration": False})
    assert http.post("/oauth/register", json=registration).status_code == 404


def test_both_lifetimes_are_set_here_and_govern_new_tokens(flow, http, admin, stored, world):
    changed = http.put("/oauth/admin/settings", headers=admin["headers"], json={"refresh_days": 2, "max_days": 5})
    assert changed.status_code == 200
    assert (changed.json()["refresh_days"], changed.json()["max_days"]) == (2, 5)
    assert stored.get(KEY_REFRESH_DAYS).config_value == 2 and stored.get(KEY_MAX_DAYS).config_value == 5
    f = flow()
    body = f.connect()
    world.clock.advance(3 * 86400)                                       # idle past the two-day limit
    oauth_error(f.refresh(body["refresh_token"]), "invalid_grant")
    g = flow()
    body = g.connect()
    for _ in range(4):                                                   # used daily: lives to the five-day limit
        world.clock.advance(86400)
        body = g.refresh(body["refresh_token"]).json()
    world.clock.advance(86400 + 60)
    oauth_error(g.refresh(body["refresh_token"]), "invalid_grant")


@pytest.mark.parametrize("body", [
    {"refresh_days": 0}, {"max_days": 366}, {"refresh_days": 31, "max_days": 30}, {"refresh_days": 91},
    {"max_days": 29}, {"refresh_days": "7"}, {"refresh_days": 1.5}, {"refresh_days": True},
    {"enabled": "yes"}, {"web_enabled": "yes"}, {"auth_enabled": False}, {"enabled": True, "flag_key": "auth_enabled"},
])
def test_invalid_settings_change_nothing(http, admin, stored, body):
    before = http.get("/oauth/admin/settings", headers=admin["headers"]).json()
    response = http.put("/oauth/admin/settings", headers=admin["headers"], json=body)
    assert response.status_code == 422, response.text
    assert http.get("/oauth/admin/settings", headers=admin["headers"]).json() == before


def test_the_settings_route_reaches_no_other_flag(http, admin, stored, sql):
    sql.execute("SELECT flag_key, enabled FROM public.feature_flags ORDER BY flag_key")
    before = {key: enabled for key, enabled in sql.fetchall()}
    http.put("/oauth/admin/settings", headers=admin["headers"],
             json={"enabled": False, "dynamic_registration": True, "refresh_days": 3, "max_days": 4})
    sql.execute("SELECT flag_key, enabled FROM public.feature_flags ORDER BY flag_key")
    after = {key: enabled for key, enabled in sql.fetchall()}
    changed = {key for key in after if after[key] != before.get(key)}
    assert changed == {FLAG_ENABLED, FLAG_DYNAMIC_REGISTRATION} and set(after) == set(before)


def test_a_settings_change_is_recorded_with_who_made_it(http, admin, stored, sql):
    http.put("/oauth/admin/settings", headers=admin["headers"], json={"enabled": False, "max_days": 60})
    sql.execute("SELECT entity_key FROM public.audit_log WHERE actor = %s", (f"user:{admin['id']}",))
    assert {row[0] for row in sql.fetchall()} == {FLAG_ENABLED, KEY_MAX_DAYS}


# -- audit -----------------------------------------------------------------------------------------

def test_every_event_is_audited_and_none_carries_a_token_code_or_secret(flow, http, world, admin, sql, caplog,
                                                                         accounts):
    caplog.set_level(logging.DEBUG)
    sql.execute("DELETE FROM public.auth_audit_log")
    bodies: list[str] = []
    http.put("/oauth/admin/resources/extra-mcp", headers=admin["headers"],
             json={"resource": "https://extra.example.test/mcp", "display_name": "Extra"})   # resource changed
    http.post("/oauth/admin/clients", headers=admin["headers"],
              json={"client_name": "Desk", "redirect_uris": ["http://127.0.0.1/cb"]})        # client registered
    f = flow()
    f.decide(f.request_id(), "deny")                                                         # consent denied
    body = f.connect()                                                                       # granted, issued
    body = f.refresh(body["refresh_token"]).json()                                           # refreshed
    f.exchange(f.code(), code_verifier="w" * 43)                                             # refused
    (connection,) = http.get("/oauth/connections", headers=f.person["headers"]).json()["connections"]
    bodies.append(json.dumps(connection))
    for response in (http.delete(f"/oauth/connections/{connection['id']}", headers=f.person["headers"]),
                     http.get("/oauth/admin/connections", headers=admin["headers"]),
                     http.post(f"/oauth/admin/clients/{connection['client']['id']}/block",
                               headers=admin["headers"]),                                    # client changed
                     http.delete(f"/oauth/connections/{body['access_token']}", headers=f.person["headers"]),
                     http.delete(f"/oauth/admin/connections/{body['refresh_token']}", headers=admin["headers"]),
                     http.post(f"/oauth/admin/clients/{body['access_token']}/block", headers=admin["headers"])):
        bodies.append(response.text + json.dumps(dict(response.headers)))
    g = flow(client_id=world.publish("https://two.example.test/c.json", redirect_uris=["https://two.example.test/cb"]),
             redirect_uri="https://two.example.test/cb")
    other = g.connect()
    accounts.delete_user(UUID(g.person["id"]), actor_id=UUID(admin["id"]))
    assert not live(world, other)

    sql.execute("SELECT DISTINCT event_type::text FROM public.auth_audit_log WHERE event_type::text LIKE 'oauth_%'")
    assert {row[0] for row in sql.fetchall()} == {
        "oauth_client_registered", "oauth_client_changed", "oauth_resource_changed", "oauth_consent_granted",
        "oauth_consent_denied", "oauth_token_issued", "oauth_token_refreshed", "oauth_access_revoked",
        "oauth_request_refused"}
    sql.execute("SELECT coalesce(string_agg(row_to_json(a)::text, ' '), '') FROM public.auth_audit_log a")
    audit_text = sql.fetchone()[0]
    sql.execute("SELECT coalesce(string_agg(row_to_json(a)::text, ' '), '') FROM public.audit_log a")
    # The "httpx*" logger is this test's own client announcing the URLs the test
    # built, three of which carry a token on purpose; it is not the server.
    logged = "\n".join(record.getMessage() + repr(record.args) for record in caplog.records
                       if not record.name.startswith("httpx"))
    haystack = audit_text + sql.fetchone()[0] + logged + " ".join(bodies)
    handled = set(world.secrets_seen)
    assert len(handled) >= 8 and all(len(value) >= 43 for value in handled)
    for secret in handled:
        assert secret not in haystack
        assert secret[-12:] not in audit_text
