"""Unit tests for security headers middleware."""

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from api.middleware.security_headers import SecurityHeadersMiddleware


def _json_endpoint(request: Request) -> JSONResponse:
    return JSONResponse({"message": "hello"})


def _text_endpoint(request: Request) -> PlainTextResponse:
    return PlainTextResponse("hello")


def _create_app():
    app = Starlette(routes=[
        Route("/json", _json_endpoint),
        Route("/text", _text_endpoint),
    ])
    app.add_middleware(SecurityHeadersMiddleware)
    return app


@pytest.fixture
def client():
    return TestClient(_create_app())


class TestSecurityHeaders:
    """Test that all security headers are present on responses."""

    def test_x_content_type_options(self, client):
        response = client.get("/json")
        assert response.headers.get("X-Content-Type-Options") == "nosniff"

    def test_x_frame_options(self, client):
        response = client.get("/json")
        assert response.headers.get("X-Frame-Options") == "DENY"

    def test_referrer_policy(self, client):
        response = client.get("/json")
        assert response.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

    def test_permissions_policy(self, client):
        response = client.get("/json")
        policy = response.headers.get("Permissions-Policy")
        assert "camera=()" in policy
        assert "microphone=()" in policy
        assert "geolocation=()" in policy
        assert "payment=()" in policy

    def test_x_xss_protection(self, client):
        response = client.get("/json")
        assert response.headers.get("X-XSS-Protection") == "0"

    def test_cache_control_on_json(self, client):
        """JSON responses should have Cache-Control: no-store."""
        response = client.get("/json")
        assert response.headers.get("Cache-Control") == "no-store"

    def test_no_cache_control_on_text(self, client):
        """Non-JSON responses should not have Cache-Control: no-store."""
        response = client.get("/text")
        # Cache-Control should not be set to no-store for non-JSON
        cache_control = response.headers.get("Cache-Control", "")
        assert cache_control != "no-store"

    def test_headers_on_all_methods(self, client):
        """Security headers should be present on POST responses too."""
        response = client.post("/json")
        # POST on a GET-only route returns 405 but headers should still be present
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
        assert response.headers.get("X-Frame-Options") == "DENY"
