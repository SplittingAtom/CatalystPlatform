"""Unit tests for api/middleware/auth.py — Auth middleware."""

from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from api.middleware.auth import (
    ENDPOINT_MODULE_MAP,
    PUBLIC_ENDPOINTS,
    extract_api_key,
    extract_token,
    get_module_for_endpoint,
    is_public_endpoint,
)
from core.permissions import ANONYMOUS_USER
from models.auth import AccessLevel, Module, PermissionMatrix


# ===========================================================================
# TestEndpointModuleMap
# ===========================================================================


class TestEndpointModuleMap:
    def test_known_paths_map_correctly(self):
        assert ENDPOINT_MODULE_MAP["/catalog"] == "catalog"
        assert ENDPOINT_MODULE_MAP["/query"] == "query"
        assert ENDPOINT_MODULE_MAP["/users"] == "user_management"
        assert ENDPOINT_MODULE_MAP["/config"] == "configurations"
        assert ENDPOINT_MODULE_MAP["/ingestion"] == "ingestion"
        assert ENDPOINT_MODULE_MAP["/logs"] == "logs"
        assert ENDPOINT_MODULE_MAP["/scheduler"] == "scheduler"

    def test_all_expected_prefixes_present(self):
        expected = [
            "/namespaces", "/tables", "/data", "/catalog",
            "/ingestion", "/ingest", "/upload",
            "/query",
            "/logs", "/scheduler", "/jobs",
            "/config", "/users", "/roles", "/groups",
            "/service-accounts", "/api-keys",
        ]
        for prefix in expected:
            assert prefix in ENDPOINT_MODULE_MAP, f"Missing prefix: {prefix}"


class TestGetModuleForEndpoint:
    def test_mapped_path(self):
        assert get_module_for_endpoint("/catalog/something") == "catalog"

    def test_unmapped_path(self):
        assert get_module_for_endpoint("/unknown/path") is None

    def test_exact_match(self):
        assert get_module_for_endpoint("/query") == "query"


# ===========================================================================
# TestPublicEndpoints
# ===========================================================================


class TestPublicEndpoints:
    def test_health_is_public(self):
        assert is_public_endpoint("/health") is True

    def test_docs_is_public(self):
        assert is_public_endpoint("/docs") is True

    def test_docs_prefix_is_public(self):
        assert is_public_endpoint("/docs/somepage") is True

    def test_auth_status_is_public(self):
        assert is_public_endpoint("/auth/status") is True

    def test_auth_login_is_public(self):
        assert is_public_endpoint("/auth/login") is True

    def test_metrics_is_public(self):
        assert is_public_endpoint("/metrics") is True

    def test_openapi_is_public(self):
        assert is_public_endpoint("/openapi.json") is True

    def test_protected_endpoint_is_not_public(self):
        assert is_public_endpoint("/catalog") is False
        assert is_public_endpoint("/query/sql") is False


# ===========================================================================
# TestExtractToken
# ===========================================================================


class TestExtractToken:
    def _make_request(self, headers=None, cookies=None):
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/test",
            "query_string": b"",
            "headers": [
                (k.lower().encode(), v.encode())
                for k, v in (headers or {}).items()
            ],
        }
        request = Request(scope)
        if cookies:
            request._cookies = cookies
        return request

    def test_bearer_token(self):
        request = self._make_request(headers={"authorization": "Bearer mytoken123"})
        assert extract_token(request) == "mytoken123"

    def test_cookie_token(self):
        request = self._make_request(cookies={"sb-access-token": "cookie_token"})
        assert extract_token(request) == "cookie_token"

    def test_no_token(self):
        request = self._make_request()
        assert extract_token(request) is None

    def test_bearer_takes_precedence_over_cookie(self):
        request = self._make_request(
            headers={"authorization": "Bearer header_token"},
            cookies={"sb-access-token": "cookie_token"},
        )
        assert extract_token(request) == "header_token"

    def test_non_bearer_auth_header_ignored(self):
        request = self._make_request(headers={"authorization": "Basic abc123"})
        assert extract_token(request) is None


# ===========================================================================
# TestExtractApiKey
# ===========================================================================


class TestExtractApiKey:
    def _make_request(self, headers=None):
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/test",
            "headers": [
                (k.lower().encode(), v.encode())
                for k, v in (headers or {}).items()
            ],
        }
        return Request(scope)

    def test_api_key_header(self):
        request = self._make_request(headers={"x-api-key": "sk_live_abc123"})
        assert extract_api_key(request) == "sk_live_abc123"

    def test_no_api_key(self):
        request = self._make_request()
        assert extract_api_key(request) is None

    @pytest.mark.parametrize("key", ["pk_live_abc123", "sk_live_abc123"])
    def test_bearer_api_key(self, key):
        # MCP clients that can only send a bearer token
        request = self._make_request(headers={"authorization": f"Bearer {key}"})
        assert extract_api_key(request) == key

    def test_bearer_jwt_is_not_an_api_key(self):
        request = self._make_request(headers={"authorization": "Bearer eyJhbGciOi.jwt.sig"})
        assert extract_api_key(request) is None

    def test_x_api_key_wins_over_bearer(self):
        request = self._make_request(headers={
            "x-api-key": "sk_live_header",
            "authorization": "Bearer pk_live_bearer",
        })
        assert extract_api_key(request) == "sk_live_header"


# ===========================================================================
# TestAuthMiddleware (integration-style with FastAPI TestClient)
# ===========================================================================


class TestAuthMiddlewareDispatch:
    """Test AuthMiddleware.dispatch via a minimal FastAPI app."""

    @pytest.fixture
    def _app(self):
        """Create a minimal FastAPI app with AuthMiddleware."""
        from fastapi import FastAPI, Request

        from api.middleware.auth import AuthMiddleware

        app = FastAPI()
        app.add_middleware(AuthMiddleware)

        @app.get("/health")
        def health():
            return {"status": "ok"}

        @app.get("/catalog/test")
        def catalog_test(request: Request):
            user = getattr(request.state, "user", None)
            if user:
                return {"email": user.email, "is_super_admin": user.is_super_admin}
            return {"user": None}

        return app

    @patch("api.middleware.auth.is_auth_enabled", return_value=False)
    def test_auth_disabled_grants_anonymous(self, _mock, _app):
        client = TestClient(_app)
        resp = client.get("/catalog/test")
        assert resp.status_code == 200
        data = resp.json()
        assert data["email"] == ANONYMOUS_USER.email
        assert data["is_super_admin"] is True

    @patch("api.middleware.auth.is_auth_enabled", return_value=True)
    @patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=False)
    def test_public_endpoint_no_auth_required(self, _bypass, _auth, _app):
        client = TestClient(_app)
        resp = client.get("/health")
        assert resp.status_code == 200

    @patch("api.middleware.auth.is_auth_enabled", return_value=True)
    @patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=False)
    def test_missing_token_returns_401(self, _bypass, _auth, _app):
        client = TestClient(_app)
        resp = client.get("/catalog/test")
        assert resp.status_code == 401

    @patch("api.middleware.auth.is_auth_enabled", return_value=True)
    @patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=False)
    def test_invalid_api_key_returns_401(self, _bypass, _auth, _app):
        client = TestClient(_app)
        resp = client.get(
            "/catalog/test",
            headers={"X-API-Key": "sk_live_invalid"},
        )
        assert resp.status_code == 401

    @patch("api.middleware.auth.is_auth_enabled", return_value=True)
    @patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=False)
    def test_invalid_jwt_returns_401(self, _bypass, _auth, _app):
        client = TestClient(_app)
        resp = client.get(
            "/catalog/test",
            headers={"Authorization": "Bearer invalid.jwt.token"},
        )
        assert resp.status_code == 401

    @patch("api.middleware.auth.is_auth_enabled", return_value=True)
    @patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=True)
    def test_dev_bypass_grants_anonymous_on_non_auth_paths(self, _bypass, _auth, _app):
        client = TestClient(_app)
        resp = client.get("/catalog/test")
        assert resp.status_code == 200
        data = resp.json()
        assert data["is_super_admin"] is True

    @patch("api.middleware.auth.is_auth_enabled", return_value=True)
    @patch("api.middleware.auth.is_dev_super_admin_bypass", return_value=False)
    def test_options_request_passes_through(self, _bypass, _auth, _app):
        client = TestClient(_app)
        resp = client.options("/catalog/test")
        # OPTIONS should not be blocked by auth
        assert resp.status_code in (200, 405)
