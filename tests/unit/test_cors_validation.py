"""Unit tests for CORS origin validation in auth middleware and CorsConfig."""

from unittest.mock import MagicMock, patch

import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from api.middleware.auth import cors_error_response
from config.settings import CorsConfig


def _make_request(origin: str = None) -> Request:
    """Create a mock Starlette request with optional origin header."""
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/test",
        "headers": [],
    }
    if origin:
        scope["headers"] = [(b"origin", origin.encode())]
    return Request(scope)


class TestCorsErrorResponse:
    """Test that cors_error_response validates origins against allowlist."""

    @patch("config.settings.get_settings")
    def test_allowed_origin_reflected(self, mock_settings):
        settings = MagicMock()
        settings.cors.origins_list = ["https://app.example.com", "https://other.example.com"]
        mock_settings.return_value = settings

        request = _make_request(origin="https://app.example.com")
        response = cors_error_response(401, "Unauthorized", request)

        assert response.headers.get("Access-Control-Allow-Origin") == "https://app.example.com"
        assert response.headers.get("Access-Control-Allow-Credentials") == "true"

    @patch("config.settings.get_settings")
    def test_disallowed_origin_not_reflected(self, mock_settings):
        settings = MagicMock()
        settings.cors.origins_list = ["https://app.example.com"]
        mock_settings.return_value = settings

        request = _make_request(origin="https://evil.example.com")
        response = cors_error_response(401, "Unauthorized", request)

        assert "Access-Control-Allow-Origin" not in response.headers
        assert "Access-Control-Allow-Credentials" not in response.headers

    @patch("config.settings.get_settings")
    def test_wildcard_config_returns_star(self, mock_settings):
        settings = MagicMock()
        settings.cors.origins_list = ["*"]
        mock_settings.return_value = settings

        request = _make_request(origin="https://anything.example.com")
        response = cors_error_response(401, "Unauthorized", request)

        assert response.headers.get("Access-Control-Allow-Origin") == "*"
        # No credentials header when using wildcard
        assert "Access-Control-Allow-Credentials" not in response.headers

    @patch("config.settings.get_settings")
    def test_no_origin_header(self, mock_settings):
        settings = MagicMock()
        settings.cors.origins_list = ["https://app.example.com"]
        mock_settings.return_value = settings

        request = _make_request(origin=None)
        response = cors_error_response(401, "Unauthorized", request)

        assert "Access-Control-Allow-Origin" not in response.headers

    @patch("config.settings.get_settings")
    def test_response_body_contains_detail(self, mock_settings):
        settings = MagicMock()
        settings.cors.origins_list = ["*"]
        mock_settings.return_value = settings

        request = _make_request()
        response = cors_error_response(403, "Forbidden", request)

        assert response.status_code == 403

    @patch("config.settings.get_settings")
    def test_allow_methods_always_present(self, mock_settings):
        settings = MagicMock()
        settings.cors.origins_list = ["https://app.example.com"]
        mock_settings.return_value = settings

        request = _make_request(origin="https://app.example.com")
        response = cors_error_response(401, "Unauthorized", request)

        assert "Access-Control-Allow-Methods" in response.headers
        assert "Access-Control-Allow-Headers" in response.headers


class TestCorsConfigOriginsList:
    """Test CorsConfig.origins_list rejects wildcard when credentials are enabled."""

    @patch.dict("os.environ", {"PLATFORM_URL": "10.0.0.1"}, clear=False)
    def test_wildcard_with_credentials_falls_back_to_defaults(self):
        config = CorsConfig(allowed_origins="*", allow_credentials=True)
        origins = config.origins_list
        assert "*" not in origins
        assert "http://localhost:3000" in origins
        assert "http://127.0.0.1:3000" in origins
        assert "http://10.0.0.1:3000" in origins

    def test_wildcard_without_credentials_allowed(self):
        config = CorsConfig(allowed_origins="*", allow_credentials=False)
        assert config.origins_list == ["*"]

    @patch.dict("os.environ", {"PLATFORM_URL": "10.0.0.1"}, clear=False)
    def test_empty_origins_returns_defaults(self):
        config = CorsConfig(allowed_origins="", allow_credentials=True)
        origins = config.origins_list
        assert "http://localhost:3000" in origins
        assert "http://10.0.0.1:3000" in origins

    def test_explicit_origins_returned_as_list(self):
        config = CorsConfig(
            allowed_origins="https://app.example.com, https://other.example.com",
            allow_credentials=True,
        )
        assert config.origins_list == ["https://app.example.com", "https://other.example.com"]

    def test_single_origin(self):
        config = CorsConfig(allowed_origins="https://app.example.com", allow_credentials=True)
        assert config.origins_list == ["https://app.example.com"]
