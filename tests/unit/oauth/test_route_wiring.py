"""How the sign-in routes sit in the application: what is public, what needs a
person, and that the consent endpoints accept a session only from a header."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from api.middleware.auth import PUBLIC_PREFIXES, is_public_endpoint
from api.routes import oauth, oauth_admin
from api.routes import oauth_common as common
from core.permissions import ANONYMOUS_USER

PUBLIC = {"/.well-known/oauth-authorization-server", "/oauth/authorize", "/oauth/token", "/oauth/revoke",
          "/oauth/register"}


def test_exactly_the_pre_credential_endpoints_are_public():
    paths = {route.path for route in oauth.router.routes} | {route.path for route in oauth_admin.router.routes}
    assert {path for path in paths if is_public_endpoint(path)} == PUBLIC
    assert not is_public_endpoint("/oauth/consent/abc") and not is_public_endpoint("/oauth/admin/clients")
    assert not is_public_endpoint("/oauth/authorize/") and not is_public_endpoint("/oauth/token/x")
    assert not any(prefix.startswith("/oauth") for prefix in PUBLIC_PREFIXES)  # exact paths only


def test_routes_are_registered_in_the_application():
    import re
    from pathlib import Path

    main = (Path(__file__).resolve().parents[3] / "api/main.py").read_text()
    assert re.search(r"^app\.include_router\(oauth\.router\)", main, re.M)
    assert re.search(r"^app\.include_router\(oauth_admin\.router\)", main, re.M)


def _request(headers=None, *, user=None, via=None, query=b"") -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    request = Request({"type": "http", "method": "POST", "path": "/oauth/consent/x", "headers": raw,
                       "query_string": query, "client": ("203.0.113.5", 1234), "state": {}})
    request.state.user = user
    if via:
        request.state.authenticated_via = via
    return request


def _person(**changes):
    return ANONYMOUS_USER.model_copy(update={"id": uuid4(), "supabase_id": uuid4(), "is_super_admin": False,
                                             **changes})


def test_a_person_with_a_session_token_in_the_header_is_accepted():
    person = _person()
    assert common.require_session_user(_request({"Authorization": "Bearer eyJ.session.jwt"}, user=person)) is person


@pytest.mark.parametrize("headers,query,via,changes,status", [
    ({}, b"", None, None, 401),                                                     # nobody
    ({"Cookie": "sb-access-token=eyJ.session.jwt"}, b"", None, {}, 403),            # cookie: sendable cross-site
    ({}, b"token=eyJ.session.jwt", None, {}, 403),                                  # query: ends up in logs
    ({"X-API-Key": "pk_live_x"}, b"", "api_key", {}, 403),                          # personal API key
    ({"Authorization": "Bearer pk_live_x"}, b"", "api_key", {}, 403),               # key sent as a bearer
    ({"Authorization": "Bearer eyJ.x", "X-API-Key": "pk_live_x"}, b"", None, {}, 403),
    ({"Authorization": "Bearer sk_live_x"}, b"", "api_key", {"is_service_account": True}, 403),
    ({"Authorization": "Bearer eyJ.x"}, b"", None, {"is_service_account": True}, 403),
    ({"Authorization": "Bearer eyJ.x"}, b"", None, {"supabase_id": None}, 403),     # anonymous / module-public
    ({"Authorization": "Basic dTpw"}, b"", None, {}, 403),
])
def test_consent_refuses_everything_but_a_header_session(headers, query, via, changes, status):
    user = None if changes is None else _person(**changes)
    with pytest.raises(HTTPException) as err:
        common.require_session_user(_request(headers, user=user, via=via, query=query))
    assert err.value.status_code == status


def test_the_anonymous_user_of_a_deployment_without_authentication_cannot_consent():
    with pytest.raises(HTTPException) as err:
        common.require_session_user(_request({"Authorization": "Bearer anything"}, user=ANONYMOUS_USER))
    assert err.value.status_code == 403


def test_every_endpoint_has_its_own_limit():
    assert set(common.LIMITS) == {"metadata", "authorize", "consent", "token", "revoke", "register", "admin"}
    assert all(isinstance(v, int) and 0 < v <= 300 for v in common.LIMITS.values())
    assert common.LIMITS["register"] <= 10


def test_limiter_counts_per_address_and_per_endpoint(monkeypatch):
    from api.middleware.rate_limit import SlidingWindowRateLimiter

    made = {}
    monkeypatch.setattr(common, "_limiter", lambda n: made.setdefault(n, SlidingWindowRateLimiter(
        requests_per_minute=n, requests_per_hour=n * 30)))
    monkeypatch.setattr(common, "LIMITS", {**common.LIMITS, "token": 2, "revoke": 2})
    one, two = _request(), _request()
    two.scope["client"] = ("203.0.113.6", 1)
    assert common.rate_limited(one, "token") is None and common.rate_limited(one, "token") is None
    assert common.rate_limited(one, "token") >= 1
    assert common.rate_limited(two, "token") is None       # another address
    assert common.rate_limited(one, "revoke") is None      # another endpoint


def test_refusal_page_escapes_and_cannot_be_framed_or_run_script():
    from core.oauth.errors import AuthorizeRefused

    page = oauth._refusal_page(AuthorizeRefused("<script>x</script>", "<img src=x onerror=alert(1)>", 400))
    body = page.body.decode()
    assert "<script>" not in body and "<img" not in body and "&lt;script&gt;" in body
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
