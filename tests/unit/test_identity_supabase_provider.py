"""CAT-196: contract tests for SupabaseIdentityProvider, one group per method.

GoTrue is replaced by an httpx.MockTransport, so these run hermetically and
also pin the exact admin/public endpoints the provider talks to.
"""

import hashlib
import hmac
import time
from uuid import uuid4

import httpx
import jwt as pyjwt
import pytest

from core.identity import (
    ExternalIdentity,
    IdentityProvider,
    IdentityProviderUnavailableError,
    TokenStatus,
    WEBHOOK_SIGNATURE_HEADER,
)
from core.identity.supabase_provider import SupabaseClient, SupabaseIdentityProvider

JWT_SECRET = "s" * 40
SERVICE_KEY = "service-key-value"
ANON_KEY = "anon-key-value"
URL = "http://gotrue.test:9999"
USER_ID = "11111111-2222-3333-4444-555555555555"


def _token(claims=None, secret=JWT_SECRET, **overrides):
    now = int(time.time())
    payload = {"sub": USER_ID, "email": "a@b.c", "aud": "authenticated",
               "iat": now, "exp": now + 600,
               "user_metadata": {"display_name": "Alice"}}
    payload.update(claims or {})
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    return pyjwt.encode(payload, secret, algorithm="HS256")


class GoTrue:
    """Records requests and replies from a route table."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.routes: dict[tuple[str, str], httpx.Response] = {}
        self.raise_error: Exception | None = None

    def reply(self, method, path, status=200, json=None, text=None):
        if text is not None:
            self.routes[(method, path)] = httpx.Response(status, text=text)
        else:
            self.routes[(method, path)] = httpx.Response(status, json=json if json is not None else {})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raise_error is not None:
            raise self.raise_error
        return self.routes.get((request.method, request.url.path), httpx.Response(404, json={}))


@pytest.fixture
def gotrue(monkeypatch):
    server = GoTrue()
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(server.handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return server


@pytest.fixture
def provider():
    client = SupabaseClient(url=URL, anon_key=ANON_KEY, service_key=SERVICE_KEY,
                            jwt_secret=JWT_SECRET)
    return SupabaseIdentityProvider(client=client, webhook_secret="whsec")


def test_is_an_identity_provider(provider):
    assert isinstance(provider, IdentityProvider)
    assert provider.name == "supabase"
    assert provider.public_url == URL


# --------------------------------------------------------------------------
# validate_token
# --------------------------------------------------------------------------

class TestValidateToken:
    def test_valid_token_exposes_introspection_fields(self, provider):
        token = _token()
        result = provider.validate_token(token)
        assert result.active and result.status is TokenStatus.ACTIVE
        assert result.subject == USER_ID
        assert result.email == "a@b.c"
        assert result.display_name == "Alice"
        assert isinstance(result.expires_at, int) and result.expires_at > time.time()
        assert result.claims["sub"] == USER_ID

    def test_display_name_falls_back_to_metadata_name(self, provider):
        result = provider.validate_token(_token(user_metadata={"name": "Al"}))
        assert result.display_name == "Al"

    def test_token_without_audience_still_validates(self, provider):
        assert provider.validate_token(_token(aud=None)).active

    def test_wrong_audience_is_rejected(self, provider):
        # CAT-202: aud present and != "authenticated" must not be accepted.
        result = provider.validate_token(_token(aud="other"))
        assert result.status is TokenStatus.INVALID and not result.active

    @pytest.mark.parametrize("empty_aud", ["", [], None])
    def test_present_but_empty_audience_is_rejected(self, provider, empty_aud):
        # L1: only an ABSENT aud may fall back; "", [] and null are present.
        result = provider.validate_token(_token(claims={"aud": empty_aud}))
        assert result.status is TokenStatus.INVALID and not result.active

    def test_expired_token_reports_expired(self, provider):
        now = int(time.time())
        result = provider.validate_token(_token(iat=now - 7200, exp=now - 3600))
        assert result.status is TokenStatus.EXPIRED and not result.active
        assert result.subject is None

    def test_bad_signature_is_invalid(self, provider):
        result = provider.validate_token(_token(secret="x" * 40))
        assert result.status is TokenStatus.INVALID

    def test_alg_none_is_invalid(self, provider):
        unsigned = pyjwt.encode({"sub": USER_ID}, key=None, algorithm="none")
        assert provider.validate_token(unsigned).status is TokenStatus.INVALID

    @pytest.mark.parametrize("token", ["", "garbage", "a.b.c", None, 123])
    def test_malformed_input_is_invalid_and_never_raises(self, provider, token):
        assert provider.validate_token(token).status is TokenStatus.INVALID  # type: ignore[arg-type]

    def test_missing_secret_fails_closed(self):
        client = SupabaseClient(url=URL, anon_key=ANON_KEY, service_key=SERVICE_KEY,
                                jwt_secret=JWT_SECRET)
        client.jwt_secret = ""
        token = _token()
        assert SupabaseIdentityProvider(client=client).validate_token(token).active is False

    def test_unexpected_decoder_error_fails_closed(self, provider, monkeypatch):
        import core.identity.supabase_provider as sp

        def boom(*a, **k):
            raise RuntimeError("decoder exploded")

        monkeypatch.setattr(sp.jwt, "decode", boom)
        assert provider.validate_token(_token()).status is TokenStatus.INVALID

    def test_legacy_client_validate_token_sync_unchanged(self, provider):
        payload = provider._client.validate_token_sync(_token())
        assert payload["sub"] == USER_ID
        assert provider._client.validate_token_sync("garbage") is None


# --------------------------------------------------------------------------
# admin operations
# --------------------------------------------------------------------------

class TestGetUser:
    async def test_returns_neutral_identity(self, provider, gotrue):
        gotrue.reply("GET", f"/admin/users/{USER_ID}", json={
            "id": USER_ID, "email": "a@b.c", "user_metadata": {"display_name": "Alice"}})
        user = await provider.get_user(USER_ID)
        assert user == ExternalIdentity(USER_ID, "a@b.c", "Alice")
        assert gotrue.requests[0].headers["Authorization"] == f"Bearer {SERVICE_KEY}"

    async def test_not_found_is_none(self, provider, gotrue):
        assert await provider.get_user(USER_ID) is None

    async def test_non_uuid_id_rejected_without_request(self, provider, gotrue):
        assert await provider.get_user("../admin/users") is None
        assert gotrue.requests == []


class TestCreateUser:
    async def test_creates_confirmed_user_with_display_name(self, provider, gotrue):
        gotrue.reply("POST", "/admin/users", status=201, json={
            "id": USER_ID, "email": "new@b.c", "user_metadata": {"display_name": "New"}})
        user = await provider.create_user("new@b.c", "pw-123456789012", display_name="New")
        assert user == ExternalIdentity(USER_ID, "new@b.c", "New")
        import json
        body = json.loads(gotrue.requests[0].content)
        assert body["email"] == "new@b.c" and body["email_confirm"] is True
        assert body["user_metadata"] == {"display_name": "New"}

    async def test_rejection_is_none(self, provider, gotrue):
        gotrue.reply("POST", "/admin/users", status=422, json={"msg": "exists"})
        assert await provider.create_user("new@b.c", "pw") is None


class TestSetPassword:
    async def test_success(self, provider, gotrue):
        gotrue.reply("PUT", f"/admin/users/{USER_ID}", json={"id": USER_ID})
        result = await provider.set_password(USER_ID, "a-long-new-password")
        assert result.ok and result.error is None

    async def test_provider_message_is_surfaced(self, provider, gotrue):
        gotrue.reply("PUT", f"/admin/users/{USER_ID}", status=422,
                     json={"msg": "Password should be at least 6 characters"})
        result = await provider.set_password(USER_ID, "x")
        assert not result.ok and "at least 6" in result.error

    async def test_network_error_does_not_leak_internals(self, provider, gotrue):
        gotrue.raise_error = httpx.ConnectError("connect to http://10.0.0.5:9999 failed")
        result = await provider.set_password(USER_ID, "a-long-new-password")
        assert not result.ok
        assert "10.0.0.5" not in (result.error or "")

    async def test_non_uuid_id_rejected(self, provider, gotrue):
        result = await provider.set_password("not-a-uuid", "pw")
        assert not result.ok and gotrue.requests == []


class TestDeleteUser:
    async def test_success(self, provider, gotrue):
        gotrue.reply("DELETE", f"/admin/users/{USER_ID}", json={})
        assert await provider.delete_user(USER_ID) is True

    async def test_failure(self, provider, gotrue):
        gotrue.reply("DELETE", f"/admin/users/{USER_ID}", status=500, json={})
        assert await provider.delete_user(USER_ID) is False

    async def test_non_uuid_id_rejected(self, provider, gotrue):
        assert await provider.delete_user("x") is False and gotrue.requests == []


# --------------------------------------------------------------------------
# sessions
# --------------------------------------------------------------------------

class TestSessions:
    async def test_password_login_success(self, provider, gotrue):
        gotrue.reply("POST", "/token", json={"access_token": "t", "user": {"id": USER_ID}})
        result = await provider.password_login("a@b.c", "pw")
        assert result.ok and result.status_code == 200
        assert result.subject == USER_ID and result.body["access_token"] == "t"
        request = gotrue.requests[0]
        assert request.url.params["grant_type"] == "password"
        assert request.headers["apikey"] == ANON_KEY

    async def test_password_login_failure_carries_reason(self, provider, gotrue):
        gotrue.reply("POST", "/token", status=400,
                     json={"error": "invalid_grant", "error_description": "Invalid login credentials"})
        result = await provider.password_login("a@b.c", "bad")
        assert not result.ok and result.status_code == 400
        assert result.error == "Invalid login credentials"
        assert result.subject is None

    async def test_network_error_raises_unavailable(self, provider, gotrue):
        gotrue.raise_error = httpx.ConnectError("down")
        with pytest.raises(IdentityProviderUnavailableError):
            await provider.password_login("a@b.c", "pw")

    async def test_non_json_reply_raises_unavailable(self, provider, gotrue):
        gotrue.reply("POST", "/token", status=502, text="<html>bad gateway</html>")
        with pytest.raises(IdentityProviderUnavailableError):
            await provider.password_login("a@b.c", "pw")

    async def test_refresh_session(self, provider, gotrue):
        gotrue.reply("POST", "/token", json={"access_token": "t2"})
        result = await provider.refresh_session("r")
        assert result.ok and result.body["access_token"] == "t2"
        assert gotrue.requests[0].url.params["grant_type"] == "refresh_token"

    async def test_get_session_user_forwards_bearer(self, provider, gotrue):
        gotrue.reply("GET", "/user", json={"id": USER_ID, "email": "a@b.c"})
        result = await provider.get_session_user("tok")
        assert result.ok and result.subject == USER_ID
        assert gotrue.requests[0].headers["Authorization"] == "Bearer tok"

    async def test_verify_password(self, provider, gotrue):
        gotrue.reply("POST", "/token", json={"access_token": "t"})
        assert await provider.verify_password("a@b.c", "pw") is True
        gotrue.reply("POST", "/token", status=400, json={})
        assert await provider.verify_password("a@b.c", "bad") is False

    async def test_health_check(self, provider, gotrue):
        gotrue.reply("GET", "/health", json={})
        health = await provider.health_check()
        assert health.healthy is True and health.endpoint == URL
        gotrue.raise_error = httpx.ConnectError("down")
        assert (await provider.health_check()).healthy is False


# --------------------------------------------------------------------------
# verify_webhook
# --------------------------------------------------------------------------

class TestVerifyWebhook:
    BODY = b'{"user_id": "x"}'

    def _sig(self, secret):
        return hmac.new(secret.encode(), self.BODY, hashlib.sha256).hexdigest()

    def test_configured_secret(self, provider):
        assert provider.verify_webhook({WEBHOOK_SIGNATURE_HEADER: self._sig("whsec")}, self.BODY)
        assert not provider.verify_webhook({WEBHOOK_SIGNATURE_HEADER: self._sig("nope")}, self.BODY)

    def test_explicit_secret_overrides_configured(self, provider):
        headers = {WEBHOOK_SIGNATURE_HEADER: self._sig("other")}
        assert provider.verify_webhook(headers, self.BODY, secret="other")

    def test_no_secret_configured_fails_closed(self):
        client = SupabaseClient(url=URL, anon_key=ANON_KEY, service_key=SERVICE_KEY,
                                jwt_secret=JWT_SECRET)
        bare = SupabaseIdentityProvider(client=client, webhook_secret="")
        headers = {WEBHOOK_SIGNATURE_HEADER: hmac.new(b"", self.BODY, hashlib.sha256).hexdigest()}
        assert bare.verify_webhook(headers, self.BODY) is False


def test_shim_reexports_the_same_objects():
    """core.supabase_client stays importable for callers outside CAT-196's scope."""
    import core.identity.supabase_provider as sp
    import core.supabase_client as shim

    assert shim.SupabaseClient is sp.SupabaseClient
    assert shim.get_supabase_client is sp.get_supabase_client
    assert shim.extract_user_id_from_token is sp.extract_user_id_from_token
    assert shim.extract_user_id_from_token(_token()) is not None
    assert str(shim.extract_user_id_from_token(_token())) == USER_ID
    assert shim.extract_user_id_from_token("garbage") is None


def test_random_uuid_is_accepted_as_external_id(provider):
    from core.identity.supabase_provider import _as_uuid

    value = uuid4()
    assert _as_uuid(str(value)) == value
    assert _as_uuid(value) == value
    assert _as_uuid("nope") is None


class TestEmailVerifiedMapping:
    """CAT-203: only top-level provider claims count, never user_metadata."""

    def test_default_token_is_not_asserted_verified(self, provider):
        assert provider.validate_token(_token(email="a@b.c")).email_verified is False

    def test_top_level_email_verified_claim(self, provider):
        assert provider.validate_token(_token(email_verified=True)).email_verified is True

    def test_email_confirmed_at_claim(self, provider):
        assert provider.validate_token(_token(email_confirmed_at="2026-01-01T00:00:00Z")).email_verified

    def test_user_metadata_email_verified_is_ignored(self, provider):
        # user_metadata is user-writable in GoTrue -> must not be trusted.
        token = _token(user_metadata={"email_verified": True})
        assert provider.validate_token(token).email_verified is False

    def test_admin_record_confirmation_maps_to_identity(self):
        from core.identity.supabase_provider import _identity_from_record
        rec = {"id": USER_ID, "email": "a@b.c", "email_confirmed_at": "2026-01-01T00:00:00Z"}
        assert _identity_from_record(rec).email_verified is True
        assert _identity_from_record({"id": USER_ID, "email": "a@b.c"}).email_verified is False


class TestSignupPosture:
    """L5: CAT-203 linking trusts email_confirmed_at, so autoconfirm must be visible."""

    async def test_autoconfirm_on_is_reported_and_warned(self, gotrue, provider):
        gotrue.reply("GET", "/settings", json={"mailer_autoconfirm": True, "disable_signup": True})
        posture = await provider.signup_posture()
        assert posture["autoconfirm"] is True and posture["signup_disabled"] is True
        assert any("CAT-203" in w for w in posture["warnings"])

    async def test_open_signup_is_warned(self, gotrue, provider):
        gotrue.reply("GET", "/settings", json={"mailer_autoconfirm": False, "disable_signup": False})
        posture = await provider.signup_posture()
        assert posture["autoconfirm"] is False
        assert any("signup" in w.lower() for w in posture["warnings"])

    async def test_safe_posture_has_no_warnings(self, gotrue, provider):
        gotrue.reply("GET", "/settings", json={"mailer_autoconfirm": False, "disable_signup": True})
        assert (await provider.signup_posture())["warnings"] == []

    async def test_unreachable_or_odd_settings_are_unknown_not_safe(self, gotrue, provider):
        gotrue.reply("GET", "/settings", status=500, json={})
        posture = await provider.signup_posture()
        assert posture["autoconfirm"] is None
        assert posture["warnings"]  # unknown posture must be surfaced
