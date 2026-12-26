"""Entra SSO in a real browser (Playwright + Chromium) against the local UI/API + mock IdP (CAT-303).

Needs everything from test_sso_flow.py plus the UI:
  cd ui && NEXT_PUBLIC_API_URL=http://localhost:8000 NEXT_PUBLIC_SUPABASE_URL=http://localhost:8000 \
     NEXT_PUBLIC_SUPABASE_ANON_KEY=$SUPABASE_ANON_KEY npx next dev -p 3000
Run: SSO_E2E=1 pytest tests/e2e/sso/test_sso_browser.py -v
"""

from __future__ import annotations

import os
import re
import uuid

import httpx
import pytest

from tests.e2e.sso.test_sso_flow import (  # noqa: F401  (fixtures)
    E, SLUG, _create_password_user, _persona, _reset_rate_limits, _sql, admin, provider,
)

pytestmark = pytest.mark.skipif(os.environ.get("SSO_E2E") != "1", reason="needs the SSO E2E stack (SSO_E2E=1)")
playwright_sync = pytest.importorskip("playwright.sync_api")

UI = os.environ.get("SSO_E2E_UI", "http://localhost:3000")
BUTTON = re.compile(r"Sign in with Microsoft \(E2E\)")


@pytest.fixture()
def page():
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context()
        pg = ctx.new_page()
        pg.set_default_timeout(30_000)
        yield pg
        browser.close()


def _email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6]}@ssoe2e.example.com"


def test_button_signs_in_new_user_and_lands_in_app(page, provider):
    email = _email("browser")
    _persona(oid=str(uuid.uuid4()), upn=email, name="Browser User", roles=["Catalyst.DataScientist"])
    page.goto(f"{UI}/login")
    page.get_by_role("link", name=BUTTON).or_(page.get_by_role("button", name=BUTTON)).first.click()
    page.wait_for_url(lambda url: "/login" not in url, timeout=45_000)
    token = [c for c in page.context.cookies() if c["name"] == "catalyst_token"]
    assert token, "shared session cookie not set"
    me = httpx.get("http://localhost:8000/auth/me", headers={"Authorization": f"Bearer {token[0]['value']}"})
    assert me.status_code == 200 and me.json()["email"] == email, me.text


def test_refusal_shows_plain_message(page, provider):
    _persona(oid=str(uuid.uuid4()), upn=_email("refused"), roles=["Not.Mapped"])
    page.goto(f"{UI}/login")
    page.get_by_role("link", name=BUTTON).or_(page.get_by_role("button", name=BUTTON)).first.click()
    page.wait_for_url(re.compile(r"/login\?.*sso_error=not_allowed"))
    page.get_by_text(re.compile(r"isn't set up to sign in here", re.I)).first.wait_for()
    assert "not_allowed" not in page.locator("body").inner_text()  # never echo raw codes


def test_link_flow_requires_confirmation_and_links(page, admin, provider):
    email = _email("linker")
    _create_password_user(admin, email)
    oid = str(uuid.uuid4())
    _persona(oid=oid, upn=email, roles=["Catalyst.Viewer"])
    page.goto(f"{UI}/login")
    page.get_by_role("link", name=BUTTON).or_(page.get_by_role("button", name=BUTTON)).first.click()
    page.wait_for_url(re.compile(r"/login\?.*sso_link=1"))
    page.get_by_text(email).first.wait_for()  # banner names the exact Microsoft account
    page.locator("input[type=email], input[name=email]").first.fill(email)
    page.locator("input[type=password]").first.fill("Pw-123456789!")
    page.get_by_role("checkbox").first.check()
    page.locator("form button[type=submit]").first.click()
    page.wait_for_url(lambda url: "/login" not in url, timeout=45_000)
    assert _sql("SELECT linked_via FROM public.sso_identities WHERE subject=%s", (oid,)) == [("local_proof",)]


def test_foundry_style_absolute_return_to(page, provider):
    _persona(oid=str(uuid.uuid4()), upn=_email("foundry"), roles=["Catalyst.Viewer"])
    target = "http://localhost:3001/projects?from=sso"
    page.route("http://localhost:3001/**", lambda route: route.fulfill(status=200, body="foundry stub"))
    page.goto(f"{UI}/login?returnTo={httpx.QueryParams({'x': target})['x']}")
    page.get_by_role("link", name=BUTTON).or_(page.get_by_role("button", name=BUTTON)).first.click()
    page.wait_for_url(target, timeout=45_000)


def test_admin_sees_provider_in_user_management(page, provider):
    page.goto(f"{UI}/login")
    page.locator("input[type=email], input[name=email]").first.fill(E["E2E_ADMIN_EMAIL"])
    page.locator("input[type=password]").first.fill(E["E2E_ADMIN_PASSWORD"])
    page.locator("form button[type=submit]").first.click()
    page.wait_for_url(lambda url: "/login" not in url, timeout=45_000)
    page.goto(f"{UI}/user-management")
    page.get_by_role("tab", name=re.compile("Single sign-on", re.I)).click()
    page.get_by_text("Microsoft (E2E)").first.wait_for()
    page.get_by_text(re.compile(rf"/auth/sso/callback/{SLUG}")).first.wait_for()  # redirect URI shown
