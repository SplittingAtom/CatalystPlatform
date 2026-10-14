"""Iceberg REST catalog accepts API keys the auth middleware already validated.

Rust Flight (CAT-197) forwards the caller's credential to /v1/catalyst/* to
load table metadata. For an API key that is ``Authorization: Bearer
pk_live_/sk_live_``; verify_iceberg_auth used to re-check it as a JWT only, so
every DataFusion query made with an API key failed to load its tables.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException, Request
from starlette.testclient import TestClient

from api.routes.iceberg_rest import verify_iceberg_auth
from core.permissions import ANONYMOUS_USER


def _request(headers=None, **state):
    return SimpleNamespace(headers=headers or {}, state=SimpleNamespace(**state))


@pytest.fixture
def auth_on():
    with patch("api.routes.iceberg_rest.is_auth_enabled", return_value=True):
        yield


@pytest.mark.anyio
class TestVerifyIcebergAuth:
    async def test_middleware_validated_api_key_is_accepted(self, auth_on):
        req = _request({"Authorization": "Bearer pk_live_abc"}, authenticated_via="api_key", user=object())
        with patch("api.middleware.auth.validate_jwt_token") as jwt_check:
            await verify_iceberg_auth(req)
        jwt_check.assert_not_called()

    async def test_api_key_in_x_api_key_header_is_accepted(self, auth_on):
        req = _request({"X-API-Key": "sk_live_abc"}, authenticated_via="api_key", user=object())
        await verify_iceberg_auth(req)

    async def test_api_key_without_middleware_marker_is_rejected(self, auth_on):
        req = _request({"Authorization": "Bearer pk_live_abc"}, user=ANONYMOUS_USER)
        with pytest.raises(HTTPException) as exc:
            await verify_iceberg_auth(req)
        assert exc.value.status_code == 401

    @pytest.mark.parametrize("marker", ["jwt", "API_KEY", "", None, True])
    async def test_only_the_exact_api_key_marker_skips_the_jwt_check(self, auth_on, marker):
        req = _request({"Authorization": "Bearer junk"}, authenticated_via=marker, user=object())
        with pytest.raises(HTTPException) as exc:
            await verify_iceberg_auth(req)
        assert exc.value.status_code == 401

    async def test_marker_without_a_user_is_rejected(self, auth_on):
        req = _request({"Authorization": "Bearer pk_live_abc"}, authenticated_via="api_key", user=None)
        with pytest.raises(HTTPException):
            await verify_iceberg_auth(req)

    async def test_jwt_path_unchanged(self, auth_on):
        req = _request({"Authorization": "Bearer a.jwt.token"})
        with patch("api.middleware.auth.validate_jwt_token", return_value={"sub": "u"}) as jwt_check:
            await verify_iceberg_auth(req)
        jwt_check.assert_called_once_with("a.jwt.token")


@pytest.fixture
def app():
    from api.middleware.auth import AuthMiddleware

    app = FastAPI()
    app.add_middleware(AuthMiddleware)

    @app.get("/catalog/probe")
    def probe(request: Request):
        return {"via": getattr(request.state, "authenticated_via", None)}

    return app


@patch("api.middleware.auth.is_auth_enabled", return_value=True)
@patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=False)
class TestMiddlewareMarksApiKeyAuth:
    def test_valid_api_key_sets_marker(self, _bypass, _auth, app):
        user = SimpleNamespace(id="u1", email="k@example.com")
        with patch("api.middleware.auth.AuthMiddleware._validate_api_key", new=AsyncMock(return_value=user)):
            resp = TestClient(app).get("/catalog/probe", headers={"Authorization": "Bearer pk_live_abc"})
        assert resp.status_code == 200 and resp.json() == {"via": "api_key"}

    def test_jwt_does_not_set_the_api_key_marker(self, _bypass, _auth, app):
        user = SimpleNamespace(id="u1", email="j@example.com")
        with patch("api.middleware.auth.AuthMiddleware._validate_jwt", new=AsyncMock(return_value=user)):
            resp = TestClient(app).get("/catalog/probe", headers={"Authorization": "Bearer a.jwt.token"})
        assert resp.status_code == 200 and resp.json()["via"] != "api_key"
