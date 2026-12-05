"""HTTP contract: start -> callback -> exchange, state tamper/replay, kill switch,
refresh cap, SSO-only password guards, login link token, admin refusals."""

from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_user
from api.middleware.permissions import require_super_admin
from api.routes import auth as auth_routes
from api.routes import sso, sso_admin, sso_common
from core.identity.types import SessionResult, TokenStatus, TokenValidation
from core.sso.one_time import MemoryKeyValue
from models.auth import CurrentUser, PermissionMatrix

from .helpers import (
    PROVIDER_ID, FakeBridge, FakeStore, MockEntra, base_claims, make_config, make_provider, make_user, mint,
)

GROUP_DE = "b0000001-0000-0000-0000-000000000002"
UI = "https://catalyst.atom.splittingatom.io"


class Env:
    def __init__(self, monkeypatch, **config_env):
        self.config = make_config(**config_env)
        self.store = FakeStore(make_provider())
        self.store.mappings.append((PROVIDER_ID, "Catalyst.DataEngineer", GROUP_DE))
        self.bridge = FakeBridge()
        self.entra = MockEntra()
        self.kv = MemoryKeyValue()
        cache = self.entra.cache()
        monkeypatch.setattr(sso, "is_auth_enabled", lambda: True)
        monkeypatch.setattr(auth_routes, "is_auth_enabled", lambda: True)
        monkeypatch.setattr(auth_routes, "get_app_db_uri", lambda: "postgresql://unused")
        monkeypatch.setattr(sso_common, "get_config", lambda: self.config)
        monkeypatch.setattr(sso_common, "get_repo", lambda: self.store)
        monkeypatch.setattr(sso_common, "get_bridge", lambda: self.bridge)
        monkeypatch.setattr(sso_common, "get_cache", lambda: cache)
        monkeypatch.setattr(sso_common, "get_key_value", lambda: self.kv)
        monkeypatch.setattr("core.sso.sign_in.default_token_decoder", FakeBridge.decode)
        sso_common._limiters.clear()
        app = FastAPI()
        app.include_router(sso.router)
        app.include_router(sso_admin.router)
        app.include_router(auth_routes.router)
        self.app = app
        self.client = TestClient(app, base_url="https://testserver", follow_redirects=False)

    def start(self, return_to="https://foundry.atom.splittingatom.io/p/1"):
        resp = self.client.get("/auth/sso/start/entra", params={"returnTo": return_to})
        assert resp.status_code == 302, resp.text
        query = {k: v[0] for k, v in parse_qs(urlsplit(resp.headers["location"]).query).items()}
        return resp, query

    def callback(self, state, code="the-code", **extra):
        return self.client.get("/auth/sso/callback/entra", params={"code": code, "state": state, **extra})


def _redirect_params(resp):
    location = resp.headers["location"]
    return location, {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


@pytest.fixture
def env(monkeypatch):
    return Env(monkeypatch)


def test_providers_list(env):
    assert env.client.get("/auth/sso/providers").json() == {
        "providers": [{"slug": "entra", "display_name": "Microsoft"}]}


def test_kill_switch_hides_and_refuses(monkeypatch):
    env = Env(monkeypatch, SSO_ENABLED="false")
    assert env.client.get("/auth/sso/providers").json() == {"providers": []}
    resp = env.client.get("/auth/sso/start/entra")
    assert _redirect_params(resp)[1] == {"sso_error": "sso_disabled"}
    assert env.client.post("/auth/sso/exchange", json={"code": "x"}).status_code == 404


def test_start_sets_sealed_host_cookie_and_pkce(env):
    resp, query = env.start()
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith("__Host-catalyst-sso=") and "HttpOnly" in cookie and "Secure" in cookie
    assert "samesite=lax" in cookie.lower() and "Path=/" in cookie
    assert query["code_challenge_method"] == "S256" and query["redirect_uri"].endswith("/auth/sso/callback/entra")


def test_start_without_encryption_key_is_503(monkeypatch):
    env = Env(monkeypatch, SSO_ENCRYPTION_KEY="")
    assert env.client.get("/auth/sso/start/entra").status_code == 503


def test_full_flow_jit_then_single_use_exchange(env):
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    resp = env.callback(query["state"])
    location, params = _redirect_params(resp)
    assert location.startswith(f"{UI}/login/sso?") and params["code"]
    body = env.client.post("/auth/sso/exchange", json={"code": params["code"]}).json()
    assert body["access_token"] and body["refresh_token"]
    assert body["return_to"] == "https://foundry.atom.splittingatom.io/p/1"
    again = env.client.post("/auth/sso/exchange", json={"code": params["code"]})
    assert again.status_code == 400 and again.json()["detail"]["code"] == "invalid_code"
    assert ("login_success", {"method": "sso", "provider_id": PROVIDER_ID}) in env.store.audits


def test_evil_return_to_lands_on_root(env):
    _, query = env.start(return_to="//evil.example")
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    _, params = _redirect_params(env.callback(query["state"]))
    body = env.client.post("/auth/sso/exchange", json={"code": params["code"]}).json()
    assert body["return_to"] == "/"


def test_tampered_state_refused(env):
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    _, params = _redirect_params(env.callback(query["state"] + "x"))
    assert params == {"sso_error": "state_invalid"}
    assert env.store.audits[-1] == ("login_failure", {"method": "sso", "reason": "state_invalid",
                                                       "provider_id": PROVIDER_ID})


def test_missing_cookie_refused(env):
    _, query = env.start()
    env.client.cookies.clear()
    assert _redirect_params(env.callback(query["state"]))[1] == {"sso_error": "state_invalid"}


def test_replayed_state_refused(env):
    resp, query = env.start()
    sealed = resp.cookies.get("__Host-catalyst-sso")
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    assert "/login/sso?" in env.callback(query["state"]).headers["location"]
    env.client.cookies.set("__Host-catalyst-sso", sealed)  # attacker replays cookie + URL
    assert _redirect_params(env.callback(query["state"]))[1] == {"sso_error": "state_invalid"}


def test_wrong_nonce_reaches_browser_as_token_invalid(env):
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce="not-the-nonce"))
    assert _redirect_params(env.callback(query["state"]))[1] == {"sso_error": "token_invalid"}


def test_rfc9207_iss_mismatch_refused(env):
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    resp = env.callback(query["state"], iss="https://login.microsoftonline.com/other/v2.0")
    assert _redirect_params(resp)[1] == {"sso_error": "tenant_mismatch"}


def test_unmapped_identity_is_not_allowed_and_no_user(env):
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"], roles=["Nope"]))
    assert _redirect_params(env.callback(query["state"]))[1] == {"sso_error": "not_allowed"}
    assert not env.store.users


def _login_provider(monkeypatch, subject):
    class Provider:
        async def password_login(self, email, password):
            return SessionResult(status_code=200, body={"access_token": "a", "user": {"id": subject}},
                                 subject=subject)

    monkeypatch.setattr(auth_routes, "get_identity_provider", lambda: Provider())
    monkeypatch.setattr(auth_routes, "_log_login_audit", lambda **kw: None)


def _to_link_required(env):
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    resp = env.callback(query["state"])
    location, params = _redirect_params(resp)
    return resp, location, params


def test_link_required_keeps_token_out_of_url_and_shows_intent(env):
    env.store.add_user(make_user())
    resp, location, params = _to_link_required(env)
    assert location == f"{UI}/login?sso_link=1"
    cookie = [h for h in resp.headers.get_list("set-cookie") if h.startswith("__Host-catalyst-sso-link=")]
    assert cookie and "HttpOnly" in cookie[0] and "Secure" in cookie[0]
    intent = env.client.get("/auth/sso/link-intent").json()
    assert intent == {"provider_name": "Microsoft", "email": "alice@contoso.com"}


def test_link_requires_confirmation_then_links(env, monkeypatch):
    user = env.store.add_user(make_user())
    _to_link_required(env)
    _login_provider(monkeypatch, user.supabase_id)
    resp = env.client.post("/auth/login", json={"email": user.email, "password": "pw-long-enough",
                                                "sso_link_confirm": True})
    assert resp.status_code == 200 and resp.json()["sso_linked"] is True
    assert env.store.identities[(PROVIDER_ID, "oid-alice")]["linked_via"] == "local_proof"
    assert env.client.get("/auth/sso/link-intent").status_code == 404  # consumed


def test_login_without_confirmation_discards_intent(env, monkeypatch):
    user = env.store.add_user(make_user())
    _to_link_required(env)
    _login_provider(monkeypatch, user.supabase_id)
    body = env.client.post("/auth/login", json={"email": user.email, "password": "x"}).json()
    assert body["sso_linked"] is False and not env.store.identities
    assert not [k for k in env.kv._data if k.startswith("sso:link:")]


def test_link_token_in_body_is_ignored(env, monkeypatch):
    user = env.store.add_user(make_user())
    _to_link_required(env)
    env.client.cookies.clear()  # another browser: only the URL/body could carry a token
    _login_provider(monkeypatch, user.supabase_id)
    body = env.client.post("/auth/login", json={"email": user.email, "password": "x", "sso_link_confirm": True,
                                                "sso_link_token": "anything"}).json()
    assert body["sso_linked"] is False and not env.store.identities


def test_link_token_used_by_another_user_is_discarded(env, monkeypatch):
    user = env.store.add_user(make_user())
    other = env.store.add_user(make_user(email="bob@contoso.com"))
    _to_link_required(env)
    _login_provider(monkeypatch, other.supabase_id)
    body = env.client.post("/auth/login", json={"email": other.email, "password": "x",
                                                "sso_link_confirm": True}).json()
    assert body["sso_linked"] is False and not env.store.identities
    assert not [k for k in env.kv._data if k.startswith("sso:link:")]  # token consumed
    assert user.id not in {r["user_id"] for r in env.store.identities.values()}


def test_discard_link_intent(env):
    env.store.add_user(make_user())
    _to_link_required(env)
    assert env.client.delete("/auth/sso/link-intent").status_code == 200
    assert not [k for k in env.kv._data if k.startswith("sso:link:")]


def test_unverified_address_gets_not_allowed_not_link(env):
    env.store.add_user(make_user(email="eve@fabrikam.com"))
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"], upn="eve@fabrikam.com"))
    assert _redirect_params(env.callback(query["state"]))[1] == {"sso_error": "not_allowed"}


def test_exchange_from_another_browser_is_refused(env):
    """Login CSRF: the attacker's code is useless without the binding cookie (and dies)."""
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    _, params = _redirect_params(env.callback(query["state"]))
    victim = TestClient(env.app, base_url="https://testserver", follow_redirects=False)
    resp = victim.post("/auth/sso/exchange", json={"code": params["code"]})
    assert resp.status_code == 400 and resp.json()["detail"]["code"] == "invalid_code"
    again = env.client.post("/auth/sso/exchange", json={"code": params["code"]})
    assert again.status_code == 400  # consumed by the failed attempt


def test_exchange_cookie_set_at_callback_and_cleared(env):
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    resp = env.callback(query["state"])
    cookie = [h for h in resp.headers.get_list("set-cookie") if h.startswith("__Host-catalyst-sso-x=")]
    assert cookie and "Max-Age=120" in cookie[0] and "HttpOnly" in cookie[0]
    code = _redirect_params(resp)[1]["code"]
    done = env.client.post("/auth/sso/exchange", json={"code": code})
    assert done.status_code == 200
    assert any(h.startswith("__Host-catalyst-sso-x=") and "Max-Age=0" in h
               for h in done.headers.get_list("set-cookie"))


def test_callback_unexpected_error_redirects(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db exploded with secrets")

    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    monkeypatch.setattr(env.store, "find_identity_user_id", boom)
    resp = env.callback(query["state"])
    assert resp.status_code == 302
    assert _redirect_params(resp)[1] == {"sso_error": "provider_unavailable"}


def _refresh_env(env, monkeypatch, session_id):
    class Provider:
        async def refresh_session(self, token):
            return SessionResult(status_code=200, body={"access_token": "new-at", "refresh_token": "r2"})

        def validate_token(self, token):
            return TokenValidation(status=TokenStatus.ACTIVE, subject="s", claims={"session_id": session_id})

    monkeypatch.setattr(auth_routes, "get_identity_provider", lambda: Provider())


def test_refresh_past_cap_refused_and_session_purged(env, monkeypatch):
    from datetime import timedelta

    from .helpers import utcnow

    env.store.insert_session(session_id="sess-1", provider_id=PROVIDER_ID, user_id="u", mfa_satisfied=False,
                             acrs=[], amr=[], auth_time=None, expires_at=utcnow() - timedelta(minutes=1))
    _refresh_env(env, monkeypatch, "sess-1")
    resp = env.client.post("/auth/refresh", json={"refresh_token": "r1"})
    assert resp.status_code == 401 and resp.json()["detail"]["code"] == "sso_session_expired"
    assert env.store.purged[-1][0] == "session" and "sess-1" not in env.store.sessions


def test_refresh_fails_closed_when_check_errors(env, monkeypatch):
    import core.sso.sessions as sessions

    def boom(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(sessions, "enforce_refresh", boom)
    _refresh_env(env, monkeypatch, "sess-3")
    resp = env.client.post("/auth/refresh", json={"refresh_token": "r1"})
    assert resp.status_code == 503 and resp.json()["detail"]["code"] == "sso_check_unavailable"
    assert resp.headers.get("retry-after") == "5"


def test_refresh_within_cap_and_password_sessions_pass(env, monkeypatch):
    from datetime import timedelta

    from .helpers import utcnow

    env.store.insert_session(session_id="sess-2", provider_id=PROVIDER_ID, user_id="u", mfa_satisfied=False,
                             acrs=[], amr=[], auth_time=None, expires_at=utcnow() + timedelta(hours=1))
    _refresh_env(env, monkeypatch, "sess-2")
    assert env.client.post("/auth/refresh", json={"refresh_token": "r1"}).status_code == 200
    _refresh_env(env, monkeypatch, "password-session")
    assert env.client.post("/auth/refresh", json={"refresh_token": "r1"}).status_code == 200


def test_refresh_refused_under_kill_switch(monkeypatch):
    env = Env(monkeypatch, SSO_ENABLED="false")
    env.store.insert_session(session_id="sess-3", provider_id=PROVIDER_ID, user_id="u", mfa_satisfied=False,
                             acrs=[], amr=[], auth_time=None, expires_at=None)
    _refresh_env(env, monkeypatch, "sess-3")
    assert env.client.post("/auth/refresh", json={"refresh_token": "r1"}).status_code == 401


def _as_user(env, user):
    current = CurrentUser(id=UUID(user.id), supabase_id=UUID(user.supabase_id), email=user.email,
                          is_super_admin=False, effective_permissions=PermissionMatrix())
    env.app.dependency_overrides[get_current_user] = lambda: current
    env.app.dependency_overrides[require_super_admin] = lambda: current


def test_sso_only_user_cannot_change_password(env):
    user = env.store.add_user(make_user(is_idp_managed=True))
    _as_user(env, user)
    resp = env.client.post("/auth/change-password", json={"current_password": "x", "new_password": "y" * 12})
    assert resp.status_code == 403 and resp.json()["detail"]["code"] == "sso_only_account"


def test_admin_create_refuses_multi_tenant(env):
    _as_user(env, env.store.add_user(make_user(is_super_admin=True)))
    resp = env.client.post("/auth/sso/admin/providers", json={
        "slug": "entra2", "display_name": "M", "tenant_id": "common", "client_id": "c", "client_secret": "s"})
    assert resp.status_code == 400 and resp.json()["detail"]["code"] == "multi_tenant_issuer"


def test_admin_create_without_key_is_409(monkeypatch):
    env = Env(monkeypatch, SSO_ENCRYPTION_KEY="")
    _as_user(env, env.store.add_user(make_user(is_super_admin=True)))
    resp = env.client.post("/auth/sso/admin/providers", json={
        "slug": "entra2", "display_name": "M", "tenant_id": "11111111-2222-4333-8444-555555555555",
        "client_id": "c", "client_secret": "s"})
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "encryption_key_missing"


@pytest.mark.parametrize("group_id,escalating", [
    ("b0000001-0000-0000-0000-000000000001", False),   # Platform Administrators
    ("c0000000-0000-4000-8000-000000000009", True),    # grants user_management contributor/admin
])
def test_mapping_escalation_refused(env, group_id, escalating):
    if escalating:
        env.store.escalating.add(group_id)
    _as_user(env, env.store.add_user(make_user(is_super_admin=True)))
    resp = env.client.post(f"/auth/sso/admin/providers/{PROVIDER_ID}/mappings",
                           json={"claim_value": "Catalyst.PlatformAdmin", "group_id": group_id})
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "mapping_escalation"


def test_admin_list_never_returns_secret(env):
    _as_user(env, env.store.add_user(make_user(is_super_admin=True)))
    body = env.client.get("/auth/sso/admin/providers").json()
    [provider] = body["providers"]
    assert provider["client_secret_set"] is True and "client_secret" not in provider
    assert "client_secret_enc" not in provider and "s3cr3t" not in str(body)
    assert provider["redirect_uri"].endswith("/auth/sso/callback/entra")


def test_secret_managed_provider_is_read_only(env):
    _as_user(env, env.store.add_user(make_user(is_super_admin=True)))
    resp = env.client.patch(f"/auth/sso/admin/providers/{PROVIDER_ID}", json={"display_name": "X"})
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "managed_by_secret"


def test_passwordless_existing_user_gets_link_unavailable_with_audit_diagnostics(env):
    env.store.add_user(make_user(), password=False)
    _, query = env.start()
    env.entra.id_token = mint(base_claims(nonce=query["nonce"]))
    assert _redirect_params(env.callback(query["state"]))[1] == {"sso_error": "link_unavailable"}
    event, details = env.store.audits[-1]
    assert event == "login_failure" and details["reason"] == "link_unavailable"
    assert details["detail"] == "expected_link_not_eligible"
    assert details["diagnostics"]["expected_link_missing"] == ["xms_edov"]
    assert details["diagnostics"]["email"] == "alice@contoso.com"
