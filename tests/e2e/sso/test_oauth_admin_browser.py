"""Connected applications, the administration tab and the automatic
revocations, in the isolated stack (CAT-360).

Real GoTrue, real database, real console in a real browser. A connection is
made the way a client makes one (authorization request, consent by the
person's own session, code redeemed with its verifier) and "ended" is judged
by what an MCP server would be told: ``POST /auth/introspect`` with the
connection's access token. That a running MCP server then stops within 30
seconds is tests/integration/test_mcp_gate_wire_pg.py.

Run as described in tests/e2e/sso/README.md.
"""

from __future__ import annotations

import os
import re
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from tests.e2e.sso.test_oauth_consent_browser import (  # noqa: F401  (fixtures)
    CLIENT, PASSWORD, RESOURCE, UI, Attempt, _request_id, app, page, person, resource,
)
from tests.e2e.sso.test_sso_flow import API, E, _reset_rate_limits, _sql, admin  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(os.environ.get("SSO_E2E") != "1", reason="needs the SSO E2E stack (SSO_E2E=1)")


def _session(email: str, password: str = PASSWORD) -> str:
    r = httpx.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _connect(email: str, client_id: str, scope: str = "read") -> dict:
    """What a client and its user do, without the browser."""
    attempt = Attempt(client_id, scope=scope)
    parked = httpx.get(attempt.url, follow_redirects=False)
    assert parked.status_code == 302, parked.text
    decided = httpx.post(f"{API}/oauth/consent/{_request_id(parked.headers['location'])}",
                         json={"decision": "approve"}, headers={"Authorization": f"Bearer {_session(email)}"})
    assert decided.status_code == 200, decided.text
    code = parse_qs(urlsplit(decided.json()["redirect_to"]).query)["code"][0]
    tokens = attempt.redeem(code)
    assert tokens.status_code == 200, tokens.text
    return {**tokens.json(), "client_id": client_id}


def _active(connection: dict) -> bool:
    r = httpx.post(f"{API}/auth/introspect", json={"resource": RESOURCE},
                   headers={"Authorization": f"Bearer {connection['access_token']}"})
    assert r.status_code == 200, r.text
    return r.json()["active"] is True


def _refresh(connection: dict) -> httpx.Response:
    return httpx.post(f"{API}/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": connection["refresh_token"],
        "client_id": connection["client_id"], "resource": RESOURCE})


def _sign_in(page, email: str, password: str = PASSWORD) -> None:
    page.goto(f"{UI}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name=re.compile(r"^Sign in$")).click()
    page.wait_for_url(lambda url: "/login" not in url)


def _reasons(email: str) -> list:
    return [row[0] for row in _sql(
        "SELECT g.revoked_reason FROM public.oauth_grants g JOIN public.users u ON u.id = g.user_id "
        "WHERE u.email = %s ORDER BY g.consented_at", (email,))]


# -- the person's own list ------------------------------------------------------------------

def test_a_person_sees_and_disconnects_their_application_in_settings(page, app, person):
    httpx.post(f"{CLIENT}/mock/name", json={"slug": app["slug"], "name": "Acme Notes"}).raise_for_status()
    connection = _connect(person, app["client_id"], scope="read write")
    assert _active(connection)
    _sign_in(page, person)
    page.goto(f"{UI}/settings")
    card = page.get_by_test_id("connected-applications")
    row = card.get_by_test_id("connection-row")
    row.wait_for()
    assert row.count() == 1
    client = row.get_by_test_id("connection-client")
    assert client.get_attribute("data-trust") == "verified"
    assert row.get_by_test_id("connection-client-identity").inner_text() == urlsplit(CLIENT).hostname
    assert row.get_by_test_id("connection-client-name").inner_text() == "Acme Notes"
    assert row.get_by_test_id("connection-server").inner_text() == "Catalyst (E2E)"
    assert row.get_by_test_id("connection-access").inner_text() == "Read and write"
    assert row.get_by_test_id("connection-last-used").inner_text() == "Today"
    assert connection["access_token"] not in page.content() and connection["refresh_token"] not in page.content()

    row.get_by_test_id("connection-disconnect").click()
    page.get_by_test_id("connection-disconnect-confirm").click()
    card.get_by_test_id("connections-empty").wait_for()
    assert not _active(connection)
    assert _refresh(connection).json()["error"] == "invalid_grant"
    assert _reasons(person) == ["user_revoked"]


def test_another_persons_connection_is_not_listed(page, app, person, admin):
    other = f"other-{uuid.uuid4().hex[:8]}@ssoe2e.example.com"
    from tests.e2e.sso.test_sso_flow import _create_password_user

    _create_password_user(admin, other)
    theirs = _connect(other, app["client_id"])
    _sign_in(page, person)
    page.goto(f"{UI}/settings")
    page.get_by_test_id("connections-empty").wait_for()
    assert _active(theirs)


# -- automatic revocation, through the real routes and the real GoTrue ---------------------------

def test_changing_the_password_ends_the_persons_connections(app, person):
    connection = _connect(person, app["client_id"])
    changed = httpx.post(f"{API}/auth/change-password", headers={"Authorization": f"Bearer {_session(person)}"},
                         json={"current_password": PASSWORD, "new_password": "Another-Pw-987654!"})
    assert changed.status_code == 200, changed.text
    assert not _active(connection)
    assert _refresh(connection).json()["error"] == "invalid_grant"
    assert _reasons(person) == ["password_changed"]
    _session(person, "Another-Pw-987654!")          # the new password really is the password


def test_an_administrators_password_reset_ends_the_persons_connections(app, person, admin):
    connection = _connect(person, app["client_id"])
    (user_id,) = _sql("SELECT id::text FROM public.users WHERE email = %s", (person,))[0]
    reset = admin.put(f"/users/{user_id}/password", json={"password": "Reset-Pw-13579!!"})
    assert reset.status_code == 200, reset.text
    assert not _active(connection)
    assert _reasons(person) == ["password_changed"]


def test_deactivating_a_person_ends_their_connections_for_good(app, person, admin):
    connection = _connect(person, app["client_id"])
    (user_id,) = _sql("SELECT id::text FROM public.users WHERE email = %s", (person,))[0]
    removed = admin.delete(f"/users/{user_id}")
    assert removed.status_code == 200, removed.text
    assert not _active(connection)
    assert _reasons(person) == ["user_deactivated"]
    assert admin.post(f"/users/{user_id}/activate").status_code == 200
    assert not _active(connection)                  # coming back does not bring the connection back
    assert _refresh(connection).json()["error"] == "invalid_grant"


# -- the administrator's tab ---------------------------------------------------------------------

def _open_admin_tab(page):
    _sign_in(page, E["E2E_ADMIN_EMAIL"], E["E2E_ADMIN_PASSWORD"])
    page.goto(f"{UI}/user-management")
    page.get_by_role("tab", name="MCP sign-in").click()
    panel = page.get_by_test_id("mcp-sign-in-admin")
    panel.wait_for()
    return panel


def test_an_administrator_disconnects_one_persons_application(page, app, person):
    connection = _connect(person, app["client_id"])
    panel = _open_admin_tab(page)
    row = panel.get_by_test_id("mcp-connection-row").filter(has_text=person)
    row.wait_for()
    assert row.get_by_test_id("connection-client").get_attribute("data-trust") == "verified"
    row.get_by_test_id("mcp-connection-revoke").click()
    page.get_by_test_id("mcp-confirm").click()
    row.wait_for(state="detached")
    assert not _active(connection)
    assert _reasons(person) == ["admin_revoked"]


def test_blocking_an_application_ends_its_connections_and_refuses_new_ones(page, app, person):
    connection = _connect(person, app["client_id"])
    (client_row_id,) = _sql("SELECT id::text FROM public.oauth_clients WHERE client_id = %s", (app["client_id"],))[0]
    panel = _open_admin_tab(page)
    row = panel.locator(f'[data-testid="mcp-client-row"][data-client="{client_row_id}"]')
    row.wait_for()
    assert row.get_attribute("data-blocked") == "false"
    row.get_by_test_id("mcp-client-block").click()
    page.get_by_test_id("mcp-confirm").click()
    panel.locator(f'[data-testid="mcp-client-row"][data-client="{client_row_id}"][data-blocked="true"]').wait_for()
    assert not _active(connection)
    assert _refresh(connection).json()["error"] == "invalid_grant"
    assert _reasons(person) == ["client_blocked"]
    again = httpx.get(Attempt(app["client_id"]).url, follow_redirects=False)
    assert again.status_code == 403 and "blocked" in again.text and "location" not in again.headers

    row.get_by_test_id("mcp-client-unblock").click()
    panel.locator(f'[data-testid="mcp-client-row"][data-client="{client_row_id}"][data-blocked="false"]').wait_for()
    assert not _active(connection)                  # unblocking brings nothing back
    assert _active(_connect(person, app["client_id"]))


def test_the_off_switch_refuses_sign_in_and_leaves_keys_working(page, app, person, admin):
    connection = _connect(person, app["client_id"])
    key = httpx.post(f"{API}/api-keys", headers={"Authorization": f"Bearer {_session(person)}"},
                     json={"name": "e2e", "expires_in_days": 1})
    assert key.status_code in (200, 201), key.text
    api_key = key.json()["api_key"]

    def with_key() -> int:
        return httpx.get(f"{API}/auth/me", headers={"X-API-Key": api_key}).status_code

    assert with_key() == 200
    panel = _open_admin_tab(page)
    switch = panel.get_by_test_id("mcp-enabled")
    assert switch.get_attribute("aria-checked") == "true"
    try:
        switch.click()
        page.get_by_test_id("mcp-confirm").click()
        panel.locator('[data-testid="mcp-enabled"][aria-checked="false"]').wait_for()
        page.wait_for_timeout(11_000)               # the API reads its switches at most every 10 s
        # Still there for web applications, whose switch is a separate one.
        assert httpx.get(f"{API}/.well-known/oauth-authorization-server").status_code == 200
        refused = httpx.get(Attempt(app["client_id"]).url, follow_redirects=False)
        assert refused.status_code == 404 and "location" not in refused.headers
        assert not _active(connection)
        assert _refresh(connection).status_code == 503      # not invalid_grant: the client keeps its connection
        assert with_key() == 200
        assert panel.get_by_test_id("mcp-dynamic-registration").is_disabled()

        switch.click()                              # back on: no confirmation needed
        panel.locator('[data-testid="mcp-enabled"][aria-checked="true"]').wait_for()
        page.wait_for_timeout(11_000)
        assert httpx.get(f"{API}/.well-known/oauth-authorization-server").status_code == 200
        assert _active(connection)                  # the connection was kept
    finally:
        assert admin.put("/oauth/admin/settings", json={"enabled": True}).status_code == 200
    assert with_key() == 200


def test_the_registration_switch_and_the_lifetimes_are_set_from_the_tab(page, admin):
    panel = _open_admin_tab(page)
    try:
        panel.get_by_test_id("mcp-dynamic-registration").click()
        panel.locator('[data-testid="mcp-dynamic-registration"][aria-checked="true"]').wait_for()
        assert admin.get("/oauth/admin/settings").json()["dynamic_registration"] is True

        panel.get_by_test_id("mcp-refresh-days").fill("120")        # longer than the overall limit
        panel.get_by_test_id("mcp-lifetime-problem").wait_for()
        assert panel.get_by_test_id("mcp-save-lifetimes").is_disabled()
        panel.get_by_test_id("mcp-refresh-days").fill("14")
        panel.get_by_test_id("mcp-max-days").fill("60")
        panel.get_by_test_id("mcp-save-lifetimes").click()
        # Saved when the tab has read the new values back: Save goes quiet again
        # and the fields hold what was stored.
        page.wait_for_function(
            "() => { const b = document.querySelector('[data-testid=mcp-save-lifetimes]');"
            " return b.disabled && !document.querySelector('[data-testid=mcp-lifetime-problem]')"
            " && document.querySelector('[data-testid=mcp-refresh-days]').value === '14'; }")
        for _ in range(20):
            stored = admin.get("/oauth/admin/settings").json()
            if (stored["refresh_days"], stored["max_days"]) == (14, 60):
                break
            page.wait_for_timeout(250)
        assert (stored["refresh_days"], stored["max_days"]) == (14, 60)
        page.reload()
        page.get_by_role("tab", name="MCP sign-in").click()
        assert page.get_by_test_id("mcp-refresh-days").input_value() == "14"
        assert page.get_by_test_id("mcp-max-days").input_value() == "60"
    finally:
        restored = admin.put("/oauth/admin/settings",
                             json={"dynamic_registration": False, "refresh_days": 30, "max_days": 90})
        assert restored.status_code == 200, restored.text


def test_someone_who_is_not_an_administrator_gets_none_of_it(person):
    headers = {"Authorization": f"Bearer {_session(person)}"}
    for method, path in (("GET", "/oauth/admin/connections"), ("GET", "/oauth/admin/settings"),
                         ("PUT", "/oauth/admin/settings"), ("POST", f"/oauth/admin/clients/{uuid.uuid4()}/block"),
                         ("DELETE", f"/oauth/admin/connections/{uuid.uuid4()}")):
        assert httpx.request(method, f"{API}{path}", headers=headers, json={"enabled": False}).status_code == 403
        assert httpx.request(method, f"{API}{path}", json={"enabled": False}).status_code == 401


def test_every_revocation_is_audited_without_a_token(app, person, admin):
    connection = _connect(person, app["client_id"])
    (grant_id,) = _sql("SELECT g.id::text FROM public.oauth_grants g JOIN public.users u ON u.id = g.user_id "
                       "WHERE u.email = %s", (person,))[0]
    assert admin.delete(f"/oauth/admin/connections/{grant_id}").status_code == 200
    rows = _sql("SELECT details::text FROM public.auth_audit_log WHERE event_type = 'oauth_access_revoked' "
                "AND details->>'grant_id' = %s", (grant_id,))
    assert len(rows) == 1 and '"reason": "admin_revoked"' in rows[0][0]
    everything = " ".join(r[0] for r in _sql(
        "SELECT row_to_json(a)::text FROM public.auth_audit_log a WHERE left(event_type::text, 6) = 'oauth_'"))
    for secret in (connection["access_token"], connection["refresh_token"]):
        assert secret not in everything and secret[-20:] not in everything
