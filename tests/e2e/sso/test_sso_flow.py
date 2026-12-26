"""Entra SSO end-to-end against the isolated stack + mock Entra IdP (CAT-303).

Prereqs (see tests/e2e/sso/README.md):
  tests/e2e/sso/stack.sh up && tests/e2e/sso/stack.sh tunnel & && tests/e2e/sso/stack.sh seed-admin
  mock:  python tests/e2e/sso/mock_entra.py 9900          (env from tests/e2e/sso/.env.e2e)
  api:   uvicorn api.main:app --port 8000                  (env from tests/e2e/sso/.env.e2e)
Run:     SSO_E2E=1 pytest tests/e2e/sso/test_sso_flow.py -v

Drives real HTTP: API /auth/sso/start -> mock authorize -> API callback -> /auth/sso/exchange,
with a cookie jar, exactly as a browser would (no JS).
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import psycopg2
import pytest
import redis

pytestmark = pytest.mark.skipif(os.environ.get("SSO_E2E") != "1", reason="needs the SSO E2E stack (SSO_E2E=1)")

ENV_FILE = Path(__file__).with_name(".env.e2e")
API = os.environ.get("SSO_E2E_API", "http://localhost:8000")
MOCK = os.environ.get("SSO_E2E_MOCK", "http://127.0.0.1:9900")
SLUG = "entra-e2e"


def _env() -> dict[str, str]:
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k] = v
    return out


E = _env() if ENV_FILE.exists() else {}


def _db():
    return psycopg2.connect(host="127.0.0.1", port=int(E.get("APP_DB_PORT", 55432)), dbname="supabase",
                            user="supabase", password=E.get("APP_DB_PASSWORD", ""))


def _sql(query: str, params: tuple = ()) -> list[tuple]:
    with _db() as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else []


def _admin_token() -> str:
    r = httpx.post(f"{API}/auth/login", json={"email": E["E2E_ADMIN_EMAIL"], "password": E["E2E_ADMIN_PASSWORD"]})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """The E2E Valkey is throwaway: clear per-IP sign-in limits so each test starts fresh."""
    redis.Redis(host="127.0.0.1", port=int(E.get("VALKEY_PORT", 56379))).flushdb()
    yield


@pytest.fixture(scope="module")
def admin() -> httpx.Client:
    return httpx.Client(base_url=API, headers={"Authorization": f"Bearer {_admin_token()}"}, timeout=20)


@pytest.fixture(scope="module")
def provider(admin: httpx.Client) -> dict:
    existing = [p for p in admin.get("/auth/sso/admin/providers").json()["providers"] if p["slug"] == SLUG]
    if existing:
        return existing[0]
    r = admin.post("/auth/sso/admin/providers", json={
        "slug": SLUG, "display_name": "Microsoft (E2E)", "tenant_id": E["MOCK_TENANT"],
        "client_id": E["MOCK_CLIENT_ID"], "client_secret": E["MOCK_CLIENT_SECRET"],
        "allowed_email_domains": ["ssoe2e.example.com"],
    })
    assert r.status_code == 201, r.text
    return r.json()


def _persona(**claims) -> None:
    if "upn" in claims:  # one address per persona unless a test says otherwise
        claims.setdefault("email", claims["upn"])
        claims.setdefault("preferred_username", claims["upn"])
    httpx.post(f"{MOCK}/mock/persona", json=claims).raise_for_status()


def _browser() -> httpx.Client:
    return httpx.Client(timeout=20, follow_redirects=False)


def _sign_in(return_to: str = "/", browser: httpx.Client | None = None) -> tuple[str, dict[str, list[str]]]:
    """Browser-like run. Returns (UI path, query) of the callback's redirect. Pass a browser to keep its cookies
    (the exchange code and link intent are bound to the browser that signed in)."""
    own = browser is None
    browser = browser or _browser()
    try:
        r = browser.get(f"{API}/auth/sso/start/{SLUG}", params={"returnTo": return_to})
        assert r.status_code in (302, 303, 307), r.text
        r = browser.get(r.headers["location"])  # mock auto-approves
        assert r.status_code == 302, r.text
        r = browser.get(r.headers["location"])  # API callback
        assert r.status_code in (302, 303, 307), r.text
        final = urlparse(r.headers["location"])
        return final.path, parse_qs(final.query)
    finally:
        if own:
            browser.close()


def _exchange(code: str, browser: httpx.Client) -> dict:
    r = browser.post(f"{API}/auth/sso/exchange", json={"code": code})
    assert r.status_code == 200, r.text
    return r.json()


def _sso_session(return_to: str = "/") -> dict:
    with _browser() as b:
        _, q = _sign_in(return_to, b)
        assert "code" in q, q
        return _exchange(q["code"][0], b)


def _oid() -> str:
    return str(uuid.uuid4())


# --------------------------------------------------------------------------- happy path


def test_providers_listed_publicly(provider):
    names = [p["slug"] for p in httpx.get(f"{API}/auth/sso/providers").json()["providers"]]
    assert SLUG in names


def test_authorize_request_shape(provider):
    _persona(oid=_oid(), upn="shape@ssoe2e.example.com", email="shape@ssoe2e.example.com", roles=["Catalyst.Viewer"])
    _sign_in()
    last = httpx.get(f"{MOCK}/mock/last").json()
    assert last["response_type"] == "code" and last["code_challenge_method"] == "S256"
    assert set(last["scope"].split()) >= {"openid", "profile", "email"}
    assert last["prompt"] == "select_account"
    assert last["redirect_uri"] == f"http://localhost:8000/auth/sso/callback/{SLUG}"


def test_jit_sign_in_creates_sso_only_user_with_mapped_group(provider):
    oid, email = _oid(), f"jit-{uuid.uuid4().hex[:6]}@ssoe2e.example.com"
    _persona(oid=oid, upn=email, email=email, preferred_username=email, roles=["Catalyst.DataEngineer"])
    with _browser() as b:
        path, q = _sign_in("/catalog", b)
        assert path == "/login/sso" and "code" in q, q
        session = _exchange(q["code"][0], b)
    assert session["access_token"] and session["refresh_token"] and session["return_to"] == "/catalog"
    me = httpx.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {session['access_token']}"})
    assert me.status_code == 200, me.text
    row = _sql("SELECT is_idp_managed, is_super_admin, role_id FROM public.users WHERE email=%s", (email,))
    assert row == [(True, False, None)]
    groups = _sql("""SELECT g.name, ug.added_via FROM public.user_groups ug JOIN public.groups g ON g.id=ug.group_id
                     JOIN public.users u ON u.id=ug.user_id WHERE u.email=%s""", (email,))
    assert [(n, v.startswith("idp:")) for n, v in groups] == [("Data Engineers", True)]
    assert _sql("SELECT count(*) FROM public.sso_sessions s JOIN public.users u ON u.id=s.user_id WHERE u.email=%s",
                (email,))[0][0] == 1


def test_code_is_single_use(provider):
    _persona(oid=_oid(), upn=f"once-{uuid.uuid4().hex[:6]}@ssoe2e.example.com", roles=["Catalyst.Viewer"])
    with _browser() as b:
        _, q = _sign_in(browser=b)
        _exchange(q["code"][0], b)
        assert b.post(f"{API}/auth/sso/exchange", json={"code": q["code"][0]}).status_code == 400


def test_code_bound_to_signing_browser(provider):
    """Login CSRF: a code lifted from one browser's redirect can't be redeemed in another."""
    _persona(oid=_oid(), upn=f"csrf-{uuid.uuid4().hex[:6]}@ssoe2e.example.com", roles=["Catalyst.Viewer"])
    with _browser() as attacker, _browser() as victim:
        _, q = _sign_in(browser=attacker)
        assert victim.post(f"{API}/auth/sso/exchange", json={"code": q["code"][0]}).status_code == 400
        assert attacker.post(f"{API}/auth/sso/exchange", json={"code": q["code"][0]}).status_code == 400  # burnt


def test_mapping_change_removes_managed_membership_next_sign_in(provider):
    oid, email = _oid(), f"remap-{uuid.uuid4().hex[:6]}@ssoe2e.example.com"
    _persona(oid=oid, upn=email, roles=["Catalyst.DataEngineer"])
    _sso_session()
    _persona(oid=oid, upn=email, roles=["Catalyst.Viewer"])
    _sso_session()
    groups = {n for (n,) in _sql("""SELECT g.name FROM public.user_groups ug JOIN public.groups g ON g.id=ug.group_id
                                   JOIN public.users u ON u.id=ug.user_id WHERE u.email=%s""", (email,))}
    assert groups == {"Viewers"}


# --------------------------------------------------------------------------- refusals


@pytest.mark.parametrize("mode,code", [
    ("wrong_aud", "token_invalid"), ("wrong_iss", "tenant_mismatch"), ("wrong_tid", "tenant_mismatch"),
    ("expired", "token_invalid"), ("wrong_nonce", "token_invalid"), ("alg_none", "token_invalid"),
    ("hs256", "token_invalid"), ("bad_signature", "token_invalid"),
    ("missing_oid", "token_invalid"),
])
def test_bad_tokens_refused(provider, mode, code):
    _persona(oid=_oid(), upn=f"bad-{mode}@ssoe2e.example.com", roles=["Catalyst.Viewer"], mode=mode)
    path, q = _sign_in()
    assert path == "/login" and q.get("sso_error") == [code], (mode, q)


def test_old_auth_time_accepted(provider):
    """Entra's auth_time is the last credential entry (can be days old with an existing Entra session)."""
    _persona(oid=_oid(), upn=f"oldauth-{uuid.uuid4().hex[:6]}@ssoe2e.example.com", roles=["Catalyst.Viewer"],
             mode="auth_time_old")
    assert _sso_session()["access_token"]


def test_unmapped_identity_gets_no_account(provider):
    email = f"nomap-{uuid.uuid4().hex[:6]}@ssoe2e.example.com"
    _persona(oid=_oid(), upn=email, email=email, roles=["Some.Other.Role"])
    path, q = _sign_in()
    assert q.get("sso_error") == ["not_allowed"]
    assert _sql("SELECT count(*) FROM public.users WHERE email=%s", (email,))[0][0] == 0


def test_unverified_domain_gets_no_account(provider):
    _persona(oid=_oid(), upn="mallory@evil.example", email="mallory@evil.example", xms_edov=False,
             roles=["Catalyst.Viewer"])
    assert _sign_in()[1].get("sso_error") == ["not_allowed"]


def test_state_tampering_refused(provider):
    _persona(oid=_oid(), upn="tamper@ssoe2e.example.com", roles=["Catalyst.Viewer"])
    with httpx.Client(timeout=20, follow_redirects=False) as browser:
        authorize = browser.get(f"{API}/auth/sso/start/{SLUG}").headers["location"]
        callback = httpx.get(authorize, follow_redirects=False).headers["location"]
        forged = callback.replace("state=", "state=x")
        r = browser.get(forged)
        assert parse_qs(urlparse(r.headers["location"]).query).get("sso_error") == ["state_invalid"]
        # a callback without the browser's state cookie (login CSRF) is refused too
        r2 = httpx.get(callback, follow_redirects=False)
        assert parse_qs(urlparse(r2.headers["location"]).query).get("sso_error") == ["state_invalid"]


@pytest.mark.parametrize("evil", ["//evil.example/x", "/\\evil.example", "https://evil.example/", "javascript:alert(1)"])
def test_return_to_open_redirect_blocked(provider, evil):
    _persona(oid=_oid(), upn=f"rt-{uuid.uuid4().hex[:6]}@ssoe2e.example.com", roles=["Catalyst.Viewer"])
    assert _sso_session(evil)["return_to"] == "/"


# --------------------------------------------------------------------------- linking + break-glass


def _create_password_user(admin: httpx.Client, email: str) -> None:
    r = httpx.post(f"{E['SUPABASE_URL']}/admin/users", json={"email": email, "password": "Pw-123456789!",
                   "email_confirm": True}, headers={"Authorization": f"Bearer {E['SUPABASE_SERVICE_KEY']}",
                                                    "apikey": E["SUPABASE_SERVICE_KEY"]})
    r.raise_for_status()
    _sql("INSERT INTO public.users (supabase_id, email, display_name) VALUES (%s, %s, 'Local')",
         (r.json()["id"], email))


def test_existing_email_never_auto_links_and_local_proof_links(admin, provider):
    email = f"local-{uuid.uuid4().hex[:6]}@ssoe2e.example.com"
    _create_password_user(admin, email)
    oid = _oid()
    _persona(oid=oid, upn=email, email=email, roles=["Catalyst.Viewer"])
    with _browser() as b:
        path, q = _sign_in(browser=b)
        assert path == "/login" and q.get("sso_link") == ["1"], q  # a flag only; the token is in a cookie
        assert _sql("SELECT count(*) FROM public.sso_identities WHERE subject=%s", (oid,))[0][0] == 0
        intent = b.get(f"{API}/auth/sso/link-intent")
        assert intent.status_code == 200 and intent.json()["email"] == email, intent.text
        # without the browser's cookie (e.g. a link sent to a victim) nothing links
        stranger = httpx.post(f"{API}/auth/login", json={"email": email, "password": "Pw-123456789!",
                                                         "sso_link_confirm": True})
        assert stranger.status_code == 200 and stranger.json().get("sso_linked") is False, stranger.text
        r = b.post(f"{API}/auth/login", json={"email": email, "password": "Pw-123456789!", "sso_link_confirm": True})
        assert r.status_code == 200 and r.json()["sso_linked"] is True, r.text
    assert _sql("SELECT linked_via FROM public.sso_identities WHERE subject=%s", (oid,)) == [("local_proof",)]
    assert "code" in _sign_in()[1]  # the next SSO sign-in lands directly


def test_break_glass_cannot_be_linked_and_password_login_still_works(provider):
    _persona(oid=_oid(), upn=E["E2E_ADMIN_EMAIL"], email=E["E2E_ADMIN_EMAIL"], roles=["Catalyst.Viewer"])
    path, q = _sign_in()
    assert q.get("sso_error") == ["not_allowed"], q
    assert httpx.post(f"{API}/auth/login", json={"email": E["E2E_ADMIN_EMAIL"],
                                                 "password": E["E2E_ADMIN_PASSWORD"]}).status_code == 200


def test_sso_only_user_cannot_set_password(provider):
    email = f"nopw-{uuid.uuid4().hex[:6]}@ssoe2e.example.com"
    _persona(oid=_oid(), upn=email, roles=["Catalyst.Viewer"])
    session = _sso_session()
    r = httpx.post(f"{API}/auth/change-password", headers={"Authorization": f"Bearer {session['access_token']}"},
                   json={"current_password": "x", "new_password": "Brand-new-pw-123!"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "sso_only_account", r.text


# --------------------------------------------------------------------------- sessions


def test_refresh_past_cap_refused(provider):
    email = f"cap-{uuid.uuid4().hex[:6]}@ssoe2e.example.com"
    _persona(oid=_oid(), upn=email, roles=["Catalyst.Viewer"])
    session = _sso_session()
    ok = httpx.post(f"{API}/auth/refresh", json={"refresh_token": session["refresh_token"]})
    assert ok.status_code == 200, ok.text
    _sql("""UPDATE public.sso_sessions SET expires_at = NOW() - INTERVAL '1 minute'
            WHERE user_id = (SELECT id FROM public.users WHERE email=%s)""", (email,))
    r = httpx.post(f"{API}/auth/refresh", json={"refresh_token": ok.json()["refresh_token"]})
    assert r.status_code == 401 and r.json()["detail"]["code"] == "sso_session_expired", r.text


def test_mapping_to_platform_administrators_refused(admin, provider):
    gid = _sql("SELECT id FROM public.groups WHERE name='Platform Administrators'")[0][0]
    r = admin.post(f"/auth/sso/admin/providers/{provider['id']}/mappings",
                   json={"claim_value": "Catalyst.PlatformAdmin", "group_id": str(gid)})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "mapping_escalation", r.text


def test_secret_never_returned(admin, provider):
    body = admin.get("/auth/sso/admin/providers").text
    assert E["MOCK_CLIENT_SECRET"] not in body


def test_start_is_rate_limited_per_ip(provider):
    codes = [httpx.get(f"{API}/auth/sso/start/{SLUG}", follow_redirects=False).status_code for _ in range(25)]
    assert 429 in codes and codes.index(429) >= 20, codes
