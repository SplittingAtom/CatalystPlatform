"""MCP sign-in consent in a real browser (Playwright + Chromium), CAT-356.

A stand-in client application (mock_client.py) sends the browser to the real
/oauth/authorize; the person signs in on the real login page, with a password
or through the mock Entra, lands on the console's consent page and decides.
The test then redeems the code at the real token endpoint, which proves the
request survived the round trip unchanged, PKCE included.

Needs everything test_sso_browser.py needs, plus:
    python tests/e2e/sso/mock_client.py 9910 &
Run: SSO_E2E=1 pytest tests/e2e/sso/test_oauth_consent_browser.py -v
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from tests.e2e.sso.test_sso_flow import (  # noqa: F401  (fixtures)
    API, E, _create_password_user, _persona, _reset_rate_limits, _sql, admin, provider,
)

pytestmark = pytest.mark.skipif(os.environ.get("SSO_E2E") != "1", reason="needs the SSO E2E stack (SSO_E2E=1)")
playwright_sync = pytest.importorskip("playwright.sync_api")

UI = os.environ.get("SSO_E2E_UI", "http://localhost:3000")
CLIENT = os.environ.get("SSO_E2E_CLIENT", "http://127.0.0.1:9910")
RESOURCE = f"{API}/mcp"
REDIRECT = f"{CLIENT}/callback"
PASSWORD = "Pw-123456789!"          # the one _create_password_user sets
MICROSOFT = re.compile(r"Sign in with Microsoft \(E2E\)")
CONSENT = re.compile(r"/oauth/consent\?request=")
BLOCKED = "An administrator has blocked this application"


@pytest.fixture()
def page():
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch()
        pg = browser.new_context().new_page()
        pg.set_default_timeout(30_000)
        yield pg
        browser.close()


@pytest.fixture(scope="module", autouse=True)
def resource(admin):
    # A PUT replaces the row. When the stack runs the real MCP server
    # (local_stack.py), the row carries that server's service account: keep it.
    existing = {row["slug"]: row for row in admin.get("/oauth/admin/resources").json()["resources"]}.get("catalyst-mcp", {})
    r = admin.put("/oauth/admin/resources/catalyst-mcp", json={
        "resource": RESOURCE, "display_name": "Catalyst (E2E)", "service_account_id": existing.get("service_account_id")})
    assert r.status_code == 200, r.text


@pytest.fixture()
def app():
    """A client application nobody has seen before, with its own address."""
    slug = f"app-{uuid.uuid4().hex[:10]}"
    httpx.post(f"{CLIENT}/mock/reset", json={}).raise_for_status()
    return {"slug": slug, "client_id": f"{CLIENT}/apps/{slug}.json"}


@pytest.fixture()
def person(admin):
    email = f"consent-{uuid.uuid4().hex[:8]}@ssoe2e.example.com"
    _create_password_user(admin, email)
    return email


class Attempt:
    """One authorization request, as a client builds it."""

    def __init__(self, client_id: str, scope: str = "read"):
        self.client_id, self.scope = client_id, scope
        self.state = secrets.token_urlsafe(16)
        self.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        self.url = f"{API}/oauth/authorize?" + urlencode({
            "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "scope": scope,
            "state": self.state, "code_challenge": challenge, "code_challenge_method": "S256", "resource": RESOURCE})

    def callback(self, page) -> dict[str, list[str]]:
        page.wait_for_url(re.compile(re.escape(REDIRECT)))
        query = parse_qs(urlsplit(page.url).query)
        assert query.get("state") == [self.state], "the state did not come back unchanged"
        assert query.get("iss") == [API]
        return query

    def redeem(self, code: str) -> httpx.Response:
        return httpx.post(f"{API}/oauth/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "client_id": self.client_id,
            "code_verifier": self.verifier, "resource": RESOURCE})


def _request_id(url: str) -> str:
    (value,) = parse_qs(urlsplit(url).query)["request"]
    return value


def _sign_in_with_password(page, email: str) -> None:
    page.wait_for_url(re.compile(r"/login\?returnTo="))
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name=re.compile(r"^Sign in$")).click()


def _to_consent(page, attempt: Attempt, email: str) -> None:
    page.goto(attempt.url)
    _sign_in_with_password(page, email)
    page.wait_for_url(CONSENT)
    page.get_by_test_id("consent-approve").wait_for()


# -- ac-1: through the login page and back, request unchanged -------------------------------

def test_password_sign_in_returns_to_the_same_request(page, app, person):
    attempt = Attempt(app["client_id"], scope="read write")
    page.goto(attempt.url)
    # The API parked the request and sent the browser to the console, which
    # has no session and hands over to the ordinary login page.
    page.wait_for_url(re.compile(r"/login\?returnTo="))
    return_to = parse_qs(urlsplit(page.url).query)["returnTo"][0]
    parked = _request_id(return_to)
    _sign_in_with_password(page, person)
    page.wait_for_url(CONSENT)
    assert _request_id(page.url) == parked
    page.get_by_test_id("consent-approve").wait_for()
    assert page.get_by_test_id("consent-user").inner_text() == person
    assert [li.get_attribute("data-scope") for li in page.get_by_test_id("consent-scope").locator("li").all()] == [
        "read", "write"]
    assert "Catalyst (E2E)" in page.get_by_test_id("consent-resource").inner_text()
    page.get_by_test_id("consent-approve").click()
    query = attempt.callback(page)
    # Redeeming with the original verifier proves nothing in the request changed.
    tokens = attempt.redeem(query["code"][0])
    assert tokens.status_code == 200, tokens.text
    assert tokens.json()["scope"] == "read write" and tokens.json()["access_token"].startswith("cmcp_at_")
    introspected = httpx.post(f"{API}/auth/introspect", json={"resource": RESOURCE},
                              headers={"Authorization": f"Bearer {tokens.json()['access_token']}"}).json()
    assert introspected["active"] is True and introspected["email"] == person


def test_entra_sign_in_returns_to_the_same_request(page, app, provider):
    email = f"consent-sso-{uuid.uuid4().hex[:8]}@ssoe2e.example.com"
    _persona(oid=str(uuid.uuid4()), upn=email, name="Consent Sso", roles=["Catalyst.DataScientist"])
    attempt = Attempt(app["client_id"])
    page.goto(attempt.url)
    page.wait_for_url(re.compile(r"/login\?returnTo="))
    parked = _request_id(parse_qs(urlsplit(page.url).query)["returnTo"][0])
    page.get_by_role("link", name=MICROSOFT).or_(page.get_by_role("button", name=MICROSOFT)).first.click()
    page.wait_for_url(CONSENT, timeout=45_000)
    assert _request_id(page.url) == parked
    page.get_by_test_id("consent-approve").wait_for()
    assert page.get_by_test_id("consent-user").inner_text() == email
    page.get_by_test_id("consent-approve").click()
    tokens = attempt.redeem(attempt.callback(page)["code"][0])
    assert tokens.status_code == 200, tokens.text
    assert tokens.json()["scope"] == "read"


# -- ac-2: what the page says about the application -----------------------------------------

def test_the_page_identifies_the_application_by_its_verified_address(page, app, person):
    claimed = "Catalyst Administrator Console"
    httpx.post(f"{CLIENT}/mock/name", json={"slug": app["slug"], "name": claimed}).raise_for_status()
    _to_consent(page, Attempt(app["client_id"]), person)
    card = page.get_by_test_id("consent-client")
    assert card.get_attribute("data-verified") == "true"
    # The identity is the host the metadata document was fetched from...
    assert page.get_by_test_id("consent-client-identity").inner_text() == "127.0.0.1"
    assert page.get_by_test_id("consent-client-address").inner_text() == app["client_id"]
    # ...and the name the application gives itself appears once, labelled as its own claim.
    assert claimed not in card.inner_text()
    name = page.get_by_test_id("consent-client-name")
    assert name.inner_text() == claimed
    assert page.get_by_text(claimed, exact=False).count() == 1
    assert "Chosen by the application, not checked." in page.locator("dl").inner_text()
    # Where the person will be sent back to.
    host = urlsplit(REDIRECT).netloc
    assert page.get_by_test_id("consent-redirect").inner_text() == f"An application on this computer ({host})"


def test_a_client_without_a_verified_address_is_shown_as_unverified(page, admin, person):
    created = admin.post("/oauth/admin/clients", json={"client_name": "Claude Code", "redirect_uris": [REDIRECT]})
    assert created.status_code == 201, created.text
    _to_consent(page, Attempt(created.json()["client_id"]), person)
    card = page.get_by_test_id("consent-client")
    assert card.get_attribute("data-verified") == "false"
    assert "Claude Code" not in card.inner_text()
    assert page.get_by_test_id("consent-client-identity").inner_text() == "An application added by your administrator"
    assert page.get_by_test_id("consent-client-address").count() == 0
    assert page.get_by_test_id("consent-client-name").inner_text() == "Claude Code"


def test_markup_in_a_claimed_name_is_shown_as_text(page, app, person):
    httpx.post(f"{CLIENT}/mock/name", json={"slug": app["slug"],
               "name": "<img src=x onerror=\"document.title='pwned'\">Acme"}).raise_for_status()
    _to_consent(page, Attempt(app["client_id"]), person)
    assert page.get_by_test_id("consent-client-name").inner_text().startswith("<img src=x")
    assert page.title() != "pwned" and page.locator("dl img").count() == 0


# -- ac-3: declining ------------------------------------------------------------------------

def test_declining_returns_access_denied_to_the_client(page, app, person):
    attempt = Attempt(app["client_id"])
    _to_consent(page, attempt, person)
    page.get_by_test_id("consent-deny").click()
    query = attempt.callback(page)
    assert query["error"] == ["access_denied"] and "code" not in query
    # Nothing was granted: asking again shows the question again.
    again = Attempt(app["client_id"])
    page.goto(again.url)
    page.wait_for_url(CONSENT)
    page.get_by_test_id("consent-approve").wait_for()


# -- ac-4: remembered consent ---------------------------------------------------------------

def test_consent_is_remembered_and_a_wider_scope_asks_again(page, app, person):
    first = Attempt(app["client_id"], scope="read")
    _to_consent(page, first, person)
    page.get_by_test_id("consent-approve").click()
    assert first.redeem(first.callback(page)["code"][0]).status_code == 200

    # Same person, application, server and access: straight back, no question.
    second = Attempt(app["client_id"], scope="read")
    page.goto(second.url)
    tokens = second.redeem(second.callback(page)["code"][0])
    assert tokens.status_code == 200 and tokens.json()["scope"] == "read"

    # More access than was allowed: the page asks, and marks what is new.
    wider = Attempt(app["client_id"], scope="read write")
    page.goto(wider.url)
    page.wait_for_url(CONSENT)
    page.get_by_test_id("consent-approve").wait_for()
    scope = page.get_by_test_id("consent-scope")
    assert "New" in scope.locator("li[data-scope=write]").inner_text()
    assert "New" not in scope.locator("li[data-scope=read]").inner_text()
    page.get_by_test_id("consent-approve").click()
    assert wider.redeem(wider.callback(page)["code"][0]).json()["scope"] == "read write"

    # The application was new to this install: that is audited, once, with ids only.
    seen = _sql("SELECT a.details::text FROM public.auth_audit_log a JOIN public.oauth_clients c "
                "ON a.details->>'oauth_client_id' = c.id::text "
                "WHERE a.event_type::text = 'oauth_client_registered' AND c.client_id = %s", (app["client_id"],))
    assert len(seen) == 1, seen
    assert app["client_id"] not in seen[0][0] and "Example" not in seen[0][0]

    # Another application is asked for on its own.
    other = Attempt(f"{CLIENT}/apps/app-{uuid.uuid4().hex[:10]}.json", scope="read")
    page.goto(other.url)
    page.wait_for_url(CONSENT)
    page.get_by_test_id("consent-approve").wait_for()


def test_a_request_can_be_decided_once(page, app, person):
    attempt = Attempt(app["client_id"])
    _to_consent(page, attempt, person)
    consent_url = page.url
    page.get_by_test_id("consent-approve").click()
    attempt.callback(page)
    page.goto(consent_url)      # back button, or a copied link
    error = page.get_by_test_id("consent-error")
    error.wait_for()
    assert error.get_attribute("data-code") == "request_expired"
    assert page.get_by_test_id("consent-approve").count() == 0


# -- ac-5: a blocked client -----------------------------------------------------------------

def _block(client_id: str) -> None:
    _sql("UPDATE public.oauth_clients SET blocked = TRUE, blocked_at = now() WHERE client_id = %s", (client_id,))
    assert _sql("SELECT blocked FROM public.oauth_clients WHERE client_id = %s", (client_id,)) == [(True,)]


def test_a_blocked_client_is_refused_with_a_clear_message(page, app, person):
    # Seen once, so that there is a client to block.
    _to_consent(page, Attempt(app["client_id"]), person)
    _block(app["client_id"])
    blocked = Attempt(app["client_id"])
    response = page.goto(blocked.url)
    # Refused at the first step, on a page of the API's own: no redirect to the client.
    assert response.status == 403 and urlsplit(page.url).path == "/oauth/authorize"
    assert BLOCKED in page.inner_text("body")
    assert httpx.get(f"{CLIENT}/mock/last").json() == {}


def test_a_client_blocked_while_the_person_is_deciding_cannot_be_approved(page, app, person):
    attempt = Attempt(app["client_id"])
    _to_consent(page, attempt, person)
    _block(app["client_id"])
    page.get_by_test_id("consent-approve").click()
    error = page.get_by_test_id("consent-error")
    error.wait_for()
    assert error.get_attribute("data-code") == "client_blocked" and BLOCKED.split(" this")[0] in error.inner_text()
    assert httpx.get(f"{CLIENT}/mock/last").json() == {}
    page.reload()
    page.get_by_test_id("consent-error").wait_for()
    assert page.get_by_test_id("consent-approve").count() == 0


# -- the page itself ------------------------------------------------------------------------

def test_an_unknown_or_malformed_request_shows_a_plain_error(page, person):
    page.goto(f"{UI}/login")
    page.get_by_label("Email").fill(person)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name=re.compile(r"^Sign in$")).click()
    page.wait_for_url(lambda url: "/login" not in url)
    for request, code in ((secrets.token_urlsafe(32), "request_expired"), ("../../auth/me", "invalid_request"),
                          ("", "invalid_request")):
        page.goto(f"{UI}/oauth/consent?request={request}")
        error = page.get_by_test_id("consent-error")
        error.wait_for()
        assert error.get_attribute("data-code") == code
        assert page.get_by_test_id("consent-approve").count() == 0


def test_no_code_token_or_verifier_is_in_the_audit_log(page, app, person):
    attempt = Attempt(app["client_id"], scope="read write")
    _to_consent(page, attempt, person)
    page.get_by_test_id("consent-approve").click()
    code = attempt.callback(page)["code"][0]
    tokens = attempt.redeem(code).json()
    rows = _sql("SELECT details::text FROM public.auth_audit_log WHERE event_type::text LIKE 'oauth%%'")
    assert len(rows) >= 3
    text = " ".join(r[0] or "" for r in rows)
    for secret in (code, tokens["access_token"], tokens["refresh_token"], attempt.verifier, attempt.state):
        assert secret not in text
    assert "cmcp_" not in text


def test_the_consent_page_cannot_be_framed():
    response = httpx.get(f"{UI}/oauth/consent?request={secrets.token_urlsafe(32)}")
    assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
